import uuid
from typing import Literal, Optional

from pydantic import BaseModel, EmailStr, Field, field_validator
from app.schemas.doctor_schedule import DoctorScheduleCreate


def _clean_registration(v: object) -> object:
    """A-46: trim registration text; blank means "not recorded"."""
    if isinstance(v, str):
        v = v.strip()
        return v or None
    return v


class DoctorCreate(BaseModel):
    user_id: uuid.UUID
    full_name: str = Field(..., min_length=1, max_length=255)
    specialization: str = Field(..., min_length=1, max_length=255)
    department_id: Optional[uuid.UUID] = None
    consultation_fee: float = Field(default=0.0, ge=0)
    qualification: Optional[str] = Field(None, max_length=500)
    experience_years: Optional[int] = Field(None, ge=0, le=60)
    registration_number: Optional[str] = Field(None, max_length=50)    # A-46
    registration_council: Optional[str] = Field(None, max_length=100)

    @field_validator("registration_number", "registration_council", mode="before")
    @classmethod
    def _blank_registration_to_none(cls, v: object) -> object:
        return _clean_registration(v)


class DoctorUpdate(BaseModel):
    full_name: Optional[str] = Field(None, min_length=1, max_length=255)
    specialization: Optional[str] = Field(None, min_length=1, max_length=255)
    department_id: Optional[uuid.UUID] = None
    consultation_fee: Optional[float] = Field(None, ge=0)
    qualification: Optional[str] = Field(None, max_length=500)
    experience_years: Optional[int] = Field(None, ge=0, le=60)
    registration_number: Optional[str] = Field(None, max_length=50)    # A-46
    registration_council: Optional[str] = Field(None, max_length=100)

    @field_validator("registration_number", "registration_council", mode="before")
    @classmethod
    def _blank_registration_to_none(cls, v: object) -> object:
        return _clean_registration(v)
    is_active: Optional[bool] = None
    # A-17: free follow-up window (days; 0 = none) and free revisits per paid visit
    free_follow_up_days: Optional[int] = Field(None, ge=0, le=365)
    free_follow_up_visits: Optional[int] = Field(None, ge=0, le=20)


class ConsultationLayout(BaseModel):
    """HMS-R035: the consultation screen the signed-in doctor works with."""
    layout: Literal["classic", "notes_first"]


class DoctorRead(BaseModel):
    id: uuid.UUID
    user_id: uuid.UUID
    username: Optional[str] = None  # from linked user account
    phone: Optional[str] = None      # from linked user account
    full_name: str
    specialization: str
    department_id: Optional[uuid.UUID] = None
    department_name: Optional[str] = None  # populated by API layer
    consultation_fee: float
    qualification: Optional[str] = None
    experience_years: Optional[int] = None
    registration_number: Optional[str] = None   # A-46
    registration_council: Optional[str] = None
    is_active: bool
    free_follow_up_days: Optional[int] = 7
    free_follow_up_visits: Optional[int] = 1
    temp_password: Optional[str] = None  # only set immediately after creation
    delivery_status: Optional[str] = None  # HMS-R023: what happened to the sign-in message, set with temp_password

    model_config = {"from_attributes": True}


class DoctorOnboard(BaseModel):
    """Creates a new login account (role=doctor) + doctor profile in one step."""
    # Login account fields
    email: EmailStr
    phone: str = Field(
        ...,
        pattern=r"^\+?[1-9]\d{9,14}$",
        description="Required. E.164 format recommended, e.g. +919876543210",
    )
    password: Optional[str] = Field(
        None,
        min_length=8,
        description="Auto-generated if omitted. Will be sent via SMS.",
    )
    username: Optional[str] = Field(
        None,
        min_length=3,
        max_length=50,
        pattern=r"^[a-z0-9_]+$",
        description="Lowercase letters, digits, underscores only. Auto-generated if omitted.",
    )
    # Doctor profile fields (full_name used for both account and profile)
    full_name: str = Field(..., min_length=1, max_length=255)
    specialization: str = Field(..., min_length=1, max_length=255)
    department_id: Optional[uuid.UUID] = None
    consultation_fee: float = Field(default=0.0, ge=0)
    qualification: Optional[str] = Field(None, max_length=500)
    experience_years: Optional[int] = Field(None, ge=0, le=60)
    registration_number: Optional[str] = Field(None, max_length=50)    # A-46
    registration_council: Optional[str] = Field(None, max_length=100)

    @field_validator("registration_number", "registration_council", mode="before")
    @classmethod
    def _blank_registration_to_none(cls, v: object) -> object:
        return _clean_registration(v)
    send_via: str = Field("whatsapp", pattern=r"^(sms|whatsapp|none)$")
    schedules: list[DoctorScheduleCreate] = Field(default_factory=list)
    schedule_later: bool = False

    @field_validator("username", mode="before")
    @classmethod
    def empty_str_to_none(cls, v: object) -> object:
        """Treat an empty username string as 'not provided' so auto-generation kicks in."""
        if isinstance(v, str) and v.strip() == "":
            return None
        return v
