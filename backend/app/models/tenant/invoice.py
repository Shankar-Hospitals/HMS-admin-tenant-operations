from typing import Optional
import uuid
from datetime import datetime

from decimal import Decimal

from sqlalchemy import Boolean, CheckConstraint, DateTime, ForeignKey, Index, Integer, Numeric, String, Text, UniqueConstraint, func, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin


# A-14: ``source`` of the visit's consolidated bill (consultation, lab and procedure lines). One open visit bill
# per visit; pharmacy dispenses keep their own invoice (``pharmacy_dispense``) because payment gates the dispense.
VISIT_BILL_SOURCE = "visit"
# HMS-R044: the lab charges of a visit, on a bill of their own, where the lab has its own payment account
LAB_BILL_SOURCE = "visit_lab"
CLOSED_INVOICE_STATUSES = ("cancelled", "refunded")


class Invoice(Base, TimestampMixin):
    __tablename__ = "invoices"
    __table_args__ = (
        UniqueConstraint("pharmacy_dispense_id", name="uq_invoices_pharmacy_dispense"),
        UniqueConstraint("lab_order_id", name="uq_invoices_lab_order_id"),
        Index("ix_invoices_created_at", "created_at"),
        Index("ix_invoices_status", "status"),
        Index("uq_invoices_open_lab_bill", "visit_id", unique=True,
              postgresql_where=text("source = 'visit_lab' AND status NOT IN ('cancelled', 'refunded')"),
              sqlite_where=text("source = 'visit_lab' AND status NOT IN ('cancelled', 'refunded')")),
        Index("uq_invoices_open_visit_bill", "visit_id", unique=True,
              postgresql_where=text("source = 'visit' AND status NOT IN ('cancelled', 'refunded')"),
              sqlite_where=text("source = 'visit' AND status NOT IN ('cancelled', 'refunded')")),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    visit_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("visits.id"), nullable=False, index=True)
    uhid: Mapped[str] = mapped_column(String(20), nullable=False, index=True)
    # A-14: read-only mirror of ``invoice_lines`` for older clients, e.g.
    # [{"description": "Consultation", "amount": 500.00, "cgst": 0.0, ...}]. ``invoice_lines`` is authoritative.
    line_items: Mapped[Optional[list]] = mapped_column(JSONB)
    subtotal: Mapped[float] = mapped_column(Numeric(10, 2), nullable=False, default=0.0)
    discount: Mapped[float] = mapped_column(Numeric(10, 2), nullable=False, default=0.0)
    tax: Mapped[float] = mapped_column(Numeric(10, 2), nullable=False, default=0.0)
    total: Mapped[float] = mapped_column(Numeric(10, 2), nullable=False, default=0.0)
    payment_method: Mapped[Optional[str]] = mapped_column(String(20))
    # payment_method: cash | upi | card | insurance
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="draft")
    # status: draft | pending | partially_paid | paid | cancelled | refunded
    paid_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    paid_amount: Mapped[float] = mapped_column(Numeric(10, 2), nullable=False, default=0.0)
    receipt_number: Mapped[Optional[str]] = mapped_column(String(40), nullable=True, unique=True)
    razorpay_order_id: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
    razorpay_payment_id: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
    # HMS-R044: the account the online order was made with: hospital (also NULL) | pharmacy | lab
    payment_account: Mapped[Optional[str]] = mapped_column(String(20), nullable=True)
    # pharmacy billing fields
    source: Mapped[Optional[str]] = mapped_column(String(20), nullable=True, default="consultation")
    pharmacy_queue_id: Mapped[Optional[uuid.UUID]] = mapped_column(nullable=True)
    pharmacy_dispense_id: Mapped[Optional[uuid.UUID]] = mapped_column(ForeignKey("pharmacy_dispenses.id"), nullable=True, index=True)
    lab_order_id: Mapped[Optional[uuid.UUID]] = mapped_column(ForeignKey("lab_orders.id"), nullable=True, index=True)
    # A-15: cancellation (with reason and approver) and refunds through credit notes
    cancelled_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    cancelled_by: Mapped[Optional[uuid.UUID]] = mapped_column(nullable=True)
    cancel_reason: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    cancel_approved_by: Mapped[Optional[uuid.UUID]] = mapped_column(nullable=True)
    refunded_amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False, default=Decimal("0"),
                                                     server_default=text("0"))
    # HMS-R042: paid too much after a move to a cheaper doctor; a credit note brings it down
    refund_due: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False, default=Decimal("0"),
                                                server_default=text("0"))

    @property
    def balance(self) -> Decimal:
        balance = Decimal(str(self.total or 0)) - Decimal(str(self.paid_amount or 0))
        return balance if balance > 0 else Decimal("0.00")


