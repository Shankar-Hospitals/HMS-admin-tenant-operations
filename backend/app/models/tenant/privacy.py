"""A-48: DPDP privacy notice and patient consent record.

``privacy_notices`` holds the hospital's notice, one immutable row per version (English text and the text in the
hospital's local language). The highest version is the current notice.

``patient_consents`` holds one row per patient, notice version and purpose (``treatment``, ``messaging``,
``research``): whether consent was given, when, through which channel and by whom it was captured, and when it
was withdrawn. The latest row for a purpose is the patient's current answer for it.
"""
import uuid
from datetime import datetime
from typing import Optional

from sqlalchemy import Boolean, CheckConstraint, DateTime, ForeignKey, Integer, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base

PURPOSES = ("treatment", "messaging", "research")
CHANNELS = ("reception", "public", "patient_app")


class PrivacyNotice(Base):
    __tablename__ = "privacy_notices"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    version: Mapped[int] = mapped_column(Integer, nullable=False, unique=True)
    text_en: Mapped[str] = mapped_column(Text, nullable=False)
    local_language: Mapped[Optional[str]] = mapped_column(String(10))     # e.g. "kn", "hi", "ta"
    text_local: Mapped[Optional[str]] = mapped_column(Text)
    published_by: Mapped[Optional[uuid.UUID]] = mapped_column()
    published_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class PatientConsent(Base):
    __tablename__ = "patient_consents"
    __table_args__ = (
        CheckConstraint("purpose IN ('treatment', 'messaging', 'research')", name="ck_patient_consents_purpose"),
        CheckConstraint("channel IN ('reception', 'public', 'patient_app')", name="ck_patient_consents_channel"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    patient_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("patients.id"), nullable=False, index=True)
    notice_version: Mapped[int] = mapped_column(Integer, nullable=False)
    purpose: Mapped[str] = mapped_column(String(20), nullable=False)
    granted: Mapped[bool] = mapped_column(Boolean, nullable=False)
    channel: Mapped[str] = mapped_column(String(20), nullable=False)
    given_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    captured_by: Mapped[Optional[uuid.UUID]] = mapped_column()           # staff user; NULL when the patient gave it online
    withdrawn_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    withdrawn_by: Mapped[Optional[uuid.UUID]] = mapped_column()
    withdraw_reason: Mapped[Optional[str]] = mapped_column(Text)
