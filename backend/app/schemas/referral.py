"""A-18: referrals."""
import uuid
from datetime import date, datetime
from typing import List, Literal, Optional

from pydantic import BaseModel, Field, model_validator


class ReferralCreate(BaseModel):
    visit_id: uuid.UUID
    kind: Literal["internal", "external"]
    reason: str = Field(min_length=3, max_length=2000)
    clinical_summary: Optional[str] = Field(None, max_length=4000)
    urgency: Literal["routine", "urgent"] = "routine"
    # internal: the doctor seen next; the appointment is booked at slot_time, else the first free slot on on_date
    to_doctor_id: Optional[uuid.UUID] = None
    slot_time: Optional[datetime] = None
    on_date: Optional[date] = None
    # external
    external_doctor_name: Optional[str] = Field(None, max_length=255)
    external_facility: Optional[str] = Field(None, max_length=255)
    external_specialty: Optional[str] = Field(None, max_length=255)

    @model_validator(mode="after")
    def _by_kind(self):
        if self.kind == "internal" and self.to_doctor_id is None:
            raise ValueError("to_doctor_id is required for an internal referral")
        if self.kind == "external" and not (self.external_doctor_name or self.external_facility
                                            or self.external_specialty):
            raise ValueError("name the doctor, facility or specialty for an external referral")
        return self


class ReferralCancel(BaseModel):
    reason: str = Field(min_length=3, max_length=500)


class ReferralRead(BaseModel):
    id: uuid.UUID
    referral_number: str
    visit_id: uuid.UUID
    patient_id: uuid.UUID
    from_doctor_id: Optional[uuid.UUID] = None
    kind: str
    to_doctor_id: Optional[uuid.UUID] = None
    to_department_id: Optional[uuid.UUID] = None
    external_doctor_name: Optional[str] = None
    external_facility: Optional[str] = None
    external_specialty: Optional[str] = None
    reason: str
    clinical_summary: Optional[str] = None
    urgency: str
    status: str
    appointment_id: Optional[uuid.UUID] = None
    created_at: datetime
    seen_at: Optional[datetime] = None
    cancelled_at: Optional[datetime] = None
    cancel_reason: Optional[str] = None
    # display
    patient_name: Optional[str] = None
    patient_uhid: Optional[str] = None
    from_doctor_name: Optional[str] = None
    to_doctor_name: Optional[str] = None
    slot_time: Optional[datetime] = None

    model_config = {"from_attributes": True}


class VisitReferrals(BaseModel):
    made: List[ReferralRead] = []
    received: Optional[ReferralRead] = None   # the referral that brought the patient to this visit
