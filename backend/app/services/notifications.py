"""Patient notifications — request side (A-05).

``send_notification`` records a patient message in the caller's transaction:
a ``notifications`` row (status ``queued``) plus an outbox event
``notification.requested`` that carries the notification ID only. It never
calls MSG91: the worker sends it (``app.services.notification_delivery``),
WhatsApp first and SMS as fallback. If the caller's transaction rolls back,
nothing is sent.

Messages are always rendered from an approved template in the tenant's
registry (``notification_templates``); there are no free-text patient bodies.
"""
from __future__ import annotations

import uuid
from typing import Any, Mapping, Optional, Sequence

from sqlalchemy.ext.asyncio import AsyncSession

from app.models.tenant.notification import Notification, NotificationChannel, NotificationStatus
from app.services.outbox import EventType, emit_event


class TemplateKey:
    APPT_CONFIRMED = "appt_confirmed"
    APPT_REMINDER = "appt_reminder"
    APPT_RESCHEDULED = "appt_rescheduled"
    APPT_CANCELLED = "appt_cancelled"
    DOCTOR_DELAYED = "doctor_delayed"
    DOCTOR_UNAVAILABLE = "doctor_unavailable"
    DOCTOR_AVAILABLE = "doctor_available"           # A-12: a disruption was undone
    PATIENT_WELCOME = "patient_welcome"
    PRESCRIPTION_READY = "prescription_ready"
    FEEDBACK_REQUEST = "feedback_request"           # HMS-R049
    LAB_REPORT_READY = "lab_report_ready"           # HMS-R050
    OTP = "otp"


# Filled in by the worker at send time, never stored.
DOCUMENT_LINK_VARIABLE = "document_link"
FEEDBACK_LINK_VARIABLE = "feedback_link"

_APPOINTMENT_VARIABLES = ["patient_name", "hospital_name", "appointment_date", "appointment_time", "doctor_name"]

# A-05b: what each template key HMS sends needs from a registered template
# (key: description, variables, channels).
TEMPLATE_KEYS: dict[str, tuple[str, list[str], list[str]]] = {
    TemplateKey.APPT_CONFIRMED: ("Appointment booked or hold confirmed", _APPOINTMENT_VARIABLES, ["whatsapp", "sms"]),
    TemplateKey.APPT_RESCHEDULED: ("Appointment moved (new time)", _APPOINTMENT_VARIABLES, ["whatsapp", "sms"]),
    TemplateKey.APPT_CANCELLED: ("Appointment cancelled", _APPOINTMENT_VARIABLES, ["whatsapp", "sms"]),
    TemplateKey.APPT_REMINDER: ("Reminder the day before and 2 hours before", _APPOINTMENT_VARIABLES,
                                ["whatsapp", "sms"]),
    TemplateKey.PATIENT_WELCOME: ("New patient registered", ["patient_name", "hospital_name", "uhid"],
                                  ["whatsapp", "sms"]),
    TemplateKey.PRESCRIPTION_READY: ("Prescription PDF link after the consultation",
                                     ["patient_name", "hospital_name", "doctor_name", DOCUMENT_LINK_VARIABLE],
                                     ["whatsapp", "sms"]),
    TemplateKey.DOCTOR_DELAYED: ("Doctor running late: new expected time (A-12)",
                                 [*_APPOINTMENT_VARIABLES, "expected_time"], ["whatsapp", "sms"]),
    TemplateKey.DOCTOR_UNAVAILABLE: ("Doctor unavailable; WhatsApp buttons reschedule / other_doctor / cancel (A-12)",
                                     _APPOINTMENT_VARIABLES, ["whatsapp", "sms"]),
    TemplateKey.DOCTOR_AVAILABLE: ("Disruption undone: the appointment stands (A-12)", _APPOINTMENT_VARIABLES,
                                   ["whatsapp", "sms"]),
    TemplateKey.FEEDBACK_REQUEST: ("Asks how the visit was, when this is turned on",
                                   ["patient_name", "hospital_name", "doctor_name", FEEDBACK_LINK_VARIABLE], ["whatsapp", "sms"]),
    TemplateKey.LAB_REPORT_READY: ("Lab report link, when the lab sends it",
                                   ["patient_name", "hospital_name", DOCUMENT_LINK_VARIABLE], ["whatsapp", "sms"]),
    TemplateKey.OTP: ("Patient sign-in code (vendors without their own OTP service, e.g. Twilio)",
                      ["otp", "expiry_minutes"], ["sms"]),
}

DEFAULT_CHANNELS: tuple[str, ...] = (NotificationChannel.WHATSAPP.value, NotificationChannel.SMS.value)
_CHANNELS = {c.value for c in NotificationChannel}


def send_notification(
    session: AsyncSession,
    patient: Any,
    template_key: str,
    variables: Mapping[str, Any],
    channels: Sequence[str] = DEFAULT_CHANNELS,
    *,
    appointment_id: Optional[uuid.UUID] = None,
    attachment: Optional[Mapping[str, Any]] = None,
    language: str = "en",
) -> Notification:
    """Queue ``template_key`` for ``patient`` (an ORM Patient or anything with ``id``).

    Adds the rows to ``session``; never flushes or commits.
    """
    channels = [str(c).lower() for c in channels]
    if not channels or any(c not in _CHANNELS for c in channels) or len(set(channels)) != len(channels):
        raise ValueError(f"notification channels must be distinct values from {sorted(_CHANNELS)}")
    patient_id = getattr(patient, "id", patient)
    if patient_id is None:
        raise ValueError("send_notification: patient id must be assigned")

    notification = Notification(
        id=uuid.uuid4(),
        patient_id=patient_id,
        appointment_id=appointment_id,
        template_key=template_key,
        language=language,
        channels=channels,
        status=NotificationStatus.QUEUED.value,
        variables={str(k): "" if v is None else str(v) for k, v in variables.items()},
        attachment=dict(attachment) if attachment else None,
    )
    session.add(notification)
    emit_event(session, EventType.NOTIFICATION_REQUESTED, ("notification", notification.id), {
        "notification_id": notification.id,
        "template_key": template_key,
        "appointment_id": appointment_id,
        "channels": channels,
    })
    return notification


async def hospital_context(session: AsyncSession, tenant_schema: Optional[str]):
    """``(hospital_name, tzinfo)`` for rendering patient message variables."""
    from sqlalchemy import select

    from app.models.public.user import Tenant
    from app.services.doctor_availability_service import tenant_timezone

    hospital_name = tenant_schema or ""
    if tenant_schema:
        try:
            name = await session.scalar(select(Tenant.hospital_name).where(Tenant.schema_name == tenant_schema))
            hospital_name = name or hospital_name
        except Exception:  # lightweight SQLite test schemas have no public.tenants
            pass
    _, tz = await tenant_timezone(session, tenant_schema)
    return hospital_name, tz
