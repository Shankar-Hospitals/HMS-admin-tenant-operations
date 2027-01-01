"""Patient notifications — delivery side, run by the worker (A-05).

Outbox handlers:

* ``notification.requested`` — try each requested channel in order (WhatsApp,
  then SMS). The first successful send marks the notification ``sent``. After a
  WhatsApp send, ``fallback_due_at`` is set; if no delivery report arrives by
  then, the per-tenant ``notification_fallback`` job emits
  ``notification.sms_fallback``.
* ``notification.sms_fallback`` — send the SMS once.

Duplicate protection: before each provider call, ``<channel>_attempted_at`` is
set and committed. A retried event never sends on a channel that already has
an attempt recorded. The only exception is an SMS the provider definitely
rejected (an HTTP or connection error before acceptance): the marker is
cleared and the outbox retries it with backoff. A timeout is ambiguous, so it
is never retried. Errors stored on the notification name the channel and the
reason only, never patient data.
"""
from __future__ import annotations

import logging
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from typing import Any, Awaitable, Callable, Optional

from fastapi import HTTPException
from sqlalchemy import func, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import settings
from app.integrations.messaging import MessagingTimeoutError
from app.models.public.user import Tenant
from app.models.tenant.appointment import Appointment
from app.models.tenant.lab_order import LabOrder
from app.models.tenant.notification import Notification, NotificationChannel, NotificationStatus, NotificationTemplate
from app.models.tenant.patient import Patient
from app.services import consent
from app.models.tenant.prescription import Prescription
from app.services.appointment_links import LINK_VARIABLE, AppointmentLinkError, link_url
from app.services.document_links import DocumentLinkError, document_link_url
from app.services.notifications import DOCUMENT_LINK_VARIABLE, FEEDBACK_LINK_VARIABLE
from app.models.tenant.outbox_event import OutboxEvent, OutboxStatus
from app.services.outbox import EventType, emit_event
from app.services.prescription_document import PrescriptionDocumentError, ensure_patient_copy_document
from app.worker.outbox_consumer import HandlerRegistry, OutboxMessage, quoted_schema

logger = logging.getLogger(__name__)

WHATSAPP, SMS = NotificationChannel.WHATSAPP.value, NotificationChannel.SMS.value
_LABEL = {WHATSAPP: "WhatsApp", SMS: "SMS"}
_ERROR_CHARS = 1000

ResolveClient = Callable[[str, str], Awaitable[Optional[Any]]]


# A-48: recorded on a notification not sent because the patient has no messaging consent.
CONSENT_SKIPPED = "not sent: patient has not consented to non-essential messages"


class RetryableDeliveryError(Exception):
    """Raised so the outbox retries the event later (the provider rejected an SMS before accepting it)."""


async def default_resolve_client(tenant_schema: str, channel: str) -> Optional[Any]:
    """The messaging adapter of the vendor the tenant selected for ``channel`` (A-05b), or None when not configured."""
    from app.db.engine import AsyncSessionLocal
    from app.models.public.user import Tenant
    from app.services.tenant_integration_service import get_messaging_provider

    async with AsyncSessionLocal() as session:
        await session.execute(text("SET search_path TO public"))
        tenant_id = await session.scalar(select(Tenant.id).where(Tenant.schema_name == tenant_schema))
        if tenant_id is None:
            return None
        try:
            return await get_messaging_provider(session=session, tenant_id=tenant_id, channel=channel.upper())
        except (KeyError, ValueError) as exc:
            logger.info("%s messaging not available for tenant schema=%s: %s", channel, tenant_schema, exc)
            return None


class _Unsendable(Exception):
    """This channel cannot be used for this notification (nothing was sent)."""


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _append_error(n: Notification, channel: str, reason: str) -> None:
    line = f"{_LABEL.get(channel, channel)}: {reason}"
    n.error = (f"{n.error}; {line}" if n.error else line)[:_ERROR_CHARS]


