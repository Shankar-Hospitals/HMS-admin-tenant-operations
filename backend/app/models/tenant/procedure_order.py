"""A-29: minor procedure orders on a visit (dressing, suturing, nebulisation, injection ...)."""
import uuid
from datetime import datetime
from decimal import Decimal
from typing import Optional

from sqlalchemy import Boolean, CheckConstraint, DateTime, ForeignKey, Numeric, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin

PROCEDURE_STATUSES = ("ORDERED", "DONE", "CANCELLED")
BILLING_STATUSES = ("UNBILLED", "BILLED", "DECLINED")


class ProcedureOrder(Base, TimestampMixin):
    __tablename__ = "procedure_orders"
    __table_args__ = (
        CheckConstraint("status IN ('ORDERED', 'DONE', 'CANCELLED')", name="ck_procedure_orders_status"),
        CheckConstraint("billing_status IN ('UNBILLED', 'BILLED', 'DECLINED')",
                        name="ck_procedure_orders_billing_status"),
        CheckConstraint("qty > 0", name="ck_procedure_orders_qty"),
        CheckConstraint("unit_price >= 0", name="ck_procedure_orders_price"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    visit_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("visits.id"), nullable=False, index=True)
    patient_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("patients.id"), nullable=False)
    service_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("services.id"), nullable=False)
    service_name: Mapped[str] = mapped_column(String(200), nullable=False)
    qty: Mapped[Decimal] = mapped_column(Numeric(12, 3), nullable=False, default=Decimal("1"))
    # snapshotted from the visit's rate plan when ordered
    unit_price: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    rate_plan_id: Mapped[Optional[uuid.UUID]] = mapped_column(ForeignKey("rate_plans.id"))
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="ORDERED", index=True)
    notes: Mapped[Optional[str]] = mapped_column(Text)
    ordered_by: Mapped[uuid.UUID] = mapped_column(nullable=False)
    ordered_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    performed_by: Mapped[Optional[uuid.UUID]] = mapped_column()
    performed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    performed_notes: Mapped[Optional[str]] = mapped_column(Text)
    # done before payment because staff judged it urgent; billed afterwards
    urgent: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    urgent_reason: Mapped[Optional[str]] = mapped_column(Text)
    cancelled_by: Mapped[Optional[uuid.UUID]] = mapped_column()
    cancelled_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    cancel_reason: Mapped[Optional[str]] = mapped_column(Text)
    # billing is separate from the clinical status: reception bills only if the patient wants the procedure
    billing_status: Mapped[str] = mapped_column(String(20), nullable=False, default="UNBILLED", index=True)
    billed_by: Mapped[Optional[uuid.UUID]] = mapped_column()
    billed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    invoice_line_id: Mapped[Optional[uuid.UUID]] = mapped_column(ForeignKey("invoice_lines.id"))
