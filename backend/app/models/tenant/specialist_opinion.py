"""A-64: specialist opinions — the visit's doctor asks another doctor a question and keeps the patient."""
import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Optional

from sqlalchemy import Boolean, CheckConstraint, Date, DateTime, ForeignKey, Integer, Numeric, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin


class SpecialistOpinion(Base, TimestampMixin):
    __tablename__ = "specialist_opinions"
    __table_args__ = (
        CheckConstraint("status IN ('REQUESTED', 'SEE_PATIENT', 'ANSWERED', 'DECLINED', 'CANCELLED')",
                        name="ck_specialist_opinions_status"),
        CheckConstraint("urgency IN ('routine', 'urgent')", name="ck_specialist_opinions_urgency"),
        CheckConstraint("billing_status IN ('NONE', 'UNBILLED', 'BILLED')", name="ck_specialist_opinions_billing"),
        CheckConstraint("to_doctor_id IS NOT NULL OR to_department_id IS NOT NULL",
                        name="ck_specialist_opinions_target"),
        CheckConstraint("fee >= 0", name="ck_specialist_opinions_fee"),
        CheckConstraint("status <> 'ANSWERED' OR (findings IS NOT NULL AND signed_at IS NOT NULL)",
                        name="ck_specialist_opinions_signed"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    visit_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("visits.id"), nullable=False, index=True)
    patient_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("patients.id"), nullable=False, index=True)
    # Who asked. The visit's current doctor (visits.doctor_id) receives the answer, so it follows a hand-over.
    from_doctor_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("doctors.id"), nullable=False)
    # A request to a department has no doctor until one of its doctors takes it.
    to_doctor_id: Mapped[Optional[uuid.UUID]] = mapped_column(ForeignKey("doctors.id"), index=True)
    to_department_id: Mapped[Optional[uuid.UUID]] = mapped_column(ForeignKey("departments.id"), index=True)
    question: Mapped[str] = mapped_column(Text, nullable=False)
    urgency: Mapped[str] = mapped_column(String(10), nullable=False, default="routine")
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="REQUESTED", index=True)

    # The specialist asked to see the patient
    see_patient_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    token_no: Mapped[Optional[int]] = mapped_column(Integer)
    token_date: Mapped[Optional[date]] = mapped_column(Date)
    called_in_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    visit_declined_reason: Mapped[Optional[str]] = mapped_column(Text)   # the patient did not want to be seen

    # The opinion: a draft until signed, never changed afterwards
    findings: Mapped[Optional[str]] = mapped_column(Text)
    advice: Mapped[Optional[str]] = mapped_column(Text)
    suggested_medicines: Mapped[Optional[str]] = mapped_column(Text)
    advise_visit: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    signed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    signed_by: Mapped[Optional[uuid.UUID]] = mapped_column()
    signed_name: Mapped[Optional[str]] = mapped_column(String(255))
    signed_registration: Mapped[Optional[str]] = mapped_column(String(255))
    read_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    read_by: Mapped[Optional[uuid.UUID]] = mapped_column()

    # Declined by the specialist, or cancelled by the visit's doctor
    closed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    closed_by: Mapped[Optional[uuid.UUID]] = mapped_column()
    close_reason: Mapped[Optional[str]] = mapped_column(Text)

    fee: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False, default=Decimal("0"))
    billing_status: Mapped[str] = mapped_column(String(20), nullable=False, default="NONE", index=True)
    billed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    billed_by: Mapped[Optional[uuid.UUID]] = mapped_column()
    invoice_line_id: Mapped[Optional[uuid.UUID]] = mapped_column(ForeignKey("invoice_lines.id"))


class SpecialistOpinionFile(Base, TimestampMixin):
    """An ECG, X-ray or outside report attached to the request."""

    __tablename__ = "specialist_opinion_files"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    opinion_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("specialist_opinions.id"), nullable=False, index=True)
    label: Mapped[str] = mapped_column(String(120), nullable=False)
    content_type: Mapped[str] = mapped_column(String(50), nullable=False)
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    file_key: Mapped[str] = mapped_column(String(255), nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    uploaded_by: Mapped[uuid.UUID] = mapped_column(nullable=False)
