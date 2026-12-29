"""Patient notifications (A-05; vendor-neutral since A-05b).

``NotificationTemplate`` is the tenant's template registry: one row per
(template_key, channel, language, provider) pointing at the vendor's approved
template (``provider_template_ref``: MSG91 SMS flow id or WhatsApp template name,
Twilio Content SID), with the ordered variable names it takes.

``Notification`` is one patient message request and its delivery state. It is
written by ``app.services.notifications.send_notification`` in the caller's
transaction and sent by the worker (``app.services.notification_delivery``).
``variables`` holds the rendered template values (they may include the
patient's name); the outbox event carries the notification ID only.
"""
import uuid
from datetime import datetime
from enum import StrEnum
from typing import Optional

from sqlalchemy import JSON, Boolean, CheckConstraint, DateTime, ForeignKey, Index, String, Text, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, synonym

from app.db.base import Base, TimestampMixin

_JSON = JSONB().with_variant(JSON(), "sqlite")


class NotificationChannel(StrEnum):
    WHATSAPP = "whatsapp"
    SMS = "sms"


class NotificationStatus(StrEnum):
    QUEUED = "queued"
    SENT = "sent"
    DELIVERED = "delivered"
    READ = "read"
    FAILED = "failed"


class NotificationTemplate(Base, TimestampMixin):
    __tablename__ = "notification_templates"
    __table_args__ = (
        UniqueConstraint("template_key", "channel", "language", "provider",
                         name="uq_notification_templates_key_channel_lang_provider"),
        CheckConstraint("channel IN ('whatsapp', 'sms')", name="ck_notification_templates_channel"),
        CheckConstraint("provider IN ('msg91', 'twilio')", name="ck_notification_templates_provider"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    template_key: Mapped[str] = mapped_column(String(64), nullable=False)
    channel: Mapped[str] = mapped_column(String(16), nullable=False)
    language: Mapped[str] = mapped_column(String(10), nullable=False, default="en", server_default="en")
    provider: Mapped[str] = mapped_column(String(20), nullable=False, default="msg91", server_default="msg91")
    provider_template_ref: Mapped[str] = mapped_column(String(100), nullable=False)
    dlt_template_id: Mapped[Optional[str]] = mapped_column(String(30))         # Indian SMS DLT id (reference)
    # Pre-A-05b names, kept so existing code and fixtures that build MSG91 templates keep working.
    msg91_template_id = synonym("provider_template_ref")
    whatsapp_template_name = synonym("provider_template_ref")
    variables: Mapped[list] = mapped_column(_JSON, nullable=False, default=list, server_default=text("'[]'"))
    buttons: Mapped[list] = mapped_column(_JSON, nullable=False, default=list, server_default=text("'[]'"))
    has_document: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=text("false"))
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default=text("true"))


class Notification(Base, TimestampMixin):
    __tablename__ = "notifications"
    __table_args__ = (
        CheckConstraint(
            "status IN ('queued', 'sent', 'delivered', 'read', 'failed')", name="ck_notifications_status"
        ),
        CheckConstraint("channel IS NULL OR channel IN ('whatsapp', 'sms')", name="ck_notifications_channel"),
        Index("ix_notifications_provider_message_id", "provider_message_id"),
        Index("ix_notifications_created_at", "created_at"),
        Index("ix_notifications_fallback_due", "fallback_due_at", postgresql_where=text("fallback_due_at IS NOT NULL")),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    patient_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("patients.id"), nullable=False, index=True)
    appointment_id: Mapped[Optional[uuid.UUID]] = mapped_column(ForeignKey("appointments.id"), index=True)
    template_key: Mapped[str] = mapped_column(String(64), nullable=False)
    language: Mapped[str] = mapped_column(String(10), nullable=False, default="en", server_default="en")
    channels: Mapped[list] = mapped_column(_JSON, nullable=False)            # requested order, e.g. ["whatsapp","sms"]
    channel: Mapped[Optional[str]] = mapped_column(String(16))               # channel of the latest send
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default=NotificationStatus.QUEUED.value, server_default="queued"
    )
    variables: Mapped[dict] = mapped_column(_JSON, nullable=False, default=dict)
    attachment: Mapped[Optional[dict]] = mapped_column(                      # e.g. {"type": "prescription", ...}
        JSONB(none_as_null=True).with_variant(JSON(none_as_null=True), "sqlite"))
    provider_message_id: Mapped[Optional[str]] = mapped_column(String(128))
    error: Mapped[Optional[str]] = mapped_column(Text)
    # Set and committed *before* the provider call, so a retry never sends on that channel twice.
    whatsapp_attempted_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    sms_attempted_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    fallback_due_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    sent_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    delivered_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    read_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    failed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    reply: Mapped[Optional[str]] = mapped_column(String(64))
    replied_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
