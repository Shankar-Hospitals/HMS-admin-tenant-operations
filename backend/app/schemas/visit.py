import uuid
from datetime import datetime
from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, Field, field_validator

from app.models.tenant.visit import VisitStatus
from app.schemas.patient_allergy import AllergyRead
from app.schemas.patient_identity import PatientIdentity


class VisitCreate(BaseModel):
    patient_id: uuid.UUID
    doctor_id: Optional[uuid.UUID] = None
    appointment_id: Optional[uuid.UUID] = None
    department_id: Optional[uuid.UUID] = None


class SendForTest(BaseModel):
    """A-61: ``note`` names a test that is not ordered in HMS, or adds a remark."""
    note: Optional[str] = Field(None, max_length=200)


class WaitingTest(BaseModel):
    name: str
    done: bool


class VisitTestWaitRead(BaseModel):
    """A-61: the patient is away for a test. ``back`` once every test ordered in HMS is finished."""
    sent_at: datetime
    note: Optional[str] = None
    tests: List[WaitingTest] = []
    back: bool = False
    back_at: Optional[datetime] = None


class VitalsSkipRead(BaseModel):
    """HMS-R045: the patient went to the doctor without pre-vitals."""
    at: datetime
    by_name: Optional[str] = None
    reason: str
    note: Optional[str] = None
    taken_later: bool = False


class VisitRead(PatientIdentity):
    id: uuid.UUID
    facility_id: Optional[uuid.UUID] = None
    patient_id: uuid.UUID
    doctor_id: Optional[uuid.UUID] = None
    appointment_id: Optional[uuid.UUID] = None
    department_id: Optional[uuid.UUID] = None
    status: VisitStatus
    created_at: datetime
    closed_at: Optional[datetime] = None
    consultation_started_at: Optional[datetime] = None   # when the doctor called the patient in
    # Joined display fields
    patient_name: Optional[str] = None
    doctor_name: Optional[str] = None
    department_name: Optional[str] = None
    rate_plan_id: Optional[uuid.UUID] = None  # A-13: plan this visit is priced under
    doctor_consultation_fee: Optional[float] = None  # pre-filled on billing page (tariff price, A-13)
    # HMS-R043: the bill is not paid and the doctor has not called the patient yet: ``warn`` or ``block`` (GET /visits)
    payment_notice: Optional[str] = None
    # Queue token fields (today's token, if any)
    priority: Optional[str] = None      # a key of queue_sla.PRIORITY_ORDER
    token_no: Optional[int] = None      # today's queue token number
    has_lab_order: Optional[bool] = None  # True if a LabOrder exists for this visit
    # A-49: advisory abnormal-vitals flags from this visit's recorded vitals (empty when none)
    vital_flags: List[Dict[str, Any]] = []
    test_wait: Optional[VisitTestWaitRead] = None   # A-61: set while the patient is away for a test (GET /visits)
    vitals_skip: Optional[VitalsSkipRead] = None   # HMS-R045
    # A-17: banner data (GET /visits/{id}); a free follow-up names the paid visit it followed
    follow_up_of_visit_id: Optional[uuid.UUID] = None
    allergies: Optional[List[AllergyRead]] = None
    known_no_allergies: Optional[bool] = None

    model_config = {"from_attributes": True}

    @field_validator("status", mode="before")
    @classmethod
    def _current_name(cls, value):
        """HMS-R031: a visit saved under a retired name (closed, dispatched_lab) must not break the whole list."""
        return VisitStatus.normalize(value)


class VisitStatusUpdate(BaseModel):
    status: VisitStatus


class VisitHandOver(BaseModel):
    """HMS-R003: why the assigned doctor cannot see the patient. A hospital admin also names the doctor who takes
    the visit; a doctor always takes it over personally. Asking a colleague for a review is not a hand-over."""
    reason: Literal["ON_LEAVE", "UNAVAILABLE"]
    note: Optional[str] = Field(None, max_length=500)
    doctor_id: Optional[uuid.UUID] = None


class VisitCoverRead(BaseModel):
    id: uuid.UUID
    status: VisitStatus
    patient_name: str
    uhid: Optional[str] = None
    doctor_name: Optional[str] = None
    token_no: Optional[int] = None


class VisitDispatch(BaseModel):
    """Nurse dispatch action after prescription_done."""
    action: Literal["close", "billing", "pharmacy", "lab"]
    # close    = hand prescription to patient, close visit (no extra billing)
    # billing  = send to billing for additional charges → billing_pending
    # pharmacy = send to hospital pharmacy → creates PharmacyQueue → dispatched_pharmacy
    # lab      = send to lab → activates LabOrder → dispatched_lab
    # pharmacy and lab are independent — both can be dispatched for the same visit

