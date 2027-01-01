import uuid
from decimal import Decimal
from datetime import datetime
from typing import Literal, Optional

from pydantic import BaseModel, Field, field_validator

from app.schemas.patient_identity import PatientIdentity


AppointmentStatusLiteral = Literal[
    "held", "scheduled", "confirmed", "checked_in", "completed", "cancelled", "no_show"
]
AppointmentTypeLiteral = Literal["walkin", "phone", "online"]   # legacy `type`
ChannelLiteral = Literal["desk", "phone", "web", "app", "home"]
ApptTypeLiteral = Literal["opd", "walkin", "home", "tele"]
SlotKindLiteral = Literal["slot", "overflow"]


class AppointmentCreate(BaseModel):
    """``channel``/``appt_type`` are the A-07 fields. Clients that send only the old ``type``
    keep working: when channel/appt_type are missing they are derived from ``type``.
    ``status``, ``slot_kind`` and the hold/cancel/disruption fields are server-owned."""
    patient_id: uuid.UUID
    doctor_id: uuid.UUID
    slot_time: datetime
    type: Optional[AppointmentTypeLiteral] = None
    channel: Optional[ChannelLiteral] = None
    appt_type: Optional[ApptTypeLiteral] = None
    notes: Optional[str] = Field(None, max_length=1000)

    def resolved_types(self) -> tuple[str, str, str]:
        """(legacy type, channel, appt_type) for the new row."""
        from app.models.tenant.appointment import LEGACY_TYPE_MAP, legacy_type_for

        legacy_channel, legacy_appt_type = LEGACY_TYPE_MAP[self.type or "phone"]
        channel = self.channel or legacy_channel
        appt_type = self.appt_type or legacy_appt_type
        return self.type or legacy_type_for(channel, appt_type), channel, appt_type


class AppointmentCancel(BaseModel):
    reason: Optional[str] = Field(None, max_length=500)


class AppointmentNoShow(BaseModel):
    reason: Optional[str] = Field(None, max_length=500)


class AppointmentNoShowRevert(BaseModel):
    """Undo a wrong no-show (hospital admin, A-10a). The reason is required."""
    reason: str = Field(..., max_length=500)

    @field_validator("reason")
    @classmethod
    def _reason_not_blank(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("A reason is required")
        return value


class AppointmentReschedule(BaseModel):
    slot_time: datetime
    notes: Optional[str] = Field(None, max_length=1000)


class AppointmentStatusUpdate(BaseModel):
    status: AppointmentStatusLiteral


class AppointmentRead(PatientIdentity):
    id: uuid.UUID
    patient_id: uuid.UUID
    doctor_id: uuid.UUID
    slot_time: datetime
    status: str
    type: str
    channel: str
    appt_type: str
    slot_kind: str = "slot"
    hold_expires_at: Optional[datetime] = None
    original_slot_time: Optional[datetime] = None
    expected_time: Optional[datetime] = None
    disruption_id: Optional[uuid.UUID] = None
    cancel_reason: Optional[str] = None
    cancelled_by: Optional[uuid.UUID] = None
    cancelled_at: Optional[datetime] = None
    notes: Optional[str] = None
    booked_by_user_id: Optional[uuid.UUID] = None
    facility_id: Optional[uuid.UUID] = None
    created_at: datetime
    # Enriched fields populated by the API layer
    patient_name: Optional[str] = None
    patient_uhid: Optional[str] = None
    doctor_name: Optional[str] = None
    paid_online: Optional[Decimal] = None      # HMS-R047: goes on the bill at check-in

    model_config = {"from_attributes": True}


class AppointmentStatusHistoryRead(BaseModel):
    id: uuid.UUID
    appointment_id: uuid.UUID
    from_status: Optional[str] = None
    to_status: str
    actor_user_id: Optional[uuid.UUID] = None
    reason: Optional[str] = None
    changed_at: datetime

    model_config = {"from_attributes": True}


class CheckInBody(BaseModel):
    waive_fee: bool = False


class CheckInResult(BaseModel):
    appointment_id: uuid.UUID
    visit_id: uuid.UUID
    token_id: uuid.UUID
    token_no: int
    queue_type: str
    needs_payment: bool = False
    invoice_id: Optional[uuid.UUID] = None


class SlotInfo(BaseModel):
    slot_time: datetime
    is_available: bool
    booked_count: int = 0
    remaining_capacity: int = 0
    capacity: int = 1
    room: Optional[str] = None
    appointment_type: Optional[str] = None
    blocked_reason: Optional[str] = None
    facility_id: Optional[uuid.UUID] = None
