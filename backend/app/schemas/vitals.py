import uuid
from datetime import datetime
from typing import Any, Dict, List, Literal, Optional, Union

from pydantic import BaseModel, Field, StringConstraints, field_validator, model_validator
from typing_extensions import Annotated

Measurement = Literal["blood_pressure", "temperature", "spo2", "pulse", "respiratory_rate", "weight", "height",
                      "blood_glucose", "pain_score"]
VitalName = Union[Measurement, Literal["chief_complaint", "general_condition", "level_of_consciousness", "nurse_notes"]]
Reason = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]

# Clinically plausible ranges — reject obviously wrong/dangerous data entry.
# (min, max) inclusive.
_RANGES: dict[str, tuple[float, float]] = {
    "temperature": (30.0, 45.0),        # Celsius
    "pulse": (20, 300),                 # bpm
    "respiratory_rate": (4, 80),        # breaths/min
    "bp_systolic": (40, 300),           # mmHg
    "bp_diastolic": (20, 200),          # mmHg
    "spo2": (1, 100),                   # %
    "pain_score": (0, 10),              # 0-10 scale
    "height": (20.0, 275.0),            # cm
    "weight": (0.5, 500.0),             # kg
    "blood_glucose": (10.0, 800.0),     # mg/dL
}


class VitalsCreate(BaseModel):
    visit_id: uuid.UUID
    temperature: Optional[float] = None
    pulse: Optional[int] = None
    respiratory_rate: Optional[int] = None
    bp_systolic: Optional[int] = None
    bp_diastolic: Optional[int] = None
    spo2: Optional[int] = None
    pain_score: Optional[int] = None
    height: Optional[float] = None
    weight: Optional[float] = None
    blood_glucose: Optional[float] = None
    chief_complaint: Optional[str] = None
    allergies: Optional[str] = None
    known_no_allergies: Optional[bool] = None
    general_condition: Optional[str] = None
    level_of_consciousness: Optional[str] = None
    nurse_notes: Optional[str] = None
    # HMS-R037: why a measurement was not taken, e.g. {"weight": "Patient refused"}
    not_taken: Optional[Dict[Measurement, Reason]] = None
    status: Literal["draft", "completed"] = "draft"

    @field_validator(
        "temperature", "pulse", "respiratory_rate", "bp_systolic", "bp_diastolic",
        "spo2", "pain_score", "height", "weight", "blood_glucose",
    )
    @classmethod
    def validate_clinical_range(cls, value, info):
        if value is None:
            return value
        lo, hi = _RANGES[info.field_name]
        if not (lo <= value <= hi):
            raise ValueError(f"{info.field_name} must be between {lo} and {hi}.")
        return value

    @model_validator(mode="after")
    def validate_blood_pressure_pair(self):
        # A-49: a diastolic pressure at or above the systolic is not physiologically possible (entry error).
        if self.bp_systolic is not None and self.bp_diastolic is not None and self.bp_diastolic >= self.bp_systolic:
            raise ValueError("Diastolic BP must be lower than systolic BP.")
        return self

    @model_validator(mode="after")
    def validate_known_no_allergies(self):
        allergy_text = (self.allergies or "").strip()
        has_real_allergy = bool(allergy_text) and allergy_text.lower() not in {"none", "nil", "no known allergies", "nka"}
        if self.known_no_allergies and has_real_allergy:
            raise ValueError(
                "Known No Allergies (KNA) cannot be selected together with a specific allergy. "
                "Clear the allergy text or uncheck KNA."
            )
        if has_real_allergy and self.known_no_allergies is True:
            raise ValueError("An entered allergy requires Known No Allergies to be unchecked.")
        # Normalize: KNA selected with no/placeholder text -> canonical "None".
        if self.known_no_allergies and not allergy_text:
            self.allergies = "None"
        return self

    @model_validator(mode="after")
    def validate_required_for_completion(self):
        if self.status != "completed":
            return self
        # Which vitals are needed depends on the department and age: checked when saving (HMS-R037).
        allergy_text = (self.allergies or "").strip()
        has_real_allergy = bool(allergy_text) and allergy_text.lower() not in {"none", "nil", "no known allergies", "nka"}
        if self.known_no_allergies is not True and not has_real_allergy:
            raise ValueError("Allergies must be entered, or Known No Allergies must be selected.")
        return self


class VitalsSkip(BaseModel):
    """HMS-R045: why the patient goes to the doctor without pre-vitals."""
    reason: Literal["URGENT", "REFUSED", "NOT_NEEDED", "OTHER"]
    note: Optional[str] = Field(None, max_length=500)

    @model_validator(mode="after")
    def _other_is_explained(self):
        self.note = (self.note or "").strip() or None
        if self.reason == "OTHER" and len(self.note or "") < 3:
            raise ValueError("Write the reason")
        return self


class VitalsSkipRule(BaseModel):
    """HMS-R045: whether pre-vitals can be skipped, and which nurses count as senior. Doctors always may, when it is on."""
    enabled: bool
    nurse_ids: List[uuid.UUID] = Field(default_factory=list, max_length=200)


class VitalsSkipAllowed(BaseModel):
    allowed: bool


class VitalsRead(BaseModel):
    id: uuid.UUID
    visit_id: uuid.UUID
    temperature: Optional[float] = None
    pulse: Optional[int] = None
    respiratory_rate: Optional[int] = None
    bp_systolic: Optional[int] = None
    bp_diastolic: Optional[int] = None
    spo2: Optional[int] = None
    pain_score: Optional[int] = None
    height: Optional[float] = None
    weight: Optional[float] = None
    bmi: Optional[float] = None
    blood_glucose: Optional[float] = None
    chief_complaint: Optional[str] = None
    allergies: Optional[str] = None
    known_no_allergies: Optional[bool] = None
    general_condition: Optional[str] = None
    level_of_consciousness: Optional[str] = None
    nurse_notes: Optional[str] = None
    not_taken: Optional[Dict[str, str]] = None   # HMS-R037
    status: str = "draft"
    recorded_by_user_id: uuid.UUID
    started_at: Optional[datetime] = None
    completed_at: Optional[datetime] = None
    recorded_at: datetime
    # A-49: advisory abnormal-value flags, e.g. {"field": "spo2", "value": 88, "direction": "low", "limit": 92, ...}
    flags: List[Dict[str, Any]] = []

    model_config = {"from_attributes": True}


class VitalBounds(BaseModel):
    low: Optional[float] = None    # flag when the value is below this
    high: Optional[float] = None   # flag when the value is above this (the highest unflagged value)


class VitalFlagRanges(BaseModel):
    ranges: Dict[str, VitalBounds]


class VitalRule(BaseModel):
    """HMS-R037: the vitals one department (or all) needs, for all ages or for ``age_from`` up to, not including, ``age_to``."""
    department_id: Optional[uuid.UUID] = None
    age_from: Optional[int] = Field(default=None, ge=0, le=130)
    age_to: Optional[int] = Field(default=None, ge=1, le=131)
    levels: Dict[VitalName, Literal["required", "optional", "hidden"]] = {}


class VitalRules(BaseModel):
    rules: List[VitalRule] = Field(max_length=200)


class VitalLevels(BaseModel):
    levels: Dict[str, Literal["required", "optional", "hidden"]]
