import uuid
from datetime import datetime
from typing import Any, Dict, List, Literal, Optional

from decimal import Decimal

from pydantic import BaseModel, Field, field_validator, model_validator

from app.schemas.patient_identity import PatientIdentity


class LineItem(BaseModel):
    """A charge for ``POST /billing``: a tariff ``service_id`` or a free-text description with an amount."""
    description: Optional[str] = None
    amount: Decimal = Decimal("0")          # legacy: the unit rate when ``rate`` is not given
    service_id: Optional[uuid.UUID] = None
    qty: Decimal = Field(default=Decimal("1"), gt=0)
    rate: Optional[Decimal] = Field(default=None, ge=0)
    gst_rate: Optional[Decimal] = Field(default=None, ge=0, le=100)  # ignored when service_id is given
    hsn_sac: Optional[str] = Field(default=None, max_length=20)

    @model_validator(mode="after")
    def _described(self):
        if self.service_id is None and not (self.description or "").strip():
            raise ValueError("A line needs a service_id or a description")
        if self.amount < 0:
            raise ValueError("amount cannot be negative")
        return self


class PharmacyLineItem(BaseModel):
    dispense_item_id: Optional[uuid.UUID] = None
    name: str
    mfr: str = ""
    batch: str = ""
    expiry: str = ""        # "MM/YYYY" free-text
    qty: float = 1
    mrp: float = 0.0
    gst_pct: float = 0.0   # percentage e.g. 5 or 12
    dis_pct: float = 0.0   # discount percentage
    total: float = 0.0     # computed on frontend, stored as-is


class PharmacyBillCreate(BaseModel):
    line_items: List[PharmacyLineItem] = []   # ignored: the bill is made from the stock allocated on the server (HMS-R014)
    discount: float = 0.0
    payment_method: str = "cash"   # cash | online

    @field_validator("payment_method")
    @classmethod
    def validate_payment_method(cls, v: str) -> str:
        if v not in ("cash", "online"):
            raise ValueError("payment_method must be 'cash' or 'online'")
        return v


class InvoiceCreate(BaseModel):
    visit_id: uuid.UUID
    line_items: Optional[List[LineItem]] = None
    discount: float = 0.0
    tax: float = 0.0


class InvoicePayment(BaseModel):
    payment_method: str  # cash | upi | card | insurance | razorpay
    amount: Optional[float] = None
    transaction_reference: Optional[str] = None
    # HMS-R042: ``paid_amount`` as the cashier saw it. A different one now means this payment was already taken: 409.
    expected_paid: Optional[Decimal] = None


class PaymentRead(BaseModel):
    id: uuid.UUID
    invoice_id: uuid.UUID
    amount: float
    payment_method: str
    status: str
    transaction_reference: Optional[str] = None
    gateway: Optional[str] = None
    account: Optional[str] = None       # HMS-R044: hospital (also null) | pharmacy | lab
    paid_at: datetime

    model_config = {"from_attributes": True}


# A-50: how the money goes back. Omitted = the way the bill's latest payment came in.
RefundMethod = Literal["cash", "upi", "card", "razorpay"]


class RefundCreate(BaseModel):
    amount: Optional[float] = None
    reason: str
    refund_method: Optional[RefundMethod] = None
    expected_refunded: Optional[Decimal] = None     # HMS-R042: ``refunded_amount`` as seen on the screen


class QueueBillRead(BaseModel):
    """The bill of a visit in today's queue: only what the queue page shows (HMS-R005)."""
    visit_id: uuid.UUID
    id: uuid.UUID
    status: str
    total: Decimal
    razorpay_order_id: Optional[str] = None

    model_config = {"from_attributes": True}


class BillingWorkItem(PatientIdentity):
    """A row of the billing home (HMS-R009). ``status`` is ``no_bill`` for a visit of today without a bill; ``id`` is
    then the visit's."""
    id: uuid.UUID
    visit_id: uuid.UUID
    patient_name: str
    token_no: Optional[int] = None
    doctor_name: Optional[str] = None
    status: str
    source: Optional[str] = None
    total: Decimal = Decimal("0")
    paid_amount: Decimal = Decimal("0")
    balance: Decimal = Decimal("0")
    # HMS-R011: collected for a visit cancelled at the desk; HMS-R042: or overpaid after a move to a cheaper doctor
    refund_due: Decimal = Decimal("0")
    visit_cancelled: bool = False
    refund_failed: bool = False     # HMS-R044: Razorpay refused to return money of this bill
    receipt_number: Optional[str] = None
    created_at: datetime


class BillingDues(BaseModel):
    """Money still to collect. ``today`` is the day-end report's ``dues_total``."""
    today_total: Decimal
    today_count: int
    older_total: Decimal
    older_count: int


class InvoiceRead(BaseModel):
    id: uuid.UUID
    visit_id: uuid.UUID
    line_items: Optional[List[Dict[str, Any]]] = None
    subtotal: float
    discount: float
    tax: float
    total: float
    paid_amount: float = 0.0
    balance: float = 0.0
    payment_method: Optional[str] = None
    status: str
    source: Optional[str] = None
    pharmacy_queue_id: Optional[uuid.UUID] = None
    pharmacy_dispense_id: Optional[uuid.UUID] = None
    paid_at: Optional[datetime] = None
    razorpay_order_id: Optional[str] = None
    razorpay_payment_id: Optional[str] = None
    receipt_number: Optional[str] = None
    refunded_amount: Decimal = Decimal("0")
    refund_due: Decimal = Decimal("0")      # HMS-R042: overpaid after a move to a cheaper doctor
    cancelled_at: Optional[datetime] = None
    cancel_reason: Optional[str] = None
    cancelled_by: Optional[uuid.UUID] = None
    cancel_approved_by: Optional[uuid.UUID] = None
    # HMS-R044, ``POST /billing`` only: lab charges sent with others went to this bill, of the lab's own account
    lab_bill_id: Optional[uuid.UUID] = None
    created_at: datetime

    model_config = {"from_attributes": True}


