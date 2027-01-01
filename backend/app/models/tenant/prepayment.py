"""HMS-R047: money a patient paid online for an appointment, before there is a visit and so before there is a bill."""
from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Optional

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, Numeric, String, text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin


class AppointmentPrepayment(Base, TimestampMixin):
    """One per appointment.

    ``created`` (order made, nothing paid) → ``paid`` → ``used`` (on the visit's bill). Money that no bill takes, all of it or
    what is left: ``to_return`` (billing decides) → ``returning`` (handed to Razorpay) → ``returned``. ``to_return`` with a
    ``failure`` means that Razorpay refused.
    """

    __tablename__ = "appointment_prepayments"
    __table_args__ = (
        CheckConstraint("amount > 0 AND used_amount >= 0 AND used_amount <= amount", name="ck_prepayments_amounts"),
        CheckConstraint("status IN ('created', 'paid', 'used', 'to_return', 'returning', 'returned')", name="ck_prepayments_status"),
        Index("ix_prepayments_open", "status", postgresql_where=text("status NOT IN ('used', 'returned')")),
        Index("ix_prepayments_paid_at", "paid_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    appointment_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("appointments.id"), nullable=False, unique=True)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="created")
    amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    used_amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False, default=Decimal("0"), server_default=text("0"))
    invoice_id: Mapped[Optional[uuid.UUID]] = mapped_column(ForeignKey("invoices.id"), nullable=True)
    account: Mapped[str] = mapped_column(String(20), nullable=False, default="hospital")
    order_id: Mapped[str] = mapped_column(String(120), nullable=False, unique=True)
    payment_id: Mapped[Optional[str]] = mapped_column(String(120), nullable=True, unique=True)
    payment_method: Mapped[Optional[str]] = mapped_column(String(20), nullable=True)
    paid_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    return_reason: Mapped[Optional[str]] = mapped_column(String(300), nullable=True)
    failure: Mapped[Optional[str]] = mapped_column(String(300), nullable=True)
    gateway_refund_id: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
    returned_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    returned_by: Mapped[Optional[uuid.UUID]] = mapped_column(nullable=True)      # NULL: HMS itself


__all__ = ["AppointmentPrepayment"]
