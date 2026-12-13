"""Referrals (A-18): internal cross-consults with a linked appointment, and external referral letters."""
import uuid
from datetime import datetime
from typing import Optional

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin

REFERRAL_KINDS = ("internal", "external")
REFERRAL_STATUSES = ("REFERRED", "BOOKED", "SEEN", "CANCELLED")


class Referral(Base, TimestampMixin):
    __tablename__ = "referrals"
    __table_args__ = (
        CheckConstraint("kind IN ('internal', 'external')", name="ck_referrals_kind"),
        CheckConstraint("status IN ('REFERRED', 'BOOKED', 'SEEN', 'CANCELLED')", name="ck_referrals_status"),
        CheckConstraint("urgency IN ('routine', 'urgent')", name="ck_referrals_urgency"),
        CheckConstraint("kind = 'external' OR to_doctor_id IS NOT NULL", name="ck_referrals_internal_doctor"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    referral_number: Mapped[str] = mapped_column(String(20), nullable=False, unique=True)
    visit_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("visits.id"), nullable=False, index=True)
    patient_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("patients.id"), nullable=False, index=True)
    from_doctor_id: Mapped[Optional[uuid.UUID]] = mapped_column(ForeignKey("doctors.id"), nullable=True)
    kind: Mapped[str] = mapped_column(String(10), nullable=False)
    to_doctor_id: Mapped[Optional[uuid.UUID]] = mapped_column(ForeignKey("doctors.id"), nullable=True, index=True)
    to_department_id: Mapped[Optional[uuid.UUID]] = mapped_column(ForeignKey("departments.id"), nullable=True)
    external_doctor_name: Mapped[Optional[str]] = mapped_column(String(255))
    external_facility: Mapped[Optional[str]] = mapped_column(String(255))
    external_specialty: Mapped[Optional[str]] = mapped_column(String(255))
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    clinical_summary: Mapped[Optional[str]] = mapped_column(Text)
    urgency: Mapped[str] = mapped_column(String(10), nullable=False, default="routine")
    status: Mapped[str] = mapped_column(String(10), nullable=False, default="REFERRED")
    appointment_id: Mapped[Optional[uuid.UUID]] = mapped_column(ForeignKey("appointments.id"), nullable=True,
                                                                 unique=True)
    created_by: Mapped[Optional[uuid.UUID]] = mapped_column(nullable=True)
    seen_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    cancelled_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    cancelled_by: Mapped[Optional[uuid.UUID]] = mapped_column(nullable=True)
    cancel_reason: Mapped[Optional[str]] = mapped_column(Text)
