"""A-17: patient allergies, banner data, follow-up and clinical document settings."""
import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import List, Literal, Optional

from pydantic import BaseModel, Field, field_validator

AllergyType = Literal["drug", "food", "other"]
AllergySeverity = Literal["mild", "moderate", "severe", "unknown"]


class AllergyCreate(BaseModel):
    patient_id: uuid.UUID
    allergen: str = Field(min_length=1, max_length=200)
    allergy_type: AllergyType = "other"
    reaction: Optional[str] = Field(None, max_length=1000)
    severity: AllergySeverity = "unknown"

    @field_validator("allergen")
    @classmethod
    def _strip(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("allergen is required")
        return value


class AllergyUpdate(BaseModel):
    allergy_type: Optional[AllergyType] = None
    reaction: Optional[str] = Field(None, max_length=1000)
    severity: Optional[AllergySeverity] = None


class AllergyInactivate(BaseModel):
    reason: str = Field(min_length=3, max_length=500)


class AllergyRead(BaseModel):
    id: uuid.UUID
    patient_id: uuid.UUID
    allergen: str
    allergy_type: str
    reaction: Optional[str] = None
    severity: str
    source: str
    recorded_by: Optional[uuid.UUID] = None
    is_active: bool
    inactivated_at: Optional[datetime] = None
    inactivation_reason: Optional[str] = None
    created_at: datetime

    model_config = {"from_attributes": True}


class BannerAlert(BaseModel):
    id: uuid.UUID
    alert_type: str
    severity: str
    description: str

    model_config = {"from_attributes": True}


class PatientBanner(BaseModel):
    """What the nurse, doctor and pharmacy screens show above the patient."""
    patient_id: uuid.UUID
    visit_id: Optional[uuid.UUID] = None
    allergies: List[AllergyRead] = []
    known_no_allergies: Optional[bool] = None   # from the latest vitals, only when no allergy is recorded
    alerts: List[BannerAlert] = []
    follow_up_of_visit_id: Optional[uuid.UUID] = None


class FollowUpEligibility(BaseModel):
    eligible: bool
    reason: str
    window_days: int = 0
    free_visits: int = 0
    used: int = 0
    index_visit_id: Optional[uuid.UUID] = None
    index_visit_date: Optional[date] = None
    days_since: Optional[int] = None
    # HMS-R053: a package or health card that pays for it, or for part of it, and what is left before GST
    covered_by: Optional[str] = None
    to_pay: Optional[Decimal] = None


class FollowUpBook(BaseModel):
    visit_id: uuid.UUID
    slot_time: Optional[datetime] = None   # default: first free slot on the consultation's follow-up date


class ClinicalDocumentSettings(BaseModel):
    show_diagnosis_on_patient_copy: bool = True


class PatientScreenSettings(BaseModel):
    """A-58: whether consulting rooms may use a patient-facing second display."""
    enabled: bool = False


class PatientScreenSettingsRead(PatientScreenSettings):
    suggest_from_notes: bool   # A-60: this server has a local model
