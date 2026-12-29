import uuid
from datetime import datetime
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field, model_validator


class MedicineItem(BaseModel):
    medicine: str = ""
    medicine_master_id: Optional[uuid.UUID] = None
    medicine_product_id: Optional[uuid.UUID] = None
    is_free_text: bool = False
    free_text_reason: Optional[str] = None
    strength: Optional[str] = None
    dose: Optional[str] = None
    route: str = "oral"
    frequency: Optional[str] = None
    duration: Optional[str] = None
    quantity: Optional[str] = None
    quantity_override_reason: Optional[str] = None
    dosage_form: Optional[str] = None
    timing_relative_to_food: Optional[str] = None
    instructions: Optional[str] = None
    # A-26: reason for prescribing despite a drug allergy warning
    safety_override_reason: Optional[str] = Field(None, max_length=1000)


class PrescriptionDraftForm(BaseModel):
    """HMS-R024: the prescription page as typed, also half filled in. Checked only when it is saved as a prescription."""
    medicines: List[Dict[str, Any]] = Field(default_factory=list, max_length=100)
    lab_tests: List[Dict[str, Any]] = Field(default_factory=list, max_length=100)
    instructions: Optional[str] = Field(None, max_length=10_000)

    @model_validator(mode="after")
    def _limit_size(self) -> "PrescriptionDraftForm":
        if len(self.model_dump_json()) > 200_000:
            raise ValueError("The unsaved prescription is too large")
        return self


class PrescriptionDraftRead(BaseModel):
    form: PrescriptionDraftForm
    saved_at: datetime
    saved_by_name: Optional[str] = None


class LabTestItem(BaseModel):
    """Controlled Lab Test Master reference — free-text ordering is not
    accepted for new prescriptions (legacy free-text LabOrder rows remain
    readable via LabOrderRead, but are never produced by this schema)."""
    test_id: uuid.UUID
    notes: Optional[str] = None


class PrescriptionItemRead(BaseModel):
    id: uuid.UUID
    prescription_id: uuid.UUID
    medicine: str
    medicine_master_id: Optional[uuid.UUID] = None
    medicine_product_id: Optional[uuid.UUID] = None
    generic_name_snapshot: Optional[str] = None
    brand_name_snapshot: Optional[str] = None
    strength_snapshot: Optional[str] = None
    dosage_form_snapshot: Optional[str] = None
    route_snapshot: Optional[str] = None
    strength: Optional[str] = None
    dose: Optional[str] = None
    route: Optional[str] = "oral"
    frequency: Optional[str] = None
    duration: Optional[str] = None
    quantity: Optional[str] = None
    auto_quantity: Optional[str] = None
    final_quantity: Optional[str] = None
    quantity_override_flag: bool = False
    quantity_override_reason: Optional[str] = None
    instructions: Optional[str] = None
    dosage_form: Optional[str] = None
    timing_relative_to_food: Optional[str] = None
    safety_warnings: Optional[List[Dict[str, Any]]] = None   # A-26
    safety_override_reason: Optional[str] = None

    model_config = {"from_attributes": True}


class PrescriptionSafetyCheck(BaseModel):
    """A-26: check items before saving; same item shape as a prescription."""
    visit_id: uuid.UUID
    items: List[MedicineItem]


class PrescriptionSafetyCheckRead(BaseModel):
    warnings: List[Dict[str, Any]]
    blocking: bool


class PrescriptionCreate(BaseModel):
    visit_id: uuid.UUID
    consultation_id: Optional[uuid.UUID] = None
    doctor_id: Optional[uuid.UUID] = None
    items: Optional[List[MedicineItem]] = None
    medicines: Optional[List[MedicineItem]] = None
    instructions: Optional[str] = None
    lab_tests: Optional[List[LabTestItem]] = None  # doctor can include lab tests with prescription


class PrescriptionUpdate(BaseModel):
    consultation_id: Optional[uuid.UUID] = None
    doctor_id: Optional[uuid.UUID] = None
    items: Optional[List[MedicineItem]] = None
    medicines: Optional[List[MedicineItem]] = None
    instructions: Optional[str] = None
    lab_tests: Optional[List[LabTestItem]] = None
    amendment_reason: Optional[str] = Field(None, max_length=1000)   # HMS-R002: required once the visit is completed


class PrescriptionVersionRead(BaseModel):
    """HMS-R002: the prescription exactly as it stood at one completion or amendment."""
    version: int
    medicines: List[Dict[str, Any]] = []
    instructions: Optional[str] = None
    reason: Optional[str] = None
    created_by_name: Optional[str] = None
    created_by_role: Optional[str] = None
    created_at: datetime


class PrescriptionRead(BaseModel):
    id: uuid.UUID
    visit_id: uuid.UUID
    consultation_id: Optional[uuid.UUID] = None
    doctor_id: Optional[uuid.UUID] = None
    status: str = "finalized"
    version: int = 1
    items: Optional[List[PrescriptionItemRead]] = None
    medicines: Optional[List[Dict[str, Any]]] = None
    instructions: Optional[str] = None
    lab_tests: Optional[List[Dict[str, Any]]] = None
    created_at: datetime

    model_config = {"from_attributes": True}


class PatientMedicineTranslation(BaseModel):
    """A-51 wording for one medicine; None where the hospital has no translation."""
    medicine: Optional[str] = None
    frequency: Optional[str] = None
    timing: Optional[str] = None
    route: Optional[str] = None
    duration: Optional[str] = None


class PatientMedicineView(BaseModel):
    medicine: str
    strength: Optional[str] = None
    dose: Optional[str] = None
    frequency: Optional[str] = None
    timing: Optional[str] = None
    route: Optional[str] = None
    duration: Optional[str] = None
    instructions: Optional[str] = None
    translation: Optional[PatientMedicineTranslation] = None


class PatientLabTestView(BaseModel):
    test_name: str
    notes: Optional[str] = None


class PatientPrescriptionView(BaseModel):
    """A-58: the only prescription fields sent to the patient-facing display."""
    visit_id: uuid.UUID
    patient_name: str
    doctor_name: Optional[str] = None
    medicines: List[PatientMedicineView]
    lab_tests: List[PatientLabTestView] = []
    instructions: Optional[str] = None
    language: Optional[str] = None   # second language of the ``translation`` blocks, e.g. "kn"