INVOICE_LINE_SOURCES = ("consultation", "lab", "procedure", "package", "card", "pharmacy", "other")


class InvoiceLine(Base):
    """A-14: one charge on an invoice, with its GST breakup. All money is Numeric(12, 2).

    ``total = taxable_value + cgst + sgst + igst``. For a tax-exclusive line (tariff services)
    ``taxable_value = qty × rate − discount``; for a tax-inclusive line (pharmacy MRP)
    ``total = qty × rate − discount`` and the tax is carved out of it (see ``app.services.invoice_lines``).
    """

    __tablename__ = "invoice_lines"
    __table_args__ = (
        UniqueConstraint("invoice_id", "line_no", name="uq_invoice_lines_invoice_line_no"),
        UniqueConstraint("invoice_id", "source", "source_ref", name="uq_invoice_lines_source_ref"),
        CheckConstraint("qty > 0", name="ck_invoice_lines_qty"),
        CheckConstraint("rate >= 0 AND discount >= 0", name="ck_invoice_lines_amounts"),
        CheckConstraint("gst_rate >= 0 AND gst_rate <= 100", name="ck_invoice_lines_gst_rate"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    invoice_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("invoices.id", ondelete="CASCADE"), nullable=False, index=True)
    line_no: Mapped[int] = mapped_column(Integer, nullable=False)
    source: Mapped[str] = mapped_column(String(20), nullable=False)
    # what the charge came from: "<lab_order_id>:<test>", a dispense item id, ...; unique per invoice and source
    source_ref: Mapped[Optional[str]] = mapped_column(String(120), nullable=True, index=True)
    service_id: Mapped[Optional[uuid.UUID]] = mapped_column(ForeignKey("services.id"), nullable=True, index=True)
    description: Mapped[str] = mapped_column(String(300), nullable=False)
    hsn_sac: Mapped[Optional[str]] = mapped_column(String(20), nullable=True)
    qty: Mapped[Decimal] = mapped_column(Numeric(12, 3), nullable=False)
    rate: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    discount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False, default=Decimal("0"))
    taxable_value: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    gst_rate: Mapped[Decimal] = mapped_column(Numeric(5, 2), nullable=False, default=Decimal("0"))
    cgst: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False, default=Decimal("0"))
    sgst: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False, default=Decimal("0"))
    igst: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False, default=Decimal("0"))
    total: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    tax_inclusive: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    details: Mapped[Optional[dict]] = mapped_column(JSONB, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class Payment(Base):
    __tablename__ = "payments"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    invoice_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("invoices.id"), nullable=False, index=True)
    amount: Mapped[float] = mapped_column(Numeric(10, 2), nullable=False)
    payment_method: Mapped[str] = mapped_column(String(20), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="captured")
    transaction_reference: Mapped[Optional[str]] = mapped_column(String(120), nullable=True, unique=True)
    gateway: Mapped[Optional[str]] = mapped_column(String(30), nullable=True)
    notes: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    paid_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    # A-16: money taken at a counter belongs to the collector's open cash shift; gateway payments have neither
    shift_id: Mapped[Optional[uuid.UUID]] = mapped_column(ForeignKey("cashier_shifts.id"), nullable=True, index=True)
    collected_by: Mapped[Optional[uuid.UUID]] = mapped_column(nullable=True, index=True)
    account: Mapped[Optional[str]] = mapped_column(String(20), nullable=True)      # HMS-R044: NULL = hospital


class Refund(Base):
    __tablename__ = "refunds"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    invoice_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("invoices.id"), nullable=False, index=True)
    amount: Mapped[float] = mapped_column(Numeric(10, 2), nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="completed")
    credit_note_id: Mapped[Optional[uuid.UUID]] = mapped_column(ForeignKey("credit_notes.id"), nullable=True)
    refunded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    # A-50: how the money went back; money handed back at a counter belongs to the refunder's open cash shift
    payment_method: Mapped[Optional[str]] = mapped_column(String(20), nullable=True)
    shift_id: Mapped[Optional[uuid.UUID]] = mapped_column(ForeignKey("cashier_shifts.id"), nullable=True, index=True)
    refunded_by: Mapped[Optional[uuid.UUID]] = mapped_column(nullable=True)
    # HMS-R044: ``status`` is completed, or for money HMS returns online itself: pending, then completed or failed
    account: Mapped[Optional[str]] = mapped_column(String(20), nullable=True)
    payment_id: Mapped[Optional[uuid.UUID]] = mapped_column(ForeignKey("payments.id"), nullable=True)
    gateway_refund_id: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
    failure: Mapped[Optional[str]] = mapped_column(String(300), nullable=True)


