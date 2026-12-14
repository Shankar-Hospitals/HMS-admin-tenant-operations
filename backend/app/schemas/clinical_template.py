"""A-28: clinical template schemas. ``content`` is validated per kind."""
import uuid
from datetime import datetime
from typing import Any, List, Literal, Optional

from pydantic import BaseModel, Field, field_validator, model_validator

from app.schemas.prescription import MedicineItem

TemplateKind = Literal["consultation", "diagnosis", "rx_set", "order_set"]


class ConsultationContent(BaseModel):
    chief_complaint: Optional[str] = Field(None, max_length=4000)
    history: Optional[str] = Field(None, max_length=8000)
    examination: Optional[str] = Field(None, max_length=8000)
    notes: Optional[str] = Field(None, max_length=8000)

    @model_validator(mode="after")
    def _not_empty(self):
        if not any((v or "").strip() for v in (self.chief_complaint, self.history, self.examination, self.notes)):
            raise ValueError("A consultation template needs at least one section")
        return self


class DiagnosisContent(BaseModel):
    code: str = Field(..., min_length=3, max_length=10)
    description: str = Field(..., min_length=1, max_length=500)

    @field_validator("code")
    @classmethod
    def _upper(cls, v: str) -> str:
        return v.strip().upper()


class RxSetContent(BaseModel):
    items: List[MedicineItem] = Field(..., min_length=1, max_length=30)


class OrderSetContent(BaseModel):
    lab_test_ids: List[uuid.UUID] = Field(default_factory=list, max_length=30)
    follow_up_days: Optional[int] = Field(None, ge=1, le=365)

    @model_validator(mode="after")
    def _not_empty(self):
        if not self.lab_test_ids and not self.follow_up_days:
            raise ValueError("An order set needs lab tests or a follow-up interval")
        if len(set(self.lab_test_ids)) != len(self.lab_test_ids):
            raise ValueError("A lab test appears twice in the order set")
        return self


CONTENT_MODELS = {"consultation": ConsultationContent, "diagnosis": DiagnosisContent,
                  "rx_set": RxSetContent, "order_set": OrderSetContent}


def validate_content(kind: str, content: Any) -> dict:
    return CONTENT_MODELS[kind].model_validate(content).model_dump(mode="json", exclude_none=True)


class ClinicalTemplateCreate(BaseModel):
    kind: TemplateKind
    name: str = Field(..., min_length=1, max_length=200)
    content: dict
    # hospital_admin only: share with one department, or with every doctor when empty
    department_id: Optional[uuid.UUID] = None

    @model_validator(mode="after")
    def _content(self):
        self.content = validate_content(self.kind, self.content)
        self.name = self.name.strip()
        return self


class ClinicalTemplateUpdate(BaseModel):
    name: Optional[str] = Field(None, min_length=1, max_length=200)
    content: Optional[dict] = None
    is_active: Optional[bool] = None


class ClinicalTemplateRead(BaseModel):
    id: uuid.UUID
    kind: str
    name: str
    owner_doctor_id: Optional[uuid.UUID] = None
    department_id: Optional[uuid.UUID] = None
    content: dict
    is_active: bool
    scope: str = "own"     # own | department | hospital
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}


class RxSetApplyRead(BaseModel):
    """Items ready to insert into a prescription form, and the ones left out (inactive medicine)."""
    items: List[dict]
    skipped: List[dict]
    follow_up_days: Optional[int] = None   # order sets
