import uuid
from datetime import datetime
from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, Field


class QueueTokenCreate(BaseModel):
    patient_id: uuid.UUID
    appointment_id: Optional[uuid.UUID] = None
    department_id: Optional[uuid.UUID] = None
    doctor_id: Optional[uuid.UUID] = None
    queue_type: str = "registration"   # registration | vitals | consultation | pharmacy | billing
    priority: Literal["normal", "senior_citizen", "pregnant", "disabled", "urgent", "emergency"] = "normal"
    priority_reason: Optional[str] = None
    waive_fee: bool = False            # A-17: optional; the doctor's free follow-up rule decides (422 if not eligible)
    # A-09: a walk-in (doctor, no appointment) for a session whose slots and overflow are full is
    # refused (409 walkin_session_full) unless the receptionist gives a reason; the override is audited.
    walkin_override_reason: Optional[str] = Field(None, max_length=500)


class QueueTokenRead(BaseModel):
    id: uuid.UUID
    patient_id: uuid.UUID
    appointment_id: Optional[uuid.UUID] = None
    department_id: Optional[uuid.UUID] = None
    doctor_id: Optional[uuid.UUID] = None
    token_no: int
    queue_type: str
    priority: str
    priority_reason: Optional[str] = None
    priority_assigned_by: Optional[uuid.UUID] = None
    priority_assigned_at: Optional[datetime] = None
    status: str
    notes: Optional[str] = None
    issued_at: datetime
    called_at: Optional[datetime] = None
    completed_at: Optional[datetime] = None
    cancelled_at: Optional[datetime] = None
    # Joined fields (populated in query)
    patient_name: Optional[str] = None
    patient_phone: Optional[str] = None
    department_name: Optional[str] = None
    doctor_name: Optional[str] = None
    visit_id: Optional[uuid.UUID] = None  # Set on issuance; used for upfront billing redirect
    vital_flags: List[Dict[str, Any]] = []  # A-49: abnormal-vitals flags for the token's visit

    model_config = {"from_attributes": True}


class QueueTokenStatusUpdate(BaseModel):
    status: str  # checked_in | completed | cancelled
    notes: Optional[str] = None  # required when status == cancelled


class CancelTokenRequest(BaseModel):
    notes: str  # mandatory cancellation reason


class QueueTokenUpdate(BaseModel):
    department_id: Optional[uuid.UUID] = None
    doctor_id: Optional[uuid.UUID] = None
    priority: Optional[Literal["normal", "senior_citizen", "pregnant", "disabled", "urgent", "emergency"]] = None
    priority_reason: Optional[str] = None