class DiscountLimit(Base, TimestampMixin):
    """A-15: the largest discount a role may give without approval (no row = 0; hospital_admin unlimited)."""

    __tablename__ = "billing_discount_limits"
    __table_args__ = (
        CheckConstraint("max_percent >= 0 AND max_percent <= 100", name="ck_discount_limits_percent"),
        CheckConstraint("max_amount >= 0", name="ck_discount_limits_amount"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    role: Mapped[str] = mapped_column(String(40), nullable=False, unique=True)
    max_percent: Mapped[Decimal] = mapped_column(Numeric(5, 2), nullable=False, default=Decimal("0"))
    max_amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False, default=Decimal("0"))
    updated_by: Mapped[Optional[uuid.UUID]] = mapped_column(nullable=True)


APPROVAL_KINDS = ("DISCOUNT", "CANCELLATION")
APPROVAL_STATUSES = ("PENDING", "APPROVED", "REJECTED")


class BillingApprovalRequest(Base):
    """A-15: a discount above the requester's limit, or a bill cancellation, waiting for an approver."""

    __tablename__ = "billing_approval_requests"
    __table_args__ = (
        CheckConstraint("kind IN ('DISCOUNT', 'CANCELLATION')", name="ck_billing_approval_kind"),
        CheckConstraint("status IN ('PENDING', 'APPROVED', 'REJECTED')", name="ck_billing_approval_status"),
        Index("uq_billing_approval_pending", "invoice_id", "kind", unique=True,
              postgresql_where=text("status = 'PENDING'"), sqlite_where=text("status = 'PENDING'")),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    invoice_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("invoices.id"), nullable=False, index=True)
    kind: Mapped[str] = mapped_column(String(20), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, index=True)
    amount: Mapped[Optional[Decimal]] = mapped_column(Numeric(12, 2), nullable=True)
    percent: Mapped[Optional[Decimal]] = mapped_column(Numeric(5, 2), nullable=True)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    requested_by: Mapped[uuid.UUID] = mapped_column(nullable=False)
    requested_role: Mapped[str] = mapped_column(String(40), nullable=False)
    requested_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    decided_by: Mapped[Optional[uuid.UUID]] = mapped_column(nullable=True)
    decided_role: Mapped[Optional[str]] = mapped_column(String(40), nullable=True)
    decided_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    decision_note: Mapped[Optional[str]] = mapped_column(Text, nullable=True)


class CreditNote(Base):
    """A-15: a GST credit note against a paid bill; each one is paired with the refund it documents."""

    __tablename__ = "credit_notes"
    __table_args__ = (CheckConstraint("total > 0", name="ck_credit_notes_total"),)

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    credit_note_number: Mapped[str] = mapped_column(String(30), nullable=False, unique=True)
    invoice_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("invoices.id"), nullable=False, index=True)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    taxable_value: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False, default=Decimal("0"))
    cgst: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False, default=Decimal("0"))
    sgst: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False, default=Decimal("0"))
    igst: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False, default=Decimal("0"))
    total: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    created_by: Mapped[Optional[uuid.UUID]] = mapped_column(nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class CreditNoteLine(Base):
    __tablename__ = "credit_note_lines"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    credit_note_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("credit_notes.id", ondelete="CASCADE"), nullable=False, index=True)
    invoice_line_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("invoice_lines.id"), nullable=False, index=True)
    description: Mapped[str] = mapped_column(String(300), nullable=False)
    taxable_value: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False, default=Decimal("0"))
    cgst: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False, default=Decimal("0"))
    sgst: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False, default=Decimal("0"))
    igst: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False, default=Decimal("0"))
    total: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)


def invoice_status_for_payment(total: float, paid_amount: float) -> str:
    if paid_amount <= 0:
        return "pending"
    if paid_amount < total:
        return "partially_paid"
    return "paid"
