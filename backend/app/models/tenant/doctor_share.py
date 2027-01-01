"""A-32 (HMS-R053): what consultants get of the fees, and the monthly statements.

* ``DoctorShareTerms``: from a month on, whether the doctor is a consultant, the fixed amount a month and what the hospital
  keeps of the consultation fees after it. ``ProcedureShare``: from a month on, what a consultant gets for a procedure.
* ``DoctorShareMonth``: a month that finance closed. ``DoctorShareEntry``: its lines, never changed afterwards. ``sign`` is 1
  for a charge that counts from this month on, -1 for one taken back, 0 for what was added to reach the fixed amount.
"""
import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Optional

from sqlalchemy import Boolean, CheckConstraint, Date, DateTime, ForeignKey, Numeric, SmallInteger, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin


class DoctorShareTerms(Base, TimestampMixin):
    __tablename__ = "doctor_share_terms"
    __table_args__ = (
        UniqueConstraint("doctor_id", "effective_from", name="uq_doctor_share_terms_month"),
        CheckConstraint("monthly_amount >= 0 AND hospital_part >= 0", name="ck_doctor_share_terms_amounts"),
        CheckConstraint("hospital_kind IN ('amount', 'percent') AND (hospital_kind = 'amount' OR hospital_part <= 100)", name="ck_doctor_share_terms_kind"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    doctor_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("doctors.id"), nullable=False)
    effective_from: Mapped[date] = mapped_column(Date, nullable=False)          # first day of a month
    is_consultant: Mapped[bool] = mapped_column(Boolean, nullable=False)
    monthly_amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    guaranteed: Mapped[bool] = mapped_column(Boolean, nullable=False)           # paid also when the fees do not reach it
    hospital_kind: Mapped[str] = mapped_column(String(10), nullable=False)      # amount per consultation | percent of the fee
    hospital_part: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    created_by: Mapped[uuid.UUID] = mapped_column(nullable=False)


class ProcedureShare(Base, TimestampMixin):
    __tablename__ = "procedure_shares"
    __table_args__ = (
        UniqueConstraint("service_id", "effective_from", name="uq_procedure_shares_month"),
        CheckConstraint("doctor_part >= 0 AND doctor_kind IN ('amount', 'percent') AND (doctor_kind = 'amount' OR doctor_part <= 100)",
                        name="ck_procedure_shares_part"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    service_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("services.id"), nullable=False)
    effective_from: Mapped[date] = mapped_column(Date, nullable=False)          # first day of a month
    doctor_kind: Mapped[str] = mapped_column(String(10), nullable=False)        # amount each | percent of the price
    doctor_part: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    created_by: Mapped[uuid.UUID] = mapped_column(nullable=False)


class DoctorShareMonth(Base):
    __tablename__ = "doctor_share_months"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    month: Mapped[date] = mapped_column(Date, nullable=False, unique=True)      # its first day
    total: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    closed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    closed_by: Mapped[uuid.UUID] = mapped_column(nullable=False)


class DoctorShareEntry(Base):
    __tablename__ = "doctor_share_entries"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    month_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("doctor_share_months.id"), nullable=False, index=True)
    doctor_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("doctors.id"), nullable=False, index=True)
    kind: Mapped[str] = mapped_column(String(20), nullable=False)        # consultation | procedure | package | fixed | none
    sign: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    ref: Mapped[Optional[uuid.UUID]] = mapped_column(index=True)         # the bill line, or the part of the patient's package
    visit_id: Mapped[Optional[uuid.UUID]] = mapped_column(ForeignKey("visits.id"))
    day: Mapped[date] = mapped_column(Date, nullable=False)              # of the visit
    description: Mapped[str] = mapped_column(String(300), nullable=False)
    fee: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    share: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)


__all__ = ["DoctorShareEntry", "DoctorShareMonth", "DoctorShareTerms", "ProcedureShare"]
