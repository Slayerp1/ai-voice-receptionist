from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, Index, Integer, String, Text
from sqlalchemy.engine import Dialect
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column
from sqlalchemy.types import TypeDecorator


def utcnow() -> datetime:
    return datetime.now(UTC)


class UtcDateTime(TypeDecorator[datetime]):
    impl = DateTime
    cache_ok = True

    def process_bind_param(self, value: datetime | None, dialect: Dialect) -> datetime | None:
        if value is None:
            return None
        return value.astimezone(UTC).replace(tzinfo=None)

    def process_result_value(self, value: datetime | None, dialect: Dialect) -> datetime | None:
        if value is None:
            return None
        return value.replace(tzinfo=UTC)


class Base(DeclarativeBase):
    pass


TICKET_OFFSET = 1000


class WorkOrder(Base):
    """A maintenance request. The ticket number comes from the integer key, which the database hands out one at a
    time, so two calls at once can never get the same number."""

    __tablename__ = "work_orders"
    __table_args__ = (
        Index("ix_work_orders_phone", "phone", "status"),
        Index("ix_work_orders_created_at", "created_at"),
        {"sqlite_autoincrement": True},
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    phone: Mapped[str] = mapped_column(String(20), default="")
    callback_phone: Mapped[str] = mapped_column(String(20))
    sms_phone: Mapped[str] = mapped_column(String(20))
    tenant_name: Mapped[str] = mapped_column(String(60))
    unit: Mapped[str] = mapped_column(String(30))
    category: Mapped[str] = mapped_column(String(60))
    urgency: Mapped[str] = mapped_column(String(10))
    action: Mapped[str] = mapped_column(String(10))
    description: Mapped[str] = mapped_column(Text)
    safety_answers: Mapped[str] = mapped_column(Text, default="{}")
    status: Mapped[str] = mapped_column(String(12), default="open")
    needs_office: Mapped[bool] = mapped_column(Boolean, default=False)
    needs_office_reason: Mapped[str | None] = mapped_column(String(200), nullable=True)
    revision: Mapped[int] = mapped_column(Integer, default=1)
    call_id: Mapped[str | None] = mapped_column(String(80), nullable=True)
    sms_status: Mapped[str] = mapped_column(String(16), default="pending")
    sms_attempts: Mapped[int] = mapped_column(Integer, default=0)
    sms_template: Mapped[str | None] = mapped_column(String(120), nullable=True)
    sms_message_id: Mapped[str | None] = mapped_column(String(80), nullable=True, unique=True)
    sms_channel: Mapped[str | None] = mapped_column(String(16), nullable=True)
    sms_status_at: Mapped[datetime | None] = mapped_column(UtcDateTime, nullable=True)
    sms_reason_code: Mapped[str | None] = mapped_column(String(40), nullable=True)
    sms_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(UtcDateTime, default=utcnow)

    @property
    def ticket(self) -> str:
        return f"WO-{TICKET_OFFSET + self.id}"


class Call(Base):
    __tablename__ = "calls"

    id: Mapped[str] = mapped_column(String(80), primary_key=True)
    session_id: Mapped[str | None] = mapped_column(String(80), nullable=True)
    from_number: Mapped[str | None] = mapped_column(String(20), nullable=True)
    to_number: Mapped[str | None] = mapped_column(String(20), nullable=True)
    mode: Mapped[str | None] = mapped_column(String(16), nullable=True)
    status: Mapped[str] = mapped_column(String(16), default="initiated")
    end_reason: Mapped[str | None] = mapped_column(String(40), nullable=True)
    failure_reason: Mapped[str | None] = mapped_column(String(60), nullable=True)
    outcome: Mapped[str | None] = mapped_column(String(24), nullable=True)
    turns: Mapped[int] = mapped_column(Integer, default=0)
    duration_seconds: Mapped[int | None] = mapped_column(Integer, nullable=True)
    started_at: Mapped[datetime] = mapped_column(UtcDateTime, default=utcnow)
    answered_at: Mapped[datetime | None] = mapped_column(UtcDateTime, nullable=True)
    ended_at: Mapped[datetime | None] = mapped_column(UtcDateTime, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(UtcDateTime, default=utcnow)


class CallTurn(Base):
    __tablename__ = "call_turns"
    __table_args__ = (Index("ix_call_turns_call", "call_id", "id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    call_id: Mapped[str] = mapped_column(ForeignKey("calls.id", ondelete="CASCADE"))
    speaker: Mapped[str] = mapped_column(String(10))
    text: Mapped[str] = mapped_column(Text)
    at: Mapped[datetime] = mapped_column(UtcDateTime, default=utcnow)


class CallEvent(Base):
    __tablename__ = "call_events"
    __table_args__ = (Index("ix_call_events_call", "call_id", "at"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    call_id: Mapped[str] = mapped_column(ForeignKey("calls.id", ondelete="CASCADE"))
    event: Mapped[str] = mapped_column(String(40))
    at: Mapped[datetime] = mapped_column(UtcDateTime)
    detail: Mapped[str | None] = mapped_column(Text, nullable=True)


class WebhookEvent(Base):
    __tablename__ = "webhook_events"
    __table_args__ = (Index("ix_webhook_events_ref", "ref", "applied"),)

    id: Mapped[str] = mapped_column(String(120), primary_key=True)
    event: Mapped[str] = mapped_column(String(60))
    ref: Mapped[str | None] = mapped_column(String(80), nullable=True)
    applied: Mapped[bool] = mapped_column(Boolean, default=False)
    received_at: Mapped[datetime] = mapped_column(UtcDateTime, default=utcnow)
    payload: Mapped[str] = mapped_column(Text)
