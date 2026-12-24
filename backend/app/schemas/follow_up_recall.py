"""A-53: follow-up recall list."""
import uuid
from datetime import date, datetime
from typing import Literal, Optional

from pydantic import BaseModel, Field


class RecallItem(BaseModel):
    consultation_id: uuid.UUID
    visit_id: uuid.UUID
    patient_id: uuid.UUID
    uhid: str
    patient_name: str
    phone: Optional[str] = None
    doctor_id: Optional[uuid.UUID] = None
    doctor_name: Optional[str] = None
    department_id: Optional[uuid.UUID] = None
    department_name: Optional[str] = None
    follow_up_date: date
    days_overdue: int
    recall_status: Optional[str] = None
    recall_note: Optional[str] = None
    attempts: int = 0
    last_contacted_at: Optional[datetime] = None


class RecallUpdate(BaseModel):
    status: Literal["NO_ANSWER", "CALLED", "BOOKED", "DECLINED"]
    note: Optional[str] = Field(default=None, max_length=1000)
    appointment_id: Optional[uuid.UUID] = None


class RecallRead(BaseModel):
    id: uuid.UUID
    consultation_id: uuid.UUID
    patient_id: uuid.UUID
    status: str
    note: Optional[str] = None
    attempts: int
    appointment_id: Optional[uuid.UUID] = None
    last_contacted_at: datetime

    model_config = {"from_attributes": True}
