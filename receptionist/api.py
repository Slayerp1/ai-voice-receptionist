from __future__ import annotations

import asyncio
import time
from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import PlainTextResponse
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .auth import client_address
from .errors import ApiError, explain_exception
from .models import Call, WorkOrder
from .phone import is_e164
from .readiness import Check, _llm_check, overall, run_checks
from .schedule import RuleViolation
from .schemas import (
    CallDetailView,
    CallView,
    ConfigView,
    LoginBody,
    ReadinessView,
    StatusBody,
    SummaryView,
    WebCallView,
    WorkOrderDetailView,
    WorkOrderView,
    call_detail,
    call_view,
    check_view,
    status_view,
    work_order_detail,
    work_order_view,
)
from .sms import RETRYABLE_TEXT
from .state import AppState, get_session, get_state
from .webcall import SENT_UNREACHABLE, find_web_call, mint_token

State = Annotated[AppState, Depends(get_state)]
DbSession = Annotated[Session, Depends(get_session)]

LLM_CACHE_SECONDS = 5 * 60
LIST_LIMIT = 200

public = APIRouter(prefix="/api")
session_router = APIRouter(prefix="/api/admin")


def require_admin(request: Request, state: State) -> None:
    state.auth.require(request)


admin = APIRouter(prefix="/api/admin", dependencies=[Depends(require_admin)])


@public.get("/config")
def get_config(state: State) -> ConfigView:
    settings = state.settings
    return ConfigView(
        business_name=settings.business_name,
        timezone=settings.business_timezone,
        sandbox=settings.sent_sandbox,
        hours=state.schedule.hours_summary(),
        front_desk=bool(settings.front_desk_number),
    )


@session_router.get("/session")
def get_session_state(request: Request, state: State) -> dict[str, bool]:
    return {"required": state.auth.required, "signedIn": state.auth.signed_in(request)}


@session_router.post("/login")
def login(body: LoginBody, request: Request, response: Response, state: State) -> dict[str, bool]:
    state.auth.login(request, response, body.password)
    return {"ok": True}


@session_router.post("/logout")
def logout(request: Request, response: Response, state: State) -> dict[str, bool]:
    state.auth.logout(request, response)
    return {"ok": True}


@admin.get("/summary")
def get_summary(state: State, session: DbSession) -> SummaryView:
    active = state.active_calls()  # first, because SQLite lets one session hold the write lock at a time
    counts = state.work_orders.counts()
    local = state.schedule.local(state.clock.now())
    midnight = local.replace(hour=0, minute=0, second=0, microsecond=0)
    calls_today = session.scalar(select(func.count()).select_from(Call).where(Call.started_at >= midnight)) or 0
    return SummaryView(
        calls_today=calls_today,
        active_calls=active,
        open_work_orders=counts["open"],
        emergencies_open=counts["emergencies"],
        needs_office=counts["needs_office"],
        texts_failed=counts["texts_failed"],
    )


async def _cached_llm_check(state: AppState, refresh: bool) -> Check:
    cache = state.llm_cache
    if not refresh and cache.check is not None and time.monotonic() - cache.at < LLM_CACHE_SECONDS:
        return cache.check
    check = await _llm_check(state.settings, state.llm)
    cache.check, cache.at = check, time.monotonic()
    return check


@admin.get("/readiness")
async def get_readiness(state: State, refresh: bool = False) -> ReadinessView:
    checks = await run_checks(
        state.settings,
        state.admin,
        state.gateway,
        state.llm,
        llm_check=lambda: _cached_llm_check(state, refresh),
    )
    return ReadinessView(
        status=overall(checks),
        checks=[check_view(check) for check in checks],
        agent=status_view(state.status),
        active_calls=await asyncio.to_thread(state.active_calls),
        checked_at=state.clock.now(),
    )


@admin.get("/web-call")
def get_web_call(state: State) -> WebCallView:
    found = find_web_call(state.settings, state.admin)
    return WebCallView(available=found.available, number=found.number, code=found.code, reason=found.reason)


@admin.post("/web-call/token")
def create_web_call_token(request: Request, state: State) -> PlainTextResponse:
    if not state.web_call_limiter.allow(client_address(request, state.settings.proxy_hops)):
        raise ApiError(429, "Too many call attempts. Wait a minute and try again.", "rate_limited")
    found = find_web_call(state.settings, state.admin)
    if not found.available or found.number is None:
        raise ApiError(409, found.reason or "A browser call is not available.", found.code or "unavailable")
    try:
        minted = mint_token(state.admin, found.number)
    except Exception as exc:
        raise ApiError(502, explain_exception(exc).text(), SENT_UNREACHABLE) from exc
    return PlainTextResponse(minted.token)


@admin.get("/calls")
def list_calls(state: State) -> list[CallView]:
    return [call_view(call) for call in state.call_log.list_calls(LIST_LIMIT)]


@admin.get("/calls/{call_id}")
def get_call(call_id: str, state: State, session: DbSession) -> CallDetailView:
    found = state.call_log.detail(call_id)
    if found is None:
        raise ApiError(404, "That call was not found.", "not_found")
    call, turns, events = found
    tickets = list(
        session.scalars(select(WorkOrder).where(WorkOrder.call_id == call_id).order_by(WorkOrder.created_at))
    )
    return call_detail(call, turns, events, tickets)


@admin.get("/work-orders")
def list_work_orders(state: State) -> list[WorkOrderView]:
    return [work_order_view(order) for order in state.work_orders.list_for_admin(LIST_LIMIT)]


@admin.get("/work-orders/{ticket}")
def get_work_order(ticket: str, state: State) -> WorkOrderDetailView:
    order = state.work_orders.get(ticket)
    if order is None:
        raise ApiError(404, "That work order was not found.", "not_found")
    return work_order_detail(order)


@admin.post("/work-orders/{ticket}/status")
def set_work_order_status(ticket: str, body: StatusBody, state: State) -> WorkOrderDetailView:
    try:
        order = state.work_orders.update_status(ticket, body.status)
    except RuleViolation as violation:
        raise ApiError(404 if violation.code == "no_ticket" else 409, violation.message, violation.code) from None
    state.work_order_sms.send(order.ticket)
    fresh = state.work_orders.get(order.ticket)
    assert fresh is not None
    return work_order_detail(fresh)


@admin.post("/work-orders/{ticket}/resend-text")
def resend_work_order_text(ticket: str, state: State) -> WorkOrderDetailView:
    order = state.work_orders.get(ticket)
    if order is None:
        raise ApiError(404, "That work order was not found.", "not_found")
    if order.sms_status == "skipped" or not is_e164(order.sms_phone):
        raise ApiError(409, "This work order has no valid phone number to text.", "no_number")
    if order.sms_status not in RETRYABLE_TEXT:
        raise ApiError(409, "The text for this work order was already sent.", "already_sent")
    state.work_order_sms.send(order.ticket)
    fresh = state.work_orders.get(order.ticket)
    assert fresh is not None
    return work_order_detail(fresh)


__all__ = ["admin", "public", "session_router"]
