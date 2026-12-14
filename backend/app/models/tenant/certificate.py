"""Medical certificates and procedure consent forms (A-27).

* ``certificate_templates``: hospital-controlled wording for each kind (sick leave, fitness, general "to whom it
  may concern", procedure consent), with ``{placeholders}`` filled at issue time.
* ``medical_certificates``: issued by the visit's doctor, numbered ``MC-000001`` per hospital. The rendered text is
  stored on the row, so a later template edit never changes an issued certificate.
* ``consent_forms``: numbered ``CF-000001`` per hospital; signed by the patient or a guardian on screen (signature
  image) or on paper (scanned upload).

Neither is ever deleted: cancelling keeps the row with a reason, and the PDF then shows it as cancelled.
"""
import uuid
from datetime import date, datetime
from typing import Optional

from sqlalchemy import Boolean, CheckConstraint, Date, DateTime, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin

CERTIFICATE_KINDS = ("sick_leave", "fitness", "general")
TEMPLATE_KINDS = (*CERTIFICATE_KINDS, "consent")
CERTIFICATE_STATUSES = ("ISSUED", "CANCELLED")
CONSENT_STATUSES = ("PENDING_SIGNATURE", "SIGNED", "CANCELLED")


class CertificateTemplate(Base, TimestampMixin):
    __tablename__ = "certificate_templates"
    __table_args__ = (
        CheckConstraint("kind IN ('sick_leave', 'fitness', 'general', 'consent')", name="ck_certificate_templates_kind"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    kind: Mapped[str] = mapped_column(String(20), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_by: Mapped[Optional[uuid.UUID]] = mapped_column(nullable=True)


class MedicalCertificate(Base, TimestampMixin):
    __tablename__ = "medical_certificates"
    __table_args__ = (
        CheckConstraint("kind IN ('sick_leave', 'fitness', 'general')", name="ck_medical_certificates_kind"),
        CheckConstraint("status IN ('ISSUED', 'CANCELLED')", name="ck_medical_certificates_status"),
        CheckConstraint("to_date IS NULL OR from_date IS NULL OR to_date >= from_date",
                        name="ck_medical_certificates_dates"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    certificate_number: Mapped[str] = mapped_column(String(20), nullable=False, unique=True)
    visit_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("visits.id"), nullable=False, index=True)
    patient_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("patients.id"), nullable=False, index=True)
    doctor_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("doctors.id"), nullable=False)
    template_id: Mapped[Optional[uuid.UUID]] = mapped_column(ForeignKey("certificate_templates.id"), nullable=True)
    kind: Mapped[str] = mapped_column(String(20), nullable=False)
    from_date: Mapped[Optional[date]] = mapped_column(Date)
    to_date: Mapped[Optional[date]] = mapped_column(Date)
    days: Mapped[Optional[int]] = mapped_column(Integer)
    diagnosis: Mapped[Optional[str]] = mapped_column(Text)
    addressed_to: Mapped[Optional[str]] = mapped_column(String(255))
    body: Mapped[str] = mapped_column(Text, nullable=False)
    remarks: Mapped[Optional[str]] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(12), nullable=False, default="ISSUED")
    issued_on: Mapped[date] = mapped_column(Date, nullable=False)
    issued_by: Mapped[Optional[uuid.UUID]] = mapped_column(nullable=True)
    cancelled_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    cancelled_by: Mapped[Optional[uuid.UUID]] = mapped_column(nullable=True)
    cancel_reason: Mapped[Optional[str]] = mapped_column(Text)


class ConsentForm(Base, TimestampMixin):
    __tablename__ = "consent_forms"
    __table_args__ = (
        CheckConstraint("status IN ('PENDING_SIGNATURE', 'SIGNED', 'CANCELLED')", name="ck_consent_forms_status"),
        CheckConstraint("signed_via IS NULL OR signed_via IN ('signature', 'scan')", name="ck_consent_forms_signed_via"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    consent_number: Mapped[str] = mapped_column(String(20), nullable=False, unique=True)
    visit_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("visits.id"), nullable=False, index=True)
    patient_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("patients.id"), nullable=False, index=True)
    doctor_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("doctors.id"), nullable=False)
    template_id: Mapped[Optional[uuid.UUID]] = mapped_column(ForeignKey("certificate_templates.id"), nullable=True)
    procedure_name: Mapped[str] = mapped_column(String(255), nullable=False)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="PENDING_SIGNATURE")
    created_by: Mapped[Optional[uuid.UUID]] = mapped_column(nullable=True)
    # who signed: the patient ("self") or a guardian, with their relation to the patient
    signer_name: Mapped[Optional[str]] = mapped_column(String(255))
    signer_relation: Mapped[Optional[str]] = mapped_column(String(50))
    witness_name: Mapped[Optional[str]] = mapped_column(String(255))
    signed_via: Mapped[Optional[str]] = mapped_column(String(10))
    signed_file_key: Mapped[Optional[str]] = mapped_column(String(400))
    signed_file_type: Mapped[Optional[str]] = mapped_column(String(50))
    signed_file_sha256: Mapped[Optional[str]] = mapped_column(String(64))
    signed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    signature_recorded_by: Mapped[Optional[uuid.UUID]] = mapped_column(nullable=True)
    cancelled_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    cancelled_by: Mapped[Optional[uuid.UUID]] = mapped_column(nullable=True)
    cancel_reason: Mapped[Optional[str]] = mapped_column(Text)
