"""Finalize the in-house prescription PDF (shared by the staff endpoint and the worker).

The PDF is rendered from the snapshot captured when the OPD consultation was
completed (``PrescriptionDocumentRequest.snapshot_json``), stored write-once by
``document_service`` in local storage, and versioned. Calling this again for
the same prescription returns the existing document.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.prescription_pdf_service import build_prescription_pdf, canonical_prescription_snapshot
from app.models.tenant.doctor import Doctor
from app.models.tenant.document import (
    DOCUMENT_TYPE_PRESCRIPTION, DOCUMENT_TYPE_PRESCRIPTION_PATIENT, DocumentVersion,
)
from app.models.tenant.document_request import PrescriptionDocumentRequest
from app.models.tenant.patient import Patient
from app.models.tenant.prescription import Prescription
from app.models.tenant.visit import Visit
from app.services.document_service import DocumentFinalizationError, DocumentIntegrityError, finalize_document
from app.services.document_storage import LocalFileDocumentStorage
from app.services import hospital_settings
from app.services.prescription_clinical import clinical_sections, patient_copy

prescription_document_storage = LocalFileDocumentStorage()


class PrescriptionDocumentError(Exception):
    """The prescription PDF could not be generated or stored; safe to retry."""


def prescription_to_snapshot(rx: Prescription, patient: Patient | None, doctor: Doctor | None,
                             clinical: dict | None = None) -> dict:
    return canonical_prescription_snapshot(
        {
            "id": rx.id,
            "visit_id": rx.visit_id,
            "uhid": rx.uhid,
            "status": rx.status,
            "instructions": rx.instructions,
            "medicines": rx.medicines,
            "created_at": rx.created_at,
            "patient_id": patient.id if patient else None,
            "patient_name": f"{patient.first_name} {patient.last_name}".strip() if patient else None,
            "doctor_id": rx.doctor_id,
            "doctor_name": doctor.full_name if doctor else None,
            "clinical": clinical,
        }
    )


async def ensure_prescription_document(
    session: AsyncSession,
    rx: Prescription,
    *,
    generated_by_user_id: Optional[uuid.UUID] = None,
) -> tuple[DocumentVersion, bool]:
    """Return ``(document, created)`` for a finalized prescription; never commits.

    On failure the document request is marked ``GENERATION_FAILED`` (the caller
    decides whether to commit that) and ``PrescriptionDocumentError`` is raised.
    """
    request = (await session.execute(
        select(PrescriptionDocumentRequest)
        .where(PrescriptionDocumentRequest.prescription_id == rx.id)
        .with_for_update()
    )).scalar_one_or_none()
    if request and request.document_version_id:
        existing = await session.get(DocumentVersion, request.document_version_id)
        if existing:
            return existing, False

    if request:
        snapshot = request.snapshot_json
    else:
        visit = await session.get(Visit, rx.visit_id)
        patient = await session.get(Patient, visit.patient_id) if visit else None
        doctor = await session.get(Doctor, rx.doctor_id) if rx.doctor_id else None
        clinical = await clinical_sections(session, visit) if visit else None   # A-17
        snapshot = prescription_to_snapshot(rx, patient, doctor, clinical)
        request = PrescriptionDocumentRequest(
            id=uuid.uuid4(), prescription_id=rx.id, visit_id=rx.visit_id,
            snapshot_json=snapshot, status="PENDING_GENERATION",
        )
        session.add(request)

    try:
        document = await finalize_document(
            session,
            document_type=DOCUMENT_TYPE_PRESCRIPTION,
            parent_id=rx.id,
            snapshot=snapshot,
            render_pdf=build_prescription_pdf,
            storage=prescription_document_storage,
            generated_by_user_id=generated_by_user_id,
        )
    except (DocumentFinalizationError, DocumentIntegrityError, OSError) as exc:
        request.status = "GENERATION_FAILED"
        request.failure_reason = str(exc)[:1000]
        raise PrescriptionDocumentError("prescription document generation failed") from exc

    request.status = "GENERATED"
    request.document_version_id = document.id
    request.generated_at = datetime.now(timezone.utc)
    return document, True


async def ensure_patient_copy_document(session: AsyncSession, rx: Prescription) -> DocumentVersion:
    """The PDF sent to the patient (A-17): the prescription document itself, or, when the hospital hides the
    diagnosis on the patient copy, a separate ``prescription_patient`` document without it. Never commits."""
    document, _ = await ensure_prescription_document(session, rx)
    show = await hospital_settings.get_setting(session, hospital_settings.SHOW_DIAGNOSIS_ON_PATIENT_COPY)
    if show or not isinstance(document.snapshot_json, dict) or "clinical" not in document.snapshot_json:
        return document
    try:
        return await finalize_document(
            session,
            document_type=DOCUMENT_TYPE_PRESCRIPTION_PATIENT,
            parent_id=rx.id,
            snapshot=patient_copy(document.snapshot_json),
            render_pdf=build_prescription_pdf,
            storage=prescription_document_storage,
            generated_by_service="patient_copy",
        )
    except (DocumentFinalizationError, DocumentIntegrityError, OSError) as exc:
        raise PrescriptionDocumentError("patient copy generation failed") from exc
