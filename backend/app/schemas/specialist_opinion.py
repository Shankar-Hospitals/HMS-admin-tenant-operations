"""A-64: specialist opinions."""
import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any, List, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator
from typing_extensions import Annotated

Text4k = Annotated[str, StringConstraints(strip_whitespace=True, max_length=4000)]
Reason = Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=500)]


class OpinionCreate(BaseModel):
    visit_id: uuid.UUID
    to_doctor_id: Optional[uuid.UUID] = None
    to_department_id: Optional[uuid.UUID] = None
    question: Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=2000)]
    urgency: Literal["routine", "urgent"] = "routine"

    @model_validator(mode="after")
    def _one_target(self):
        if (self.to_doctor_id is None) == (self.to_department_id is None):
            raise ValueError("Choose a doctor or a department")
        return self


class OpinionReason(BaseModel):
    reason: Reason


class OpinionDraft(BaseModel):
    findings: Optional[Text4k] = None
    advice: Optional[Text4k] = None
    suggested_medicines: Optional[Text4k] = None
    # the specialist wants to see the patient, on a new visit
    visit_needed: Optional[Literal["routine", "urgent"]] = None


class OpinionSign(OpinionDraft):
    @model_validator(mode="after")
    def _answers(self):
        if self.visit_needed is None and len(self.findings or "") < 3:
            raise ValueError("Write your findings, or say that you need to see the patient")
        return self


class OpinionFileRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    label: str
    content_type: str
    size_bytes: int
    created_at: datetime


class OpinionListItem(BaseModel):
    """What lists show. The opinion's text is only in OpinionRead."""
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    visit_id: uuid.UUID
    patient_id: uuid.UUID
    status: str
    urgency: str
    question: str
    to_doctor_id: Optional[uuid.UUID] = None
    to_department_id: Optional[uuid.UUID] = None
    created_at: datetime
    visit_needed: Optional[str] = None
    visit_declined_reason: Optional[str] = None
    signed_at: Optional[datetime] = None
    read_at: Optional[datetime] = None
    close_reason: Optional[str] = None
    fee: Decimal
    billing_status: str
    # joined
    patient_name: Optional[str] = None
    uhid: Optional[str] = None
    from_doctor_name: Optional[str] = None
    to_doctor_name: Optional[str] = None
    to_department_name: Optional[str] = None


class OpinionRead(OpinionListItem):
    findings: Optional[str] = None
    advice: Optional[str] = None
    suggested_medicines: Optional[str] = None
    signed_name: Optional[str] = None
    signed_registration: Optional[str] = None
    files: List[OpinionFileRead] = []


class OpinionCase(BaseModel):
    """The visit as the specialist reads it. Read-only: nothing here can be written through this API."""
    opinion: OpinionRead
    patient: dict[str, Any]
    clinical: dict[str, Any]
    notes: Optional[str] = None
    medicines: List[dict[str, Any]] = []
    prescription_instructions: Optional[str] = None
    lab_orders: List[dict[str, Any]] = []


class OpinionReceptionItem(BaseModel):
    """For the front desk: who goes where and what to charge. No clinical text."""
    id: uuid.UUID
    visit_id: uuid.UUID
    kind: Literal["to_bill", "see_specialist"]
    patient_id: uuid.UUID
    doctor_id: Optional[uuid.UUID] = None
    department_id: Optional[uuid.UUID] = None
    main_doctor_name: Optional[str] = None
    patient_name: Optional[str] = None
    uhid: Optional[str] = None
    doctor_name: Optional[str] = None
    department_name: Optional[str] = None
    visit_needed: Optional[str] = None
    ready: bool   # False: the visit's doctor has not closed the case yet
    fee: Decimal


class OpinionFees(BaseModel):
    review_fee: Decimal = Field(Decimal("0"), ge=0, le=100000, decimal_places=2)