class NotificationDelivery:
    def __init__(
        self,
        session_factory: Optional[async_sessionmaker] = None,
        resolve_client: ResolveClient = default_resolve_client,
        *,
        fallback_delay_seconds: float = settings.WHATSAPP_FALLBACK_DELAY_SECONDS,
        max_attempts: int = settings.OUTBOX_MAX_ATTEMPTS,
    ) -> None:
        if session_factory is None:
            from app.db.engine import AsyncSessionLocal
            session_factory = AsyncSessionLocal
        self.session_factory = session_factory
        self.resolve_client = resolve_client
        self.fallback_delay = timedelta(seconds=fallback_delay_seconds)
        self.max_attempts = max_attempts

    def register(self, registry: HandlerRegistry) -> None:
        registry.register(EventType.NOTIFICATION_REQUESTED)(self.handle_requested)
        registry.register(EventType.NOTIFICATION_SMS_FALLBACK)(self.handle_sms_fallback)

    @asynccontextmanager
    async def _session(self, schema: str):
        async with self.session_factory() as session:
            await session.execute(text(f"SET search_path TO {quoted_schema(schema)}, public"))
            yield session

    # ── outbox handlers ──────────────────────────────────────────────────────

    async def handle_requested(self, message: OutboxMessage) -> None:
        schema, nid = message.tenant_schema, uuid.UUID(str(message.payload["notification_id"]))
        last_attempt = message.attempts >= self.max_attempts
        async with self._session(schema) as s:
            n = await s.get(Notification, nid, with_for_update=True)
            if n is None or n.status != NotificationStatus.QUEUED.value:
                return
            # A-48: a reminder or other non-essential message is not sent when the patient declined or withdrew
            # messaging consent. Checked at send time, so a withdrawal after queueing still stops it.
            if not await consent.messaging_allowed(s, n.patient_id, n.template_key):
                n.status, n.failed_at = NotificationStatus.FAILED.value, _now()
                n.error = CONSENT_SKIPPED
                await s.commit()
                logger.info("notification %s not sent: no messaging consent", nid)
                return
            channels = list(n.channels)
        for channel in channels:
            if await self._attempt(schema, nid, channel, allowed={NotificationStatus.QUEUED.value},
                                   last_attempt=last_attempt):
                return
        async with self._session(schema) as s:
            n = await s.get(Notification, nid, with_for_update=True)
            if n is not None and n.status == NotificationStatus.QUEUED.value:
                n.status, n.failed_at = NotificationStatus.FAILED.value, _now()
                n.error = n.error or "outcome of an earlier send attempt is unknown; not resent"
                await s.commit()

    async def handle_sms_fallback(self, message: OutboxMessage) -> None:
        schema, nid = message.tenant_schema, uuid.UUID(str(message.payload["notification_id"]))
        await self._attempt(schema, nid, SMS,
                            allowed={NotificationStatus.SENT.value, NotificationStatus.FAILED.value},
                            last_attempt=message.attempts >= self.max_attempts, fallback=True)

    # ── one channel ──────────────────────────────────────────────────────────

    async def _attempt(self, schema: str, nid: uuid.UUID, channel: str, *, allowed: set[str],
                       last_attempt: bool, fallback: bool = False) -> bool:
        """Try ``channel`` once; True if sent. Raises RetryableDeliveryError for a retriable SMS rejection."""
        attempted_attr = f"{channel}_attempted_at"
        async with self._session(schema) as s:
            n = await s.get(Notification, nid, with_for_update=True)
            if n is None or n.status not in allowed or channel not in n.channels:
                return False
            if fallback and (n.channel != WHATSAPP or n.sms_attempted_at is not None):
                return False
            if getattr(n, attempted_attr) is not None:
                return False   # already tried on this channel: never send twice
            try:
                request = await self._prepare(s, schema, n, channel)
            except _Unsendable as exc:
                _append_error(n, channel, str(exc))
                await s.commit()
                return False
            setattr(n, attempted_attr, _now())
            await s.commit()

        client, send = request
        try:
            result = await send()
        except MessagingTimeoutError:
            await self._record_failure(schema, nid, channel, "provider request timed out (not retried to avoid a duplicate)")
            return False
        except Exception as exc:
            reason = str(exc)[:200] or type(exc).__name__
            if channel == SMS and not last_attempt and not isinstance(exc, ValueError):
                await self._record_failure(schema, nid, channel, f"{reason} (will retry)", release=attempted_attr)
                raise RetryableDeliveryError(f"SMS send failed for notification {nid}") from None
            await self._record_failure(schema, nid, channel, reason)
            return False

        async with self._session(schema) as s:
            n = await s.get(Notification, nid, with_for_update=True)
            now = _now()
            n.status, n.channel, n.sent_at, n.failed_at = NotificationStatus.SENT.value, channel, now, None
            request_id = (result.get("message_id") or result.get("request_id")) if isinstance(result, dict) else None
            n.provider_message_id = str(request_id) if request_id else None
            wants_sms_later = channel == WHATSAPP and SMS in n.channels and n.sms_attempted_at is None
            n.fallback_due_at = now + self.fallback_delay if wants_sms_later else None
            await s.commit()
        logger.info("notification %s sent via %s", nid, channel)
        return True

    async def _record_failure(self, schema: str, nid: uuid.UUID, channel: str, reason: str, *,
                              release: Optional[str] = None) -> None:
        async with self._session(schema) as s:
            n = await s.get(Notification, nid, with_for_update=True)
            if n is None:
                return
            _append_error(n, channel, reason)
            if release:
                setattr(n, release, None)
            await s.commit()
        logger.warning("notification %s: %s send failed", nid, channel)

    async def _prepare(self, s: AsyncSession, schema: str, n: Notification, channel: str):
        # A-05b: the vendor comes from the tenant's route for this channel; the template must be that vendor's.
        client = await self.resolve_client(schema, channel)
        if client is None:
            raise _Unsendable("channel is not configured for this hospital")
        provider = getattr(client, "provider_name", "msg91")
        template = await s.scalar(select(NotificationTemplate).where(
            NotificationTemplate.template_key == n.template_key,
            NotificationTemplate.channel == channel,
            NotificationTemplate.language == n.language,
            NotificationTemplate.provider == provider,
            NotificationTemplate.is_active.is_(True),
        ))
        if template is None:
            raise _Unsendable(f"no active {provider} template '{n.template_key}' ({n.language})")
        patient = await s.get(Patient, n.patient_id)
        phone = (patient.phone or "").strip() if patient else ""
        if not phone:
            raise _Unsendable("patient has no phone number")

        names = list(template.variables or [])
        link = None
        if template.has_document or DOCUMENT_LINK_VARIABLE in names:
            link = await self._document_link(s, schema, n)
        values = []
        for name in names:
            if name == DOCUMENT_LINK_VARIABLE:
                values.append(link)
            elif name == LINK_VARIABLE:
                values.append(await self._appointment_link(s, schema, n))
            elif name == FEEDBACK_LINK_VARIABLE:
                values.append(await self._feedback_link(s, schema, n))
            elif name in (n.variables or {}):
                values.append(str(n.variables[name]))
            else:
                raise _Unsendable(f"missing template variable '{name}'")

        buttons = [f"hms:{n.id}:{code}" for code in (template.buttons or [])] if channel == WHATSAPP else []
        document = link if channel == WHATSAPP and template.has_document else None
        ref, language = template.provider_template_ref, template.language

        async def send():
            return await client.send_template(
                channel=channel, to=phone, template_ref=ref, language=language, values=values,
                button_payloads=buttons, document_url=document,
                document_filename=(
                    "lab-report.pdf" if (n.attachment or {}).get("type") == "lab_report" else "prescription.pdf") if document else None,
            )
        return client, send

    async def _feedback_link(self, s: AsyncSession, schema: str, n: Notification) -> str:
        """HMS-R049: made here and not stored, like the others."""
        from app.services.feedback import link_url as feedback_url
        visit_id = (n.variables or {}).get("visit_id")
        if not visit_id:
            raise _Unsendable("template needs a visit but the notification has none")
        try:
            return feedback_url(schema, await s.scalar(select(Tenant.slug).where(Tenant.schema_name == schema)), uuid.UUID(visit_id))
        except AppointmentLinkError as exc:
            raise _Unsendable(str(exc)) from None

    async def _appointment_link(self, s: AsyncSession, schema: str, n: Notification) -> str:
        """HMS-R047: made here and not stored, like the document link."""
        appt = await s.get(Appointment, n.appointment_id) if n.appointment_id else None
        if appt is None:
            raise _Unsendable("template needs an appointment but the notification has none")
        try:
            return link_url(schema, await s.scalar(select(Tenant.slug).where(Tenant.schema_name == schema)), appt.id, appt.slot_time)
        except AppointmentLinkError as exc:
            raise _Unsendable(str(exc)) from None

    async def _document_link(self, s: AsyncSession, schema: str, n: Notification) -> str:
        attachment = n.attachment or {}
        if attachment.get("type") == "lab_report":
            return await self._lab_report_link(s, schema, uuid.UUID(str(attachment["lab_order_id"])))
        if attachment.get("type") != "prescription":
            raise _Unsendable("template needs a document but the notification has none")
        rx = await s.get(Prescription, uuid.UUID(str(attachment["prescription_id"])))
        if rx is None:
            raise _Unsendable("prescription not found")
        document = await ensure_patient_copy_document(s, rx)   # PrescriptionDocumentError → outbox retry
        try:
            return document_link_url(schema, document.id)
        except DocumentLinkError as exc:
            raise _Unsendable(str(exc)) from None

    async def _lab_report_link(self, s: AsyncSession, schema: str, order_id: uuid.UUID) -> str:
        """HMS-R050: the report as it is when the message goes out."""
        from app.services import lab_report_document
        order = await s.scalar(select(LabOrder).where(LabOrder.id == order_id).with_for_update())
        if order is None:
            raise _Unsendable("lab order not found")
        try:
            document = await lab_report_document.ensure(s, order, None, schema)
        except HTTPException as exc:
            if exc.status_code == 503:
                raise PrescriptionDocumentError("lab report generation failed") from exc     # outbox retry
            raise _Unsendable(str(exc.detail)) from None
        try:
            return document_link_url(schema, document.id)
        except DocumentLinkError as exc:
            raise _Unsendable(str(exc)) from None

    # ── periodic jobs ────────────────────────────────────────────────────────

    async def clear_old_variables(self, schema: str, now: Optional[datetime] = None) -> int:
        """A-11 (data minimisation): empty ``variables`` (patient first name, UHID, …) of notifications
        sent or failed more than ``NOTIFICATION_VARIABLES_RETENTION_DAYS`` ago. Template key, status and
        timestamps stay for the audit trail. Queued notifications are never touched."""
        cutoff = (now or _now()) - timedelta(days=settings.NOTIFICATION_VARIABLES_RETENTION_DAYS)
        async with self._session(schema) as s:
            result = await s.execute(
                update(Notification)
                .where(
                    Notification.status != NotificationStatus.QUEUED.value,
                    func.coalesce(Notification.sent_at, Notification.failed_at) < cutoff,
                    Notification.variables != {},
                )
                .values(variables={})
                .execution_options(synchronize_session=False)
            )
            await s.commit()
        cleared = result.rowcount or 0
        if cleared:
            logger.info("cleared variables of %d old notification(s) in tenant schema=%s", cleared, schema)
        return cleared

    async def fail_dead_notifications(self, schema: str, now: Optional[datetime] = None) -> int:
        """A-10a: notifications still ``queued`` whose ``notification.requested`` event went ``dead``
        (retries exhausted, e.g. repeated document failures) become ``failed``."""
        now = now or _now()
        dead = select(OutboxEvent.aggregate_id).where(
            OutboxEvent.aggregate_type == "notification",
            OutboxEvent.event_type == EventType.NOTIFICATION_REQUESTED,
            OutboxEvent.status == OutboxStatus.DEAD.value,
        )
        async with self._session(schema) as s:
            rows = (await s.execute(
                select(Notification)
                .where(Notification.status == NotificationStatus.QUEUED.value, Notification.id.in_(dead))
                .limit(200)
                .with_for_update(skip_locked=True)
            )).scalars().all()
            for n in rows:
                n.status, n.failed_at = NotificationStatus.FAILED.value, now
                reason = "delivery gave up: the send job failed on every retry"
                n.error = f"{n.error}; {reason}" if n.error else reason
            await s.commit()
        if rows:
            logger.warning("%d notification(s) failed after their send job died in tenant schema=%s", len(rows), schema)
        return len(rows)

    async def schedule_fallbacks(self, schema: str, now: Optional[datetime] = None) -> int:
        """Queue an SMS for WhatsApp messages still undelivered (or failed) at ``fallback_due_at``."""
        now = now or _now()
        async with self._session(schema) as s:
            rows = (await s.execute(
                select(Notification)
                .where(
                    Notification.fallback_due_at.is_not(None),
                    Notification.fallback_due_at <= now,
                    Notification.channel == WHATSAPP,
                    Notification.status.in_([NotificationStatus.SENT.value, NotificationStatus.FAILED.value]),
                    Notification.sms_attempted_at.is_(None),
                )
                .order_by(Notification.fallback_due_at)
                .limit(100)
                .with_for_update(skip_locked=True)
            )).scalars().all()
            for n in rows:
                n.fallback_due_at = None
                emit_event(s, EventType.NOTIFICATION_SMS_FALLBACK, ("notification", n.id),
                           {"notification_id": n.id, "template_key": n.template_key})
            await s.commit()
        return len(rows)
