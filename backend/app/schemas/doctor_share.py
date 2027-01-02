"""A-32 (HMS-R053): share of consultants. Money and percentages are Decimal."""
import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, List, Literal, Optional

from pydantic import AfterValidator, BaseModel, Field, model_validator


def _first(day: date) -> date:
    if day.day != 1:
        raise ValueError("Give the first day of the month")
    return day


Month = Annotated[date, AfterValidator(_first)]


Part = Annotated[Decimal, Field(ge=0, max_digits=12, decimal_places=2)]
Kind = Literal["amount", "percent"]


def _percent(kind: str, part: Decimal) -> None:
    if kind == "percent" and part > 100:
        raise ValueError("A percentage is at most 100")


class ShareTermsRead(BaseModel):
    model_config = {"from_attributes": True}

    effective_from: date
    is_consultant: bool
    monthly_amount: Decimal
    guaranteed: bool
    hospital_kind: Kind
    hospital_part: Decimal


class ShareTermsIn(BaseModel):
    effective_from: Month
    is_consultant: bool
    monthly_amount: Part = Decimal("0")     # the first fees up to this go to the doctor in full
    guaranteed: bool = True                 # paid also when the fees do not reach it
    hospital_kind: Kind = "percent"
    hospital_part: Part = Decimal("0")      # of every later consultation

    @model_validator(mode="after")
    def _fits(self):
        _percent(self.hospital_kind, self.hospital_part)
        if not self.is_consultant and (self.monthly_amount or self.hospital_part):
            raise ValueError("Only a consultant gets a share")
        return self


class DoctorTerms(BaseModel):
    doctor_id: uuid.UUID
    doctor_name: str
    specialization: Optional[str] = None
    current: Optional[ShareTermsRead] = None
    later: List[ShareTermsRead] = []


class ProcedureShareRead(BaseModel):
    model_config = {"from_attributes": True}

    effective_from: date
    doctor_kind: Kind
    doctor_part: Decimal


class ProcedureShareIn(BaseModel):
    effective_from: Month
    doctor_kind: Kind
    doctor_part: Part

    @model_validator(mode="after")
    def _fits(self):
        _percent(self.doctor_kind, self.doctor_part)
        return self


class ProcedureShares(BaseModel):
    service_id: uuid.UUID
    name: str
    code: str
    current: Optional[ProcedureShareRead] = None
    later: List[ProcedureShareRead] = []


class DoctorShareRow(BaseModel):
    doctor_id: uuid.UUID
    doctor_name: str
    patients: int               # consultations that count, less those taken back
    fees: Decimal               # their full fees without GST
    consultation: Decimal       # the doctor's share, by kind
    fixed: Decimal              # added to reach the fixed amount
    procedure: Decimal
    package: Decimal
    share: Decimal


class DoctorShareLine(BaseModel):
    day: date
    uhid: Optional[str] = None
    description: str
    kind: Literal["consultation", "procedure", "package", "fixed"]
    fee: Decimal
    share: Decimal


class ShareStatement(BaseModel):
    month: date
    closed_at: Optional[datetime] = None
    can_close: bool
    total: Decimal
    doctors: List[DoctorShareRow]
    lines: List[DoctorShareLine] = []


class ShareClose(BaseModel):
    month: Month
    expected_total: Decimal
