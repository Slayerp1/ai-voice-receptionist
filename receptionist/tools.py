"""The tools the language model may call. Every business rule is enforced here or below, never in the prompt."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any, Literal

from .clock import Clock
from .llm import ToolCall, ToolSpec
from .models import WorkOrder
from .phone import is_e164, last_four, normalize_phone, speak_digits
from .schedule import RuleViolation, Schedule, TriageRule, find_rule, format_date_short
from .sms import SmsOutcome, WorkOrderSms
from .workorders import (
    MAX_DESCRIPTION,
    SAFETY_KEYS,
    STATUS_WORDS,
    SafetyAnswers,
    WorkOrderService,
    clean_description,
    clean_name,
    clean_unit,
    decide_triage,
    spoken_ticket,
)

log = logging.getLogger("receptionist")

Action = Literal["end", "transfer"]
MAX_TEXTS_PER_CALL = 3
SAME_NUMBER = "caller_id"
MAX_TICKETS_SHOWN = 5
DANGER_LINE = (
    "This sounds like an emergency. If anyone is in danger, leave the building and call 911. "
    "I am putting you through to {who} now."
)
PLAIN_TRANSFER_LINE = "I am putting you through to {who} now."


class ToolInputError(Exception):
    pass


@dataclass
class CallContext:
    """Everything the tools know about one call. Created per call, so calls never share state."""

    call_id: str
    caller: str | None
    pending_number: str | None = None
    texts_sent: int = 0
    mutations: int = 0
    outcome: str | None = None
    tickets: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class Transfer:
    """A transfer that names its own number, for a tool whose target is not the front desk.

    `say` is spoken just before the transfer. `during` runs while the transfer rings, so the caller does not wait for
    it. `on_failure` runs when the transfer does not connect, and `failed_text` is what the model is told then."""

    number: str
    label: str
    say: str = ""
    failed_text: str = ""
    during: Callable[[], Awaitable[object]] | None = None
    on_failure: Callable[[], Awaitable[None]] | None = None


@dataclass(frozen=True)
class ToolOutcome:
    text: str
    is_error: bool = False
    action: Action | None = None
    outcome: str | None = None
    transfer: Transfer | None = None


def _object(properties: dict[str, Any], required: list[str]) -> dict[str, Any]:
    return {"type": "object", "properties": properties, "required": required, "additionalProperties": False}


def _flag(arguments: dict[str, Any], key: str) -> bool:
    """A safety answer. Only a real true or false counts, so a skipped question can never pass as a no."""
    value = arguments.get(key)
    if isinstance(value, bool):
        return value
    raise ToolInputError(f"The argument '{key}' is required and must be true or false. Ask the caller that question.")


def build_specs(rules: tuple[TriageRule, ...]) -> dict[str, ToolSpec]:
    """The tools of the tenant line. The category list comes from the rules of the property manager."""

    def question(text: str) -> dict[str, Any]:
        return {"type": "boolean", "description": text}

    return {
        "report_issue": ToolSpec(
            "report_issue",
            "Log a maintenance request as a work order. Ask the four safety questions first and pass each answer as "
            "true or false, as the caller gave it. Any yes makes the request an emergency and puts the call through "
            "to the on-call team, whatever category you choose. The tool returns the ticket number and what happens "
            "next. Call it once for each problem.",
            _object(
                {
                    "tenant_name": {"type": "string", "description": "The caller's name."},
                    "unit": {"type": "string", "description": "The apartment or unit number, for example 4B."},
                    "callback_phone": {
                        "type": "string",
                        "description": (
                            f"A number to call and text back, such as +14155550100. Pass {SAME_NUMBER} when the "
                            "caller wants to be reached on the number they are calling from."
                        ),
                    },
                    "category": {
                        "type": "string",
                        "enum": [rule.category for rule in rules],
                        "description": "The category that fits the problem best, exactly as listed.",
                    },
                    "description": {"type": "string", "description": "The problem in the caller's own words."},
                    "gas_smell": question("The caller smells gas."),
                    "carbon_monoxide_alarm": question("A carbon monoxide alarm is sounding."),
                    "water_near_outlets": question("There is water near electrical outlets or the breaker box."),
                    "fire_or_smoke": question("There is fire, smoke or sparking."),
                },
                ["tenant_name", "unit", "callback_phone", "category", "description", *SAFETY_KEYS],
            ),
        ),
        "check_my_request": ToolSpec(
            "check_my_request",
            "Look up the open maintenance requests of the number the caller is calling from. It never shows the "
            "requests of another number.",
            _object({}, []),
        ),
        "transfer_to_front_desk": ToolSpec(
            "transfer_to_front_desk",
            "Transfer the call to the office, only during office hours, when the caller asks for a person or the "
            "request is not about maintenance, such as leasing or rent. Say one short sentence first. Never use it "
            "for a danger: report_issue puts a dangerous call through to the on-call team.",
            _object({}, []),
        ),
        "end_call": ToolSpec(
            "end_call",
            "End the call after a short goodbye, when the caller has nothing more to ask.",
            _object({}, []),
        ),
    }


def _text(arguments: dict[str, Any], key: str, *, required: bool = True, limit: int = 120) -> str | None:
    value = arguments.get(key)
    if value is None or (isinstance(value, str) and not value.strip()):
        if required:
            raise ToolInputError(f"The argument '{key}' is required.")
        return None
    if not isinstance(value, str):
        raise ToolInputError(f"The argument '{key}' must be text.")
    value = value.strip()
    if len(value) > limit:
        raise ToolInputError(f"The argument '{key}' is too long.")
    return value


class ToolBox:
    def __init__(
        self,
        *,
        schedule: Schedule,
        clock: Clock,
        front_desk: str | None,
        default_country: str,
        work_orders: WorkOrderService,
        work_order_sms: WorkOrderSms,
        rules: tuple[TriageRule, ...],
        on_call: str | None = None,
    ) -> None:
        if not rules:
            raise ValueError("The maintenance tools need triage rules.")
        self.schedule = schedule
        self.clock = clock
        self.front_desk = front_desk
        self.default_country = default_country
        self.work_orders = work_orders
        self.work_order_sms = work_order_sms
        self.rules = rules
        self.on_call = on_call
        self._handlers: dict[str, Callable[[CallContext, dict[str, Any]], Awaitable[ToolOutcome]]]
        self._specs = build_specs(rules)
        self._handlers = {
            "report_issue": self._report,
            "check_my_request": self._check_mine,
            "transfer_to_front_desk": self._transfer_office,
            "end_call": self._end,
        }

    @property
    def specs(self) -> list[ToolSpec]:
        return [spec for name, spec in self._specs.items() if name != "transfer_to_front_desk" or self.front_desk]

    async def run(self, ctx: CallContext, call: ToolCall) -> ToolOutcome:
        handler = self._handlers.get(call.name)
        if handler is None or (call.name == "transfer_to_front_desk" and not self.front_desk):
            names = ", ".join(spec.name for spec in self.specs)
            return ToolOutcome(f"There is no tool called '{call.name}'. The tools are {names}.", True)
        if call.error:
            return ToolOutcome(
                f"The arguments for {call.name} could not be read. {call.error} Call it again with a JSON object.",
                True,
            )
        try:
            return await handler(ctx, call.arguments)
        except ToolInputError as error:
            return ToolOutcome(f"{error} Check the arguments and call {call.name} again.", True)
        except RuleViolation as violation:
            return ToolOutcome(violation.message, True)
        except Exception:
            log.exception("Tool %s failed for call %s.", call.name, ctx.call_id)
            return ToolOutcome(self._failure_text(), True)

    def _failure_text(self) -> str:
        return (
            "The tool failed because of a problem on our side. Apologise to the caller. If anyone is in danger, "
            "tell them to call 911. Otherwise say the office will follow up."
        )

    def _need_caller(self, ctx: CallContext) -> str:
        if not ctx.caller:
            raise RuleViolation(
                "anonymous_caller",
                "The caller's number is hidden, so their existing requests cannot be looked up. "
                "Explain that, and offer to log a new request.",
            )
        return ctx.caller

    async def _end(self, ctx: CallContext, arguments: dict[str, Any]) -> ToolOutcome:
        return ToolOutcome("The call is ending.", action="end")

    @property
    def _orders(self) -> WorkOrderService:
        return self.work_orders

    @property
    def _ticket_texts(self) -> WorkOrderSms:
        return self.work_order_sms

    def _answering(self) -> tuple[str, str] | None:
        """Who a dangerous call goes to: the on-call number when one is set, and otherwise the office while it is
        open. When neither can take it, the ticket is flagged for the office."""
        if self.on_call:
            return self.on_call, "the on-call team"
        if self.front_desk and self.schedule.is_open(self.clock.now()):
            return self.front_desk, "the office"
        return None

    async def _transfer_office(self, ctx: CallContext, arguments: dict[str, Any]) -> ToolOutcome:
        assert self.front_desk
        if not self.schedule.is_open(self.clock.now()):
            raise RuleViolation(
                "office_closed",
                "The office is closed now, so nobody can take the call. "
                f"Office hours: {self.schedule.hours_summary()}. "
                "Do not transfer. Take a message for the office instead: ask for the caller's name and number and "
                "what it is about, and say the office will get back to them. If anyone is in danger, ask the safety "
                "questions and call report_issue.",
            )
        return ToolOutcome(
            "Transferring the call to the office.",
            action="transfer",
            transfer=Transfer(
                self.front_desk,
                "the office",
                failed_text="The office did not pick up. Apologise, take a message for the office and carry on.",
            ),
        )

    def _callback(self, ctx: CallContext, arguments: dict[str, Any]) -> str:
        raw = _text(arguments, "callback_phone", limit=40) or ""
        if raw.lower() == SAME_NUMBER:
            if not ctx.caller:
                raise RuleViolation(
                    "anonymous_caller",
                    "The caller's number is hidden, so there is no number to use. Ask the caller to say a number to "
                    "call back, with the country code and every digit.",
                )
            return ctx.caller
        number = normalize_phone(raw, self.default_country)
        if number is None or not is_e164(number):
            ctx.pending_number = None
            raise RuleViolation(
                "invalid_number",
                "That is not a complete phone number. Ask the caller for the country code and every digit again.",
            )
        return number

    def _details(self, ctx: CallContext, arguments: dict[str, Any]) -> _Details:
        return _Details(
            rule=find_rule(self.rules, _text(arguments, "category", limit=80) or ""),
            name=clean_name(_text(arguments, "tenant_name", limit=60) or ""),
            unit=clean_unit(_text(arguments, "unit", limit=40) or ""),
            description=clean_description(_text(arguments, "description", limit=MAX_DESCRIPTION) or ""),
            callback=self._callback(ctx, arguments),
        )

    def _emergency_details(self, ctx: CallContext, arguments: dict[str, Any]) -> _Details:
        """What can be used of a report that has a yes to a safety question and an argument that was refused. The
        transfer must never wait for a name or a unit to be spelled right, so each refused part gets a plain
        stand-in and the office sees it on the ticket."""

        def best[T](parse: Callable[[], T], stand_in: T) -> T:
            try:
                return parse()
            except (ToolInputError, RuleViolation):
                return stand_in

        emergency = next((rule for rule in self.rules if rule.urgency == "emergency"), self.rules[0])
        return _Details(
            rule=best(lambda: find_rule(self.rules, _text(arguments, "category", limit=80) or ""), emergency),
            name=best(lambda: clean_name(_text(arguments, "tenant_name", limit=60) or ""), "Unknown caller"),
            unit=best(lambda: clean_unit(_text(arguments, "unit", limit=40) or ""), "Unknown"),
            description=best(
                lambda: clean_description(_text(arguments, "description", limit=MAX_DESCRIPTION) or ""),
                "Emergency reported by phone. The caller gave no usable details.",
            ),
            callback=best(lambda: self._callback(ctx, arguments), ctx.caller or ""),
        )

    async def _send_ticket_text(self, ctx: CallContext, order: WorkOrder) -> SmsOutcome:
        if ctx.texts_sent >= MAX_TEXTS_PER_CALL:
            return SmsOutcome(False, "The limit of texts for one call was reached.", skipped=True)
        ctx.texts_sent += 1
        return await asyncio.to_thread(self._ticket_texts.send, order.ticket)

    async def _send_alert(self, ctx: CallContext, order: WorkOrder) -> SmsOutcome:
        if ctx.texts_sent >= MAX_TEXTS_PER_CALL:
            await asyncio.to_thread(self._orders.mark_needs_office, order.ticket, "The alert text limit was reached.")
            return SmsOutcome(False, "The limit of texts for one call was reached.", skipped=True)
        ctx.texts_sent += 1
        return await asyncio.to_thread(self._ticket_texts.alert, order.ticket)

    def _ticket_note(self, ctx: CallContext, order: WorkOrder, outcome: SmsOutcome) -> str:
        if outcome.ok:
            other = order.sms_phone != (ctx.caller or "")
            where = (
                f"the number ending in {last_four(order.sms_phone)}"
                if other
                else "the number the caller is calling from"
            )
            return f"A text with the ticket number is on its way to {where}."
        if outcome.skipped:
            return "No text was sent. Read the ticket number to the caller slowly, and say it a second time."
        return (
            "The text could not be sent. Tell the caller the request is logged and read the ticket number aloud. "
            "Do not offer to cancel the request."
        )

    async def _report(self, ctx: CallContext, arguments: dict[str, Any]) -> ToolOutcome:
        safety = SafetyAnswers(**{key: _flag(arguments, key) for key in SAFETY_KEYS})
        try:
            details = self._details(ctx, arguments)
        except (ToolInputError, RuleViolation):
            if not safety.any_yes:
                raise
            details = self._emergency_details(ctx, arguments)
        triage = decide_triage(details.rule, safety)
        caller = ctx.caller or ""
        if triage.urgency != "emergency" and details.callback != caller and ctx.pending_number != details.callback:
            ctx.pending_number = details.callback
            return ToolOutcome(
                "Not logged yet. Read this number back to the caller one digit at a time and ask if it is right: "
                f"{speak_digits(details.callback)}. If the caller says yes, call report_issue again with the same "
                "details. If not, ask for the number again."
            )
        ctx.pending_number = None
        result = await asyncio.to_thread(
            self._orders.report,
            phone=caller,
            callback_phone=details.callback,
            sms_phone=details.callback,
            tenant_name=details.name,
            unit=details.unit,
            triage=triage,
            description=details.description,
            safety=safety,
            call_id=ctx.call_id,
        )
        order = result.work_order
        ctx.mutations += 1
        if result.created:
            ctx.tickets.append(order.ticket)
        urgency = {"emergency": "an emergency", "urgent": "urgent", "routine": "routine"}[triage.urgency]
        why = f", because the caller said yes to a safety question ({safety.yes_words()})" if triage.by_safety else ""
        what = self._orders.describe(order)
        if result.created:
            lead = f"Logged {what} as {urgency}{why}. Ticket number {order.ticket}, say it as {spoken_ticket(order)}."
        else:
            lead = (
                f"This caller already has the open request {what}, so the new details were added to it as {urgency}"
                f"{why}. No second ticket and no second text were made. The ticket number is {order.ticket}, "
                f"say it as {spoken_ticket(order)}."
            )
        if triage.action == "transfer":
            return await self._put_through(ctx, order, result.created, triage.urgency, lead)
        return await self._follow_up(ctx, order, result.created, result.raised, triage.action, lead)

    async def _put_through(
        self, ctx: CallContext, order: WorkOrder, created: bool, urgency: str, lead: str
    ) -> ToolOutcome:
        target = self._answering()
        texting = (lambda: self._send_ticket_text(ctx, order)) if created else None
        if target is None:
            await asyncio.to_thread(
                self._orders.mark_needs_office,
                order.ticket,
                "Emergency, and nobody could be put through: no on-call number is set and the office is closed.",
            )
            if texting is not None:
                await texting()
            return ToolOutcome(
                f"{lead} Nobody can be put through right now, so the ticket is flagged for the office. Tell the "
                "caller to leave the building and call 911 if anyone is in danger, and that the office has been "
                "told. Do not promise a time.",
                outcome="reported",
            )
        number, who = target

        async def flag() -> None:
            await asyncio.to_thread(
                self._orders.mark_needs_office, order.ticket, f"The transfer to {who} did not connect."
            )

        line = (DANGER_LINE if urgency == "emergency" else PLAIN_TRANSFER_LINE).format(who=who)
        return ToolOutcome(
            f"{lead} Transferring the call to {who}.",
            action="transfer",
            outcome="reported",
            transfer=Transfer(
                number,
                who,
                say=line,
                failed_text=(
                    f"The transfer to {who} did not connect. The ticket is logged and flagged for the office. "
                    "Apologise, tell the caller to leave the building and call 911 if anyone is in danger, and say "
                    "the office has been told. Do not promise a time."
                ),
                during=texting,
                on_failure=flag,
            ),
        )

    async def _follow_up(
        self, ctx: CallContext, order: WorkOrder, created: bool, raised: bool, action: str, lead: str
    ) -> ToolOutcome:
        async def nothing() -> SmsOutcome | None:
            return None

        alerting = action == "alert" and (created or raised)
        confirmation, alert = await asyncio.gather(
            self._send_ticket_text(ctx, order) if created else nothing(),
            self._send_alert(ctx, order) if alerting else nothing(),
        )
        parts = [lead]
        if action == "alert":
            parts.append("It is urgent, so the on-call team is being alerted.")
            if alert is not None and not alert.ok:
                parts.append(
                    "The alert to the on-call team could not be sent, so the ticket is flagged for the office. "
                    "Do not promise a time."
                )
        else:
            parts.append("The office will follow up on the next business day. Do not promise a time.")
        if confirmation is not None:
            parts.append(self._ticket_note(ctx, order, confirmation))
        return ToolOutcome(" ".join(parts), outcome="reported")

    def _line(self, order: WorkOrder) -> str:
        local = self.schedule.local(order.created_at)
        return (
            f"{order.ticket} (say it as {spoken_ticket(order)}), unit {order.unit}, {order.category}, "
            f"{order.urgency}, {STATUS_WORDS[order.status]}, logged {format_date_short(local.date())}"
        )

    async def _check_mine(self, ctx: CallContext, arguments: dict[str, Any]) -> ToolOutcome:
        caller = self._need_caller(ctx)
        opened = await asyncio.to_thread(self._orders.find_open, caller)
        if not opened:
            recent = await asyncio.to_thread(self._orders.find_recent, caller, 1)
            if not recent:
                return ToolOutcome(
                    "There are no maintenance requests from the number the caller is calling from.",
                    outcome="checked",
                )
            return ToolOutcome(
                f"There are no open requests. The latest was {self._line(recent[0])}.", outcome="checked"
            )
        shown = opened[:MAX_TICKETS_SHOWN]
        more = f" Showing the first {len(shown)} of {len(opened)}." if len(opened) > len(shown) else ""
        lines = "; ".join(self._line(order) for order in shown)
        return ToolOutcome(
            f"The caller has {len(opened)} open request(s) from this number: {lines}.{more}", outcome="checked"
        )


@dataclass(frozen=True)
class _Details:
    rule: TriageRule
    name: str
    unit: str
    description: str
    callback: str
