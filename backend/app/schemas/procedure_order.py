"""A-29: minor procedure orders."""
import uuid
from datetime import datetime
from decimal import Decimal
from typing import Optional

from pydantic import BaseModel, Field


class ProcedureOption(BaseModel):
    service_id: uuid.UUID
    code: str
    name: str
    price: Optional[Decimal] = None   # for this visit's rate plan; None = not priced (cannot be ordered)
    gst_rate: Decimal


class ProcedureOrderCreate(BaseModel):
    visit_id: uuid.UUID
    service_id: uuid.UUID
    qty: Decimal = Field(default=Decimal("1"), gt=0, le=100)
    notes: Optional[str] = Field(default=None, max_length=1000)


class ProcedureDone(BaseModel):
    notes: Optional[str] = Field(default=None, max_length=1000)
    urgent: bool = False   # do it before payment; reception bills it later
    urgent_reason: Optional[str] = Field(default=None, max_length=500)


class ProcedureCancel(BaseModel):
    reason: str = Field(min_length=3, max_length=1000)


class ProcedureDecline(BaseModel):
    reason: str = Field(min_length=3, max_length=1000)


class ProcedureOrderRead(BaseModel):
    id: uuid.UUID
    visit_id: uuid.UUID
    patient_id: uuid.UUID
    service_id: uuid.UUID
    service_name: str
    qty: Decimal
    unit_price: Decimal
    status: str
    notes: Optional[str] = None
    ordered_by: uuid.UUID
    ordered_at: datetime
    performed_by: Optional[uuid.UUID] = None
    performed_at: Optional[datetime] = None
    performed_notes: Optional[str] = None
    urgent: bool = False
    urgent_reason: Optional[str] = None
    paid: Optional[bool] = None   # set on list views: the bill carrying it is paid
    cancelled_at: Optional[datetime] = None
    cancel_reason: Optional[str] = None
    billing_status: str = "UNBILLED"
    billed_at: Optional[datetime] = None
    invoice_line_id: Optional[uuid.UUID] = None

    model_config = {"from_attributes": True}


class ProcedureQueueItem(ProcedureOrderRead):
    uhid: Optional[str] = None
    patient_name: Optional[str] = None
