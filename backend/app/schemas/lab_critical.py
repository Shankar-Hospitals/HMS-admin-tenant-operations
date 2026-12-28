"""HMS-R017: critical limits of a lab test and critical result alerts."""
import uuid
from datetime import datetime
from typing import Any, List, Literal, Optional

from pydantic import BaseModel, Field, StringConstraints, model_validator
from typing_extensions import Annotated


class CriticalLimit(BaseModel):
    """A result below ``low`` or above ``high`` is critical for this sex and age (years, ``age_to`` not included)."""
    sex: Optional[Literal["male", "female"]] = None
    age_from: Optional[float] = Field(None, ge=0, le=150)
    age_to: Optional[float] = Field(None, gt=0, le=150)
    low: Optional[float] = Field(None, allow_inf_nan=False)
    high: Optional[float] = Field(None, allow_inf_nan=False)

    model_config = {"extra": "forbid"}

    @model_validator(mode="after")
    def _consistent(self):
        if self.low is None and self.high is None:
            raise ValueError("Give a low limit, a high limit or both")
        if self.low is not None and self.high is not None and self.low >= self.high:
            raise ValueError("The low limit must be below the high limit")
        if self.age_from is not None and self.age_to is not None and self.age_from >= self.age_to:
            raise ValueError("The first age must be below the last age")
        return self


class CriticalLimits(BaseModel):
    limits: List[CriticalLimit] = Field(max_length=20)


class CriticalAlertSettings(BaseModel):
    enabled: bool
    escalation_minutes: int = Field(ge=5, le=1440)


class LabVerify(BaseModel):
    critical_confirmed: bool = False


class CriticalAcknowledge(BaseModel):
    note: Optional[str] = Field(None, max_length=500)


class CriticalInform(BaseModel):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=200)]


class CriticalAlertSummary(BaseModel):
    """What happened to the alert, shown with the lab order."""
    created_at: datetime
    informed_name: Optional[str] = None
    informed_at: Optional[datetime] = None
    acknowledged_by_name: Optional[str] = None
    acknowledged_at: Optional[datetime] = None
    acknowledgement_note: Optional[str] = None

    model_config = {"from_attributes": True}


class CriticalAlertRead(BaseModel):
    id: uuid.UUID
    lab_order_id: uuid.UUID
    visit_id: uuid.UUID
    patient_name: str
    uhid: str
    doctor_name: Optional[str] = None
    values: List[dict[str, Any]]
    created_at: datetime
    escalated: bool
    is_mine: bool
    can_acknowledge: bool
    informed_name: Optional[str] = None
    informed_at: Optional[datetime] = None
