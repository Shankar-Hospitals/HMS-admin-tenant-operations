import uuid
from datetime import date, datetime
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, EmailStr, Field, field_validator

from app.schemas.consent import ConsentCapture


def _aadhaar(value: Optional[str]) -> Optional[str]:
    """A-21: optional; spaces and hyphens allowed, must be 12 digits when given."""
    if value is None:
        return None
    digits = value.replace(" ", "").replace("-", "")
    if not digits:
        return None
    if not (digits.isdigit() and len(digits) == 12):
        raise ValueError("Aadhaar must be 12 digits")
    return digits


def _language(value: Optional[str]) -> Optional[str]:
    """A-51: a supported language code, or None for English."""
    from app.services.translations import normalise_language

    return normalise_language(value)


class PatientCreate(BaseModel):
    first_name: str = Field(..., max_length=100)
    last_name: str = Field(default="", max_length=100)   # HMS-R036: many patients use one name
    dob: Optional[date] = None
    # HMS-R036: without a birth date, the age given at the desk; HMS works out an estimated date from it
    age: Optional[int] = Field(default=None, ge=0, le=130)
    age_months: Optional[int] = Field(default=None, ge=0, le=35)   # for a small child, instead of ``age``
    gender: str  # male | female | other
    phone: str
    email: Optional[EmailStr] = None
    address: Optional[str] = None
    blood_group: Optional[str] = None
    insurance_provider: Optional[str] = None
    insurance_id: Optional[str] = None
    aadhar_number: Optional[str] = None  # A-21: optional, 12 digits; stored encrypted
    legacy_uhid: Optional[str] = Field(default=None, max_length=30)  # previous system's number
    emergency_contact_name: Optional[str] = None
    emergency_contact_phone: Optional[str] = None
    emergency_contact_relation: Optional[str] = None
    rate_plan_id: Optional[uuid.UUID] = None  # A-13: tariff plan (None = general/default plan)
    preferred_language: Optional[str] = None  # A-51: "kn" etc.; None/"en" = English
    # Set true to proceed after a duplicate warning has been shown to the user.
    override_duplicate: bool = False
    # A-48: the patient's answers to the privacy notice shown at registration (recorded with the patient)
    consent: Optional[ConsentCapture] = None

    @field_validator("first_name", "last_name")
    @classmethod
    def _tidy_name(cls, value: str) -> str:
        return " ".join(value.split())

    @field_validator("first_name")
    @classmethod
    def _name_given(cls, value: str) -> str:
        if not value:
            raise ValueError("The patient's name is required")
        return value

    @field_validator("aadhar_number")
    @classmethod
    def _check_aadhaar(cls, value: Optional[str]) -> Optional[str]:
        return _aadhaar(value)

    @field_validator("preferred_language")
    @classmethod
    def _check_language(cls, value: Optional[str]) -> Optional[str]:
        return _language(value)


class PatientRead(BaseModel):
    id: uuid.UUID
    uhid: str
    first_name: str
    last_name: str
    dob: Optional[date] = None
    dob_estimated: bool = False   # HMS-R036: worked out from an age
    age: Optional[int] = None
    gender: str
    phone: str
    email: Optional[str] = None
    address: Optional[str] = None
    blood_group: Optional[str] = None
    insurance_provider: Optional[str] = None
    insurance_id: Optional[str] = None
    # A-21: the Aadhaar number is never returned, only its last four digits.
    aadhaar_last4: Optional[str] = None
    aadhaar_masked: Optional[str] = None
    legacy_uhid: Optional[str] = None
    emergency_contact_name: Optional[str] = None
    emergency_contact_phone: Optional[str] = None
    emergency_contact_relation: Optional[str] = None
    rate_plan_id: Optional[uuid.UUID] = None  # A-13: tariff plan (None = general/default plan)
    preferred_language: Optional[str] = None  # A-51
    is_active: bool
    merged_into_id: Optional[uuid.UUID] = None   # A-52: merged into this patient

    model_config = {"from_attributes": True}


class PatientUpdate(BaseModel):
    first_name: Optional[str] = None
    last_name: Optional[str] = None
    dob: Optional[date] = None
    age: Optional[int] = Field(default=None, ge=0, le=130)
    gender: Optional[str] = None
    phone: Optional[str] = None
    email: Optional[EmailStr] = None
    address: Optional[str] = None
    blood_group: Optional[str] = None
    insurance_provider: Optional[str] = None
    insurance_id: Optional[str] = None
    aadhar_number: Optional[str] = None  # A-21: 12 digits, or null/"" to clear
    legacy_uhid: Optional[str] = Field(default=None, max_length=30)
    emergency_contact_name: Optional[str] = None
    emergency_contact_phone: Optional[str] = None
    emergency_contact_relation: Optional[str] = None
    rate_plan_id: Optional[uuid.UUID] = None  # A-13: tariff plan (None = general/default plan)
    preferred_language: Optional[str] = None  # A-51: "kn" etc.; None/"" /"en" = English

    @field_validator("aadhar_number")
    @classmethod
    def _check_aadhaar(cls, value: Optional[str]) -> Optional[str]:
        return _aadhaar(value)

    @field_validator("preferred_language")
    @classmethod
    def _check_language(cls, value: Optional[str]) -> Optional[str]:
        return _language(value)


class PatientDuplicateCandidate(BaseModel):
    id: uuid.UUID
    uhid: str
    first_name: str
    last_name: str
    phone: str
    dob: Optional[date] = None
    patient_age: Optional[str] = None      # HMS-R036: relatives share a phone; age and sex tell them apart
    patient_gender: Optional[str] = None
    aadhaar_masked: Optional[str] = None
    matched_on: List[str]

    model_config = {"from_attributes": True}


# ── Patient History (for doctor consultation view) ──────────────────────────

class PatientHistoryConsultation(BaseModel):
    chief_complaint: Optional[str] = None
    examination: Optional[str] = None
    diagnosis_icd10: Optional[List[Dict[str, Any]]] = None
    notes: Optional[str] = None
    follow_up_date: Optional[date] = None


class PatientHistoryLabResult(BaseModel):
    results: Optional[Dict[str, Any]] = None
    reported_at: datetime
    report_url: Optional[str] = None
    corrected_at: Optional[datetime] = None     # HMS-R050


class PatientHistoryLabOrder(BaseModel):
    id: Optional[uuid.UUID] = None
    tests: Optional[List[Dict[str, Any]]] = None
    status: str
    result: Optional[PatientHistoryLabResult] = None


class PatientHistoryItem(BaseModel):
    visit_id: uuid.UUID
    visit_date: datetime
    status: str
    doctor_name: Optional[str] = None
    department_name: Optional[str] = None
    consultation: Optional[PatientHistoryConsultation] = None
    medicines: Optional[List[Dict[str, Any]]] = None
    prescription_instructions: Optional[str] = None
    lab_orders: List[PatientHistoryLabOrder] = []
