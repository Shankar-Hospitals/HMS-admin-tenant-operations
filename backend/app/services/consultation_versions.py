"""A-47: consultation version history.

Version 1 is stored when a consultation is completed. Each amendment stores the amended content as the next
version, with the author and a required reason, so the earlier text stays retrievable unchanged. When the visit
already has a prescription document request, its snapshot is retaken so the next PDF shows the amended content;
earlier PDFs stay as older document versions.
"""
from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.tenant.consultation import Consultation, ConsultationVersion

SNAPSHOT_FIELDS = ("status", "chief_complaint", "history", "examination", "provisional_diagnosis_icd10",
                   "diagnosis_icd10", "advice", "notes", "follow_up_date")
LOCKED_STATUSES = frozenset({"completed", "amended"})
LEGACY_REASON = "Recorded at first amendment (completed before version history)"


def snapshot(consultation: Consultation) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for field in SNAPSHOT_FIELDS:
        value = getattr(consultation, field, None)
        out[field] = value.isoformat() if hasattr(value, "isoformat") else value
    return out


def _user_uuid(current_user: dict | None) -> uuid.UUID | None:
    try:
        return uuid.UUID(str((current_user or {}).get("sub")))
    except (TypeError, ValueError):
        return None


async def latest_version(session: AsyncSession, consultation_id: uuid.UUID) -> int:
    return int(await session.scalar(select(func.coalesce(func.max(ConsultationVersion.version), 0))
                                    .where(ConsultationVersion.consultation_id == consultation_id)) or 0)


async def record_version(session: AsyncSession, consultation: Consultation, current_user: dict | None,
                         reason: str | None = None) -> ConsultationVersion:
    """Store the consultation's current content as the next version. The caller holds the consultation row lock."""
    version = ConsultationVersion(
        id=uuid.uuid4(), consultation_id=consultation.id,
        version=await latest_version(session, consultation.id) + 1,
        snapshot=snapshot(consultation), reason=reason,
        created_by=_user_uuid(current_user), created_by_role=(current_user or {}).get("role"),
    )
    session.add(version)
    await session.flush()
    return version


async def record_completion(session: AsyncSession, consultation: Consultation, current_user: dict | None) -> None:
    """Version 1, by the doctor who completed the consultation. No-op when a version already exists."""
    if not await latest_version(session, consultation.id):
        await record_version(session, consultation, current_user)


async def ensure_legacy_version(session: AsyncSession, consultation: Consultation) -> None:
    """Before the first amendment of a consultation completed before A-47 (and missed by the migration
    backfill), keep its current content as version 1 with the author unknown."""
    if not await latest_version(session, consultation.id):
        await record_version(session, consultation, None, LEGACY_REASON)


async def list_versions(session: AsyncSession, consultation_id: uuid.UUID) -> list[ConsultationVersion]:
    return list((await session.scalars(select(ConsultationVersion)
                                       .where(ConsultationVersion.consultation_id == consultation_id)
                                       .order_by(ConsultationVersion.version))).all())


async def refresh_document_snapshot(session: AsyncSession, consultation: Consultation) -> bool:
    """Retake the prescription PDF snapshot after an amendment. Returns True when a request was updated."""
    from app.models.tenant.doctor import Doctor
    from app.models.tenant.document_request import PrescriptionDocumentRequest
    from app.models.tenant.patient import Patient
    from app.models.tenant.prescription import Prescription
    from app.models.tenant.visit import Visit
    from app.services.consultation_completion import _document_snapshot, _translation
    from app.services.prescription_clinical import clinical_sections

    request = (await session.execute(select(PrescriptionDocumentRequest)
                                     .where(PrescriptionDocumentRequest.visit_id == consultation.visit_id)
                                     .with_for_update())).scalar_one_or_none()
    if not request:
        return False
    prescription = (await session.execute(select(Prescription).options(selectinload(Prescription.items))
                                          .where(Prescription.id == request.prescription_id))).scalar_one_or_none()
    visit = await session.get(Visit, consultation.visit_id)
    if not prescription or not visit:
        return False
    await session.flush()
    patient = await session.get(Patient, visit.patient_id)
    doctor = await session.get(Doctor, prescription.doctor_id) if prescription.doctor_id else None
    request.snapshot_json = _document_snapshot(prescription, visit, patient, doctor,
                                               await clinical_sections(session, visit),
                                               await _translation(session, prescription, patient))
    request.status = "PENDING_GENERATION"
    request.document_version_id = None
    request.failure_reason = None
    request.generated_at = None
    return True