class InvoiceLineRead(BaseModel):
    id: uuid.UUID
    invoice_id: uuid.UUID
    line_no: int
    source: str
    source_ref: Optional[str] = None
    service_id: Optional[uuid.UUID] = None
    description: str
    hsn_sac: Optional[str] = None
    qty: Decimal
    rate: Decimal
    discount: Decimal
    taxable_value: Decimal
    gst_rate: Decimal
    cgst: Decimal
    sgst: Decimal
    igst: Decimal
    total: Decimal
    tax_inclusive: bool
    details: Optional[Dict[str, Any]] = None

    model_config = {"from_attributes": True}


class GstSummaryRow(BaseModel):
    gst_rate: Decimal
    taxable_value: Decimal
    cgst: Decimal
    sgst: Decimal
    igst: Decimal


class StatementInvoice(BaseModel):
    id: uuid.UUID
    source: Optional[str] = None
    status: str
    receipt_number: Optional[str] = None
    total: Decimal
    paid_amount: Decimal
    refunded_amount: Decimal = Decimal("0")
    balance: Decimal
    lines: List[InvoiceLineRead]


class VisitStatement(BaseModel):
    """A-14: every live charge of a visit (consolidated bill + pharmacy invoices)."""
    visit_id: uuid.UUID
    invoices: List[StatementInvoice]
    subtotal: Decimal
    discount: Decimal
    tax: Decimal
    total: Decimal
    paid_amount: Decimal
    refunded_amount: Decimal = Decimal("0")
    balance: Decimal
    gst_summary: List[GstSummaryRow]


# ── A-15 ──────────────────────────────────────────────────────────────────────

class DiscountLimitWrite(BaseModel):
    max_percent: Decimal = Field(ge=0, le=100)
    max_amount: Decimal = Field(ge=0)


class DiscountLimitRead(DiscountLimitWrite):
    id: uuid.UUID
    role: str
    updated_by: Optional[uuid.UUID] = None

    model_config = {"from_attributes": True}


class DiscountRequestCreate(BaseModel):
    amount: Optional[Decimal] = Field(default=None, gt=0)
    percent: Optional[Decimal] = Field(default=None, gt=0, le=100)
    reason: str = Field(min_length=3, max_length=1000)

    @model_validator(mode="after")
    def _one_of(self):
        if (self.amount is None) == (self.percent is None):
            raise ValueError("Give either amount or percent")
        return self


class ApprovalDecision(BaseModel):
    note: Optional[str] = Field(default=None, max_length=1000)


class ApprovalRequestRead(BaseModel):
    id: uuid.UUID
    invoice_id: uuid.UUID
    kind: str
    status: str
    amount: Optional[Decimal] = None
    percent: Optional[Decimal] = None
    reason: str
    requested_by: uuid.UUID
    requested_role: str
    requested_at: datetime
    decided_by: Optional[uuid.UUID] = None
    decided_role: Optional[str] = None
    decided_at: Optional[datetime] = None
    decision_note: Optional[str] = None

    model_config = {"from_attributes": True}


class ApprovalRequestItem(ApprovalRequestRead, PatientIdentity):
    """A request in the list, with the bill it is about (HMS-R042)."""
    visit_id: Optional[uuid.UUID] = None
    patient_name: Optional[str] = None
    bill_total: Optional[Decimal] = None


class CreditNoteLineCreate(BaseModel):
    invoice_line_id: uuid.UUID
    amount: Decimal = Field(gt=0)


class CreditNoteCreate(BaseModel):
    reason: str = Field(min_length=3, max_length=1000)
    lines: Optional[List[CreditNoteLineCreate]] = None  # omitted = everything still refundable
    refund_method: Optional[RefundMethod] = None  # A-50
    expected_refunded: Optional[Decimal] = None     # HMS-R042: ``refunded_amount`` as seen on the screen


class CreditNoteLineRead(BaseModel):
    id: uuid.UUID
    invoice_line_id: uuid.UUID
    description: str
    taxable_value: Decimal
    cgst: Decimal
    sgst: Decimal
    igst: Decimal
    total: Decimal

    model_config = {"from_attributes": True}


class RefundPartRead(BaseModel):
    id: uuid.UUID
    amount: Decimal
    payment_method: Optional[str] = None
    account: Optional[str] = None
    status: str
    failure: Optional[str] = None

    model_config = {"from_attributes": True}


class RefundByHand(BaseModel):
    note: str = Field(min_length=3, max_length=500)


class CreditNoteRead(BaseModel):
    id: uuid.UUID
    credit_note_number: str
    invoice_id: uuid.UUID
    reason: str
    taxable_value: Decimal
    cgst: Decimal
    sgst: Decimal
    igst: Decimal
    total: Decimal
    created_by: Optional[uuid.UUID] = None
    created_at: Optional[datetime] = None
    refund_id: Optional[uuid.UUID] = None
    # HMS-R042: the money given back. Less than ``total`` when a part-paid bill was closed.
    refund_amount: Optional[Decimal] = None
    refund_method: Optional[str] = None
    refunds: List["RefundPartRead"] = []        # HMS-R044: more than one when several online payments are returned
    lines: List[CreditNoteLineRead] = []

    model_config = {"from_attributes": True}
