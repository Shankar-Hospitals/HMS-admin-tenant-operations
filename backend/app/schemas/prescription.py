import uuid
from datetime import datetime
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field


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
    # A-26: reason for prescribing despite an allergy or major/contraindicated interaction warning
    safety_override_reason: Optional[str] = Field(None, max_length=1000)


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


class DrugInteractionCreate(BaseModel):
    subject_a: str = Field(..., min_length=2, max_length=200)
    subject_b: str = Field(..., min_length=2, max_length=200)
    severity: str = Field(..., pattern=r"^(minor|moderate|major|contraindicated)$")
    note: Optional[str] = Field(None, max_length=2000)


class DrugInteractionUpdate(BaseModel):
    severity: Optional[str] = Field(None, pattern=r"^(minor|moderate|major|contraindicated)$")
    note: Optional[str] = Field(None, max_length=2000)
    is_active: Optional[bool] = None


class DrugInteractionRead(BaseModel):
    id: uuid.UUID
    subject_a: str
    subject_b: str
    severity: str
    note: Optional[str] = None
    is_active: bool
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}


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


class PrescriptionRead(BaseModel):
    id: uuid.UUID
    visit_id: uuid.UUID
    consultation_id: Optional[uuid.UUID] = None
    doctor_id: Optional[uuid.UUID] = None
    status: str = "finalized"
    items: Optional[List[PrescriptionItemRead]] = None
    medicines: Optional[List[Dict[str, Any]]] = None
    instructions: Optional[str] = None
    lab_tests: Optional[List[Dict[str, Any]]] = None
    created_at: datetime

    model_config = {"from_attributes": True}
