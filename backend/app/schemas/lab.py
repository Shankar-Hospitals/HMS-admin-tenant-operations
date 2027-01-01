import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field, StringConstraints, model_validator
from typing_extensions import Annotated

from app.schemas.lab_critical import CriticalAlertSummary
from app.schemas.patient_identity import PatientIdentity


class LabTestItem(BaseModel):
    """Controlled Lab Test Master reference. Free-text ordering is not
    accepted for new orders; legacy free-text rows (test_id absent) remain
    readable via LabOrderRead only."""
    test_id: uuid.UUID
    notes: Optional[str] = None


class LabOrderCreate(BaseModel):
    visit_id: uuid.UUID
    tests: List[LabTestItem]


class LabOrderRead(PatientIdentity):
    id: uuid.UUID
    visit_id: uuid.UUID
    facility_id: Optional[uuid.UUID] = None
    tests: Optional[list] = None
    status: str
    ordered_at: datetime
    # Joined
    patient_name: Optional[str] = None
    doctor_name: Optional[str] = None
    result: Optional["LabResultRead"] = None
    critical_alert: Optional[CriticalAlertSummary] = None   # HMS-R017
    samples: List["LabSampleRead"] = []                      # HMS-R018: first to last
    # HMS-R018: null while the patient has not been sent to the lab yet
    patient_arrival: Optional["LabPatientArrival"] = None
    # HMS-R070: waiting (the lab may not start), billed, paid, or null, not billed
    payment: Optional[str] = None
    corrections: List["LabCorrectionRead"] = []     # HMS-R050: verified ones and the waiting one, first to last

    model_config = {"from_attributes": True}


class LabSampleRead(BaseModel):
    id: uuid.UUID
    label: str
    attempt: int
    replaces_sample_id: Optional[uuid.UUID] = None
    collected_at: Optional[datetime] = None
    collected_by_user_id: Optional[uuid.UUID] = None
    rejected_at: Optional[datetime] = None
    rejection_reason: Optional[str] = None

    model_config = {"from_attributes": True}


class LabPatientArrival(BaseModel):
    status: str
    presented_at: Optional[datetime] = None

    model_config = {"from_attributes": True}


class LabCorrectionCreate(BaseModel):
    """HMS-R050: all values of the order as they should be, not only the changed ones."""
    results: Dict[str, Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]] = Field(min_length=1)
    notes: Optional[Annotated[str, StringConstraints(strip_whitespace=True, max_length=4000)]] = None
    critical_flags: Optional[Dict[str, bool]] = None
    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=500)]

    model_config = {"extra": "forbid"}


class LabCorrectionRead(BaseModel):
    id: uuid.UUID
    results: Dict[str, Any]
    notes: Optional[str] = None
    reason: str
    entered_by_user_id: uuid.UUID
    entered_at: datetime
    verified_at: Optional[datetime] = None      # null while it waits

    model_config = {"from_attributes": True}


class LabReportVersion(BaseModel):
    version: int
    created_at: datetime
    is_current: bool

    model_config = {"from_attributes": True}


class LabReject(BaseModel):
    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=500)]


class LabDecline(BaseModel):
    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=500)]


class LabOrderToBill(BaseModel):
    """HMS-R070: a lab order at the billing desk. Names of the tests only, never results."""
    id: uuid.UUID
    visit_id: uuid.UUID
    patient_name: str
    uhid: Optional[str] = None
    doctor_name: Optional[str] = None
    tests: List[str]
    amount: Optional[Decimal] = None        # before GST; null when a test has no price
    ordered_at: datetime
    holds_lab: bool                         # the lab waits for the payment
    declined: bool = False
    decline_reason: Optional[str] = None


class LabOrderBilled(BaseModel):
    id: uuid.UUID
    visit_id: uuid.UUID
    invoice_id: uuid.UUID


class LabVerificationSettings(BaseModel):
    """``second_person``: whoever typed the results cannot verify them, except from ``alone_from`` to ``alone_to``
    (HH:MM, hospital time), for a lab with one person on night duty."""
    second_person: bool
    alone_from: Optional[Annotated[str, StringConstraints(pattern=r"^([01]\d|2[0-3]):[0-5]\d$")]] = None
    alone_to: Optional[Annotated[str, StringConstraints(pattern=r"^([01]\d|2[0-3]):[0-5]\d$")]] = None

    model_config = {"extra": "forbid"}

    @model_validator(mode="after")
    def _both(self):
        if (self.alone_from is None) != (self.alone_to is None) or (self.alone_from and self.alone_from == self.alone_to):
            raise ValueError("Give two different times, or neither")
        return self


class NurseLabOrderRead(BaseModel):
    id: uuid.UUID
    patient_id: uuid.UUID
    patient_name: str
    uhid: Optional[str] = None  # no age or sex: decision CD-RA-03
    visit_id: uuid.UUID
    appointment_id: Optional[uuid.UUID] = None
    doctor_name: Optional[str] = None
    tests: list[dict[str, Any]]
    ordered_at: datetime
    collection_status: str
    sample_collected_at: Optional[datetime] = None
    status: str
    critical_result: bool


class ReceptionLabOrderRead(BaseModel):
    id: uuid.UUID
    patient_id: uuid.UUID
    patient_name: str
    uhid: Optional[str] = None  # no age or sex: decision CD-RA-03
    visit_id: uuid.UUID
    appointment_id: Optional[uuid.UUID] = None
    test_names: list[str]
    collection_completed: bool
    status: str


class LabResultCreate(BaseModel):
    results: Optional[Dict[str, Any]] = None
    notes: Optional[str] = None
    critical_flags: Optional[Dict[str, bool]] = None  # {test_code: is_critical}


class LabResultRead(BaseModel):
    id: uuid.UUID
    lab_order_id: uuid.UUID
    results: Optional[Dict[str, Any]] = None
    notes: Optional[str] = None
    critical_flags: Optional[Dict[str, bool]] = None
    flags: Optional[Dict[str, Dict[str, Any]]] = None   # HMS-R017: level, direction, limit, source
    report_url: Optional[str] = None
    reported_by_user_id: Optional[uuid.UUID] = None
    reported_at: datetime
    verified_by_user_id: Optional[uuid.UUID] = None
    verified_at: Optional[datetime] = None
    revision: int = 1                                    # HMS-R050: one more for every correction
    corrected_at: Optional[datetime] = None

    model_config = {"from_attributes": True}
