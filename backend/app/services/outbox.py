"""Transactional outbox helpers (A-03).

``emit_event`` adds an ``outbox_events`` row to the caller's session. It never
flushes or commits: the event becomes durable only if the caller's transaction
commits, and disappears if it rolls back. Side effects (patient messages, CRM,
jobs) are run later by the worker (A-04), never from the request handler.

Payloads carry IDs and non-sensitive fields only. Keys that look like personal
data (names, phone numbers, e-mail, Aadhaar, UHID, ...) are rejected.
"""
from __future__ import annotations

import re
import uuid
from datetime import date, datetime
from decimal import Decimal
from enum import Enum
from typing import Any, Mapping

from sqlalchemy.ext.asyncio import AsyncSession

from app.models.tenant.outbox_event import OutboxEvent, OutboxStatus


class EventType:
    APPOINTMENT_BOOKED = "appointment.booked"
    APPOINTMENT_RESCHEDULED = "appointment.rescheduled"
    APPOINTMENT_CANCELLED = "appointment.cancelled"
    APPOINTMENT_CHECKED_IN = "appointment.checked_in"
    APPOINTMENT_NO_SHOW = "appointment.no_show"          # A-10
    APPOINTMENT_COMPLETED = "appointment.completed"      # A-10
    APPOINTMENT_HELD = "appointment.held"                # A-11
    APPOINTMENT_HOLD_EXPIRED = "appointment.hold_expired"  # A-11
    DISRUPTION_CREATED = "schedule.disruption_created"        # A-12
    DISRUPTION_CANCELLED = "schedule.disruption_cancelled"    # A-12
    APPOINTMENT_NO_SHOW_REVERTED = "appointment.no_show_reverted"   # A-10a: admin correction
    VISIT_CLOSED = "visit.closed"
    INVOICE_PAID = "invoice.paid"
    REFUND_REQUESTED = "refund.requested"                # HMS-R044: return money paid online
    PREPAYMENT_RETURN_REQUESTED = "prepayment.return_requested"   # HMS-R047: return money paid while booking
    NOTIFICATION_REQUESTED = "notification.requested"
    NOTIFICATION_SMS_FALLBACK = "notification.sms_fallback"
    NOTIFICATION_REPLY_RECEIVED = "notification.reply_received"
    PATIENT_OTP_REQUESTED = "patient.otp_requested"      # A-08; payload: challenge_id only
    PICTURE_SUGGESTION_REQUESTED = "picture.suggestion_requested"   # A-60; no payload, the id is the aggregate
    VITALS_CRITICAL = "vitals.critical"                  # A-49: completed vitals with abnormal flags


_SENSITIVE_KEY = re.compile(
    r"(^|_)(name|phone|mobile|email|aadhaar|aadhar|address|dob|password|secret|otp|uhid)($|_)"
    r"|date_of_birth|first_name|last_name|full_name",
    re.IGNORECASE,
)


class SensitivePayloadError(ValueError):
    """Raised when an outbox payload contains a key that may hold personal data."""


def _json_safe(value: Any, path: str = "payload") -> Any:
    if isinstance(value, Mapping):
        out = {}
        for key, item in value.items():
            key = str(key)
            if _SENSITIVE_KEY.search(key):
                raise SensitivePayloadError(f"outbox payload key '{path}.{key}' may contain personal data")
            out[key] = _json_safe(item, f"{path}.{key}")
        return out
    if isinstance(value, (list, tuple, set)):
        return [_json_safe(item, path) for item in value]
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, Enum):
        return value.value
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    raise TypeError(f"outbox payload value at '{path}' has unsupported type {type(value).__name__}")


def _aggregate_type(aggregate: Any) -> str:
    return re.sub(r"(?<!^)(?=[A-Z])", "_", type(aggregate).__name__).lower()


def emit_event(
    session: AsyncSession,
    event_type: str,
    aggregate: Any,
    payload: Mapping[str, Any] | None = None,
) -> OutboxEvent:
    """Record ``event_type`` for ``aggregate`` in the current transaction.

    ``aggregate`` is an ORM instance with an assigned ``id`` (its type name, in
    snake_case, becomes ``aggregate_type``) or an ``(aggregate_type, id)`` tuple.
    Adds the row to ``session``; never flushes or commits.
    """
    if isinstance(aggregate, tuple):
        aggregate_type, aggregate_id = aggregate
    else:
        aggregate_type, aggregate_id = _aggregate_type(aggregate), getattr(aggregate, "id", None)
    if aggregate_id is None:
        raise ValueError("emit_event: aggregate id must be assigned before emitting")
    if not isinstance(aggregate_id, uuid.UUID):
        aggregate_id = uuid.UUID(str(aggregate_id))

    event = OutboxEvent(
        id=uuid.uuid4(),
        event_type=event_type,
        aggregate_type=aggregate_type,
        aggregate_id=aggregate_id,
        payload=_json_safe(dict(payload or {})),
        attempts=0,
        status=OutboxStatus.PENDING.value,
    )
    session.add(event)
    return event


# ── Domain payload builders (IDs and non-sensitive fields only) ───────────────

def appointment_payload(appt: Any) -> dict[str, Any]:
    return {
        "appointment_id": appt.id,
        "patient_id": appt.patient_id,
        "doctor_id": appt.doctor_id,
        "department_id": appt.department_id,
        "slot_time": appt.slot_time,
        "appointment_type": appt.type,
        "channel": getattr(appt, "channel", None),
        "appt_type": getattr(appt, "appt_type", None),
        "facility_id": getattr(appt, "facility_id", None),
        "status": appt.status,
    }


def emit_visit_closed(session: AsyncSession, visit: Any) -> OutboxEvent:
    return emit_event(session, EventType.VISIT_CLOSED, ("visit", visit.id), {
        "visit_id": visit.id,
        "patient_id": visit.patient_id,
        "doctor_id": getattr(visit, "doctor_id", None),
        "department_id": getattr(visit, "department_id", None),
        "appointment_id": getattr(visit, "appointment_id", None),
        "closed_at": getattr(visit, "closed_at", None),
    })


def emit_invoice_paid(session: AsyncSession, invoice: Any) -> OutboxEvent:
    """Call when an invoice has just become fully paid (status 'paid')."""
    return emit_event(session, EventType.INVOICE_PAID, ("invoice", invoice.id), {
        "invoice_id": invoice.id,
        "visit_id": invoice.visit_id,
        "source": getattr(invoice, "source", None),
        "total": Decimal(str(invoice.total)) if invoice.total is not None else None,
        "paid_amount": Decimal(str(invoice.paid_amount)) if getattr(invoice, "paid_amount", None) is not None else None,
        "payment_method": invoice.payment_method,
        "paid_at": invoice.paid_at,
    })
