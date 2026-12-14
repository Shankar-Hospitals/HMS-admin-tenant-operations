"""A-27: medical certificates, procedure consent forms and their hospital templates."""
import uuid
from datetime import date, datetime
from typing import List, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, model_validator

CertificateKind = Literal["sick_leave", "fitness", "general"]
TemplateKind = Literal["sick_leave", "fitness", "general", "consent"]


class CertificateTemplateCreate(BaseModel):
    kind: TemplateKind
    name: str = Field(min_length=2, max_length=200)
    body: str = Field(min_length=20, max_length=8000)


class CertificateTemplateUpdate(BaseModel):
    name: Optional[str] = Field(None, min_length=2, max_length=200)
    body: Optional[str] = Field(None, min_length=20, max_length=8000)
    is_active: Optional[bool] = None


class CertificateTemplateRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    kind: str
    name: str
    body: str
    is_active: bool
    created_at: datetime


class CertificateCreate(BaseModel):
    visit_id: uuid.UUID
    kind: CertificateKind
    template_id: Optional[uuid.UUID] = None   # else the built-in wording for the kind
    from_date: Optional[date] = None          # sick leave: first day of rest; fitness: fit to resume from
    to_date: Optional[date] = None            # sick leave only
    diagnosis: Optional[str] = Field(None, max_length=500)   # optional: printed only when given
    addressed_to: Optional[str] = Field(None, max_length=255)
    remarks: Optional[str] = Field(None, max_length=2000)

    @model_validator(mode="after")
    def _by_kind(self):
        if self.kind == "sick_leave":
            if self.from_date is None or self.to_date is None:
                raise ValueError("A sick leave certificate needs from and to dates")
            if self.to_date < self.from_date:
                raise ValueError("The to date is before the from date")
            if (self.to_date - self.from_date).days >= 366:
                raise ValueError("Sick leave is limited to one year per certificate")
        elif self.to_date is not None:
            raise ValueError("Only a sick leave certificate has a to date")
        if self.kind == "fitness" and self.from_date is None:
            raise ValueError("A fitness certificate needs the date the patient is fit from")
        return self


class CancelRequest(BaseModel):
    reason: str = Field(min_length=3, max_length=500)


class CertificateRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    certificate_number: str
    visit_id: uuid.UUID
    patient_id: uuid.UUID
    doctor_id: uuid.UUID
    template_id: Optional[uuid.UUID] = None
    kind: str
    from_date: Optional[date] = None
    to_date: Optional[date] = None
    days: Optional[int] = None
    diagnosis: Optional[str] = None
    addressed_to: Optional[str] = None
    body: str
    remarks: Optional[str] = None
    status: str
    issued_on: date
    cancelled_at: Optional[datetime] = None
    cancel_reason: Optional[str] = None
    created_at: datetime
    doctor_name: Optional[str] = None
    patient_name: Optional[str] = None


class ConsentFormCreate(BaseModel):
    visit_id: uuid.UUID
    procedure_name: str = Field(min_length=3, max_length=255)
    template_id: Optional[uuid.UUID] = None


class ConsentSignature(BaseModel):
    signer_name: str = Field(min_length=2, max_length=255)
    # "self" when the patient signs; otherwise the guardian's relation to the patient, e.g. "mother"
    signer_relation: str = Field("self", min_length=2, max_length=50)
    witness_name: Optional[str] = Field(None, max_length=255)
    # PNG from the signature pad, as a data URL or plain base64
    signature_png: str = Field(min_length=20, max_length=700_000)


class ConsentFormRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    consent_number: str
    visit_id: uuid.UUID
    patient_id: uuid.UUID
    doctor_id: uuid.UUID
    template_id: Optional[uuid.UUID] = None
    procedure_name: str
    body: str
    status: str
    signer_name: Optional[str] = None
    signer_relation: Optional[str] = None
    witness_name: Optional[str] = None
    signed_via: Optional[str] = None
    signed_at: Optional[datetime] = None
    cancelled_at: Optional[datetime] = None
    cancel_reason: Optional[str] = None
    created_at: datetime
    doctor_name: Optional[str] = None
    patient_name: Optional[str] = None


class PatientCertificates(BaseModel):
    certificates: List[CertificateRead]
    consent_forms: List[ConsentFormRead]
