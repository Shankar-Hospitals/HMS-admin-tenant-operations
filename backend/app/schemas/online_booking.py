"""HMS-R047 (A-24): online booking, the hospital's rules and what the website and app send and get."""
from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.schemas.consent import ConsentCapture


PayOnline = Literal["off", "optional", "required"]


class BookingRules(BaseModel):
    """Set by the hospital admin. Off until someone turns it on."""
    model_config = ConfigDict(extra="forbid")
    enabled: bool = False
    days_ahead: int = Field(30, ge=1, le=90)                  # how far ahead a patient may book
    min_notice_minutes: int = Field(60, ge=0, le=2880)        # no booking closer to the slot than this
    change_until_hours: int = Field(2, ge=0, le=72)           # no change or cancellation online closer than this
    hidden_doctor_ids: list[uuid.UUID] = Field(default_factory=list, max_length=500)   # bookable at the desk only
    pay_online: PayOnline = "off"                             # the fee while booking: no, if the patient wants, always


class BookingSettingsRead(BookingRules):
    page_path: Optional[str] = None       # null: the hospital has no public address (slug)
    sms_ready: bool                       # without a live SMS account no sign-in code arrives
    notice_ready: bool                    # a privacy notice is published
    payments_ready: bool                  # without a live Razorpay account nobody can pay while booking


class BookingInfo(BaseModel):
    hospital_name: str
    logo_url: Optional[str] = None
    contact_phone: Optional[str] = None
    timezone: str
    open: bool
    days_ahead: int
    change_until_hours: int
    today: date
    pay_online: PayOnline                 # "off" also when the hospital has no working payment account


class BookingDoctor(BaseModel):
    id: uuid.UUID
    full_name: str
    specialization: str
    qualification: Optional[str] = None
    department_id: Optional[uuid.UUID] = None
    department_name: Optional[str] = None
    consultation_fee: Decimal


class DaySlots(BaseModel):
    day: date
    slots: list[datetime]


class OnlinePatientCreate(BaseModel):
    """A new patient for the signed-in phone. Everything else is completed at the desk."""
    model_config = ConfigDict(extra="forbid")
    first_name: str = Field(..., min_length=1, max_length=100)
    last_name: str = Field("", max_length=100)
    gender: Literal["male", "female", "other"]
    dob: Optional[date] = None
    age: Optional[int] = Field(None, ge=0, le=120)
    consent: Optional[ConsentCapture] = None

    @field_validator("first_name", "last_name")
    @classmethod
    def _plain_name(cls, value: str) -> str:
        value = " ".join(value.split())
        if any(c in value for c in "<>{}[]\\/@:") or any(c.isdigit() for c in value):
            raise ValueError("A name has letters only")
        return value

    @model_validator(mode="after")
    def _born(self):
        if not self.first_name:
            raise ValueError("The patient's name is required")
        if self.dob is None and self.age is None:
            raise ValueError("Give the birth date or the age")
        if self.dob is not None and self.dob.year < 1900:
            raise ValueError("The birth date is not right")
        return self


class HoldRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    patient_id: uuid.UUID
    doctor_id: uuid.UUID
    slot_time: datetime
    channel: Literal["web", "app"] = "web"

    @field_validator("slot_time")
    @classmethod
    def _has_zone(cls, value: datetime) -> datetime:
        if value.tzinfo is None:
            raise ValueError("The time needs its offset from UTC")
        return value


class MoveRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    slot_time: datetime

    _has_zone = field_validator("slot_time")(HoldRequest._has_zone.__func__)


class CancelRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reason: Optional[str] = Field(None, max_length=200)


class MyAppointment(BaseModel):
    """What the patient sees: no notes, no internal reasons."""
    id: uuid.UUID
    status: str
    slot_time: datetime
    expected_time: Optional[datetime] = None      # the doctor is running late
    hold_expires_at: Optional[datetime] = None
    hold_seconds_left: Optional[int] = None       # for a countdown: the clock of the patient's phone may be wrong
    patient_id: uuid.UUID
    patient_first_name: str
    doctor_id: uuid.UUID
    doctor_name: str
    department_name: Optional[str] = None
    place: Optional[str] = None
    doctor_unavailable: bool = False              # the patient is asked to choose another time or cancel
    can_change: bool = False
    change_until: Optional[datetime] = None
    to_pay: Optional[Decimal] = None              # while the time is held and the fee can be paid now
    paid_online: Optional[Decimal] = None
    to_return: Optional[Decimal] = None           # the part that the hospital returns; see ``returned``
    returned: bool = False


class PaymentOrder(BaseModel):
    """What Razorpay's payment window needs."""
    key_id: str
    order_id: str
    amount_paise: int
    currency: Literal["INR"] = "INR"
    hold_seconds_left: int


class MyAppointments(BaseModel):
    upcoming: list[MyAppointment]
    past: list[MyAppointment]
