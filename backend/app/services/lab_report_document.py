"""HMS-R050: the hospital's own lab report (PDF) of verified results, its versions, and the sample label.

A report is made when it is first opened and never changed. A correction (``lab_corrections``) makes the next version and
keeps the earlier one. Callers have checked that the user may see the order.
"""
from __future__ import annotations

import asyncio
import io
import logging
import uuid
from datetime import datetime
from pathlib import PurePosixPath
from typing import Optional

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.lab_report_pdf_service import build_lab_report_pdf
from app.core.uploads import get_uploads_dir
from app.models.public.user import Tenant, User
from app.models.tenant.doctor import Doctor
from app.models.tenant.document import DOCUMENT_TYPE_LAB_REPORT, DocumentVersion
from app.models.tenant.lab_critical_alert import LabCriticalAlert
from app.models.tenant.lab_order import LabOrder, LabResult
from app.models.tenant.lab_result_correction import LabResultCorrection
from app.models.tenant.notification import NotificationTemplate
from app.models.tenant.patient import Patient
from app.models.tenant.visit import Visit
from app.services import document_service, lab_samples, patient_labels
from app.services.doctor_availability_service import tenant_timezone
from app.services.lab_critical import result_key
from app.services.notifications import TemplateKey, hospital_context, send_notification
from app.services.prescription_document import prescription_document_storage as storage

logger = logging.getLogger(__name__)
REPORTABLE = ("verified", "completed")
_FAILED = (document_service.DocumentFinalizationError, document_service.DocumentIntegrityError, OSError)


def test_name(test: dict) -> str:
    return test.get("test_name") or test.get("test") or "Lab test"


def _logo(url: Optional[str]) -> Optional[bytes]:
    """The hospital's logo as a PNG. A missing or damaged logo never stops a report."""
    if not url:
        return None
    try:
        from PIL import Image

        out = io.BytesIO()
        with Image.open(get_uploads_dir() / "tenant-logos" / PurePosixPath(url.split("?")[0]).name) as image:
            image.convert("RGBA").save(out, "PNG")
        return out.getvalue()
    except (OSError, ValueError):
        logger.warning("the hospital logo could not be read for a lab report")
        return None


async def _snapshot(session: AsyncSession, order: LabOrder, result: LabResult, tenant: Optional[Tenant], schema: str) -> dict:
    _, zone = await tenant_timezone(session, schema)
    visit = await session.get(Visit, order.visit_id)
    patient = await session.get(Patient, visit.patient_id)
    doctor = await session.get(Doctor, visit.doctor_id) if visit.doctor_id else None
    people = dict((await session.execute(select(User.id, User.full_name).where(
        User.id.in_([i for i in (result.reported_by_user_id, result.verified_by_user_id) if i])))).all())
    samples = [s for s in (await lab_samples.of_orders(session, [order.id])).get(order.id, []) if s.rejected_at is None]
    correction = None
    if result.revision > 1:
        correction = await session.scalar(select(LabResultCorrection).where(
            LabResultCorrection.lab_order_id == order.id, LabResultCorrection.verified_at.is_not(None))
            .order_by(LabResultCorrection.verified_at.desc()).limit(1))
    earlier = ((correction.before or {}).get("results") or {}) if correction else {}
    values, flags = result.results or {}, result.flags or {}

    def local(at: Optional[datetime]) -> Optional[str]:
        return at.astimezone(zone).isoformat() if at else None

    tests, seen = [], set()
    for test in order.tests or []:
        key = result_key(test)
        seen.add(key)
        tests.append({"name": test_name(test), "value": values.get(key), "unit": test.get("unit"),
                      "reference_range": test.get("reference_range"), "flag": flags.get(key), "earlier": earlier.get(key)})
    tests += [{"name": key, "value": value, "flag": flags.get(key), "earlier": earlier.get(key)}
              for key, value in values.items() if key not in seen]
    day = (result.verified_at or result.reported_at).astimezone(zone).date()
    return {
        "hospital": tenant.hospital_name if tenant else None, "phone": tenant.contact_phone if tenant else None,
        "patient": {"name": f"{patient.first_name} {patient.last_name}".strip(), "uhid": patient.uhid,
                    "age": patient_labels.age_text(patient, day), "gender": patient.gender},
        "doctor": doctor.full_name if doctor else None,
        "report": {
            "order_id": str(order.id), "revision": result.revision, "sample": samples[-1].label if samples else None,
            "ordered_at": local(order.ordered_at), "collected_at": local(order.sample_collected_at),
            "verified_at": local(result.verified_at), "notes": result.notes,
            "reported_by": people.get(result.reported_by_user_id), "verified_by": people.get(result.verified_by_user_id),
            "correction": {"reason": correction.reason, "at": local(correction.verified_at)} if correction else None,
        },
        "tests": tests,
    }


async def ensure(session: AsyncSession, order: LabOrder, current_user: dict | None, schema: str) -> DocumentVersion:
    """The report of the (locked) order's present results; made once. Never commits."""
    if order.status not in REPORTABLE:
        raise HTTPException(status_code=409, detail="The report can be printed after the results are verified")
    result = await session.scalar(select(LabResult).where(LabResult.lab_order_id == order.id))
    if result is None or not result.results:
        raise HTTPException(status_code=404, detail="No values were typed for this order. Open the report file instead")
    existing = await document_service.get_current_version(session, DOCUMENT_TYPE_LAB_REPORT, order.id)
    if existing and existing.snapshot_json["report"]["revision"] == result.revision:
        return existing
    tenant = await session.scalar(select(Tenant).where(Tenant.schema_name == schema))
    snapshot = await _snapshot(session, order, result, tenant, schema)
    logo = await asyncio.to_thread(_logo, tenant.logo_url if tenant else None)
    try:
        return await document_service.finalize_document(
            session, document_type=DOCUMENT_TYPE_LAB_REPORT, parent_id=order.id, snapshot=snapshot,
            render_pdf=lambda s: build_lab_report_pdf(s, logo), storage=storage,
            generated_by_user_id=uuid.UUID(current_user["sub"]) if current_user else None,
            generated_by_service=None if current_user else "lab_report_message")
    except _FAILED as exc:
        raise HTTPException(status_code=503, detail="The report could not be made. Try again.") from exc


async def read(document: DocumentVersion) -> bytes:
    try:
        return await asyncio.to_thread(document_service.read_document_bytes, storage, document)
    except _FAILED as exc:
        raise HTTPException(status_code=503, detail="The report could not be read") from exc


async def versions(session: AsyncSession, order_id: uuid.UUID) -> list[DocumentVersion]:
    return await document_service.list_versions(session, DOCUMENT_TYPE_LAB_REPORT, order_id)


async def label(session: AsyncSession, order: LabOrder, schema: str) -> dict:
    """What is printed on the tube of the order's present sample."""
    samples = [s for s in (await lab_samples.of_orders(session, [order.id])).get(order.id, []) if s.rejected_at is None]
    if not samples:
        raise HTTPException(status_code=409, detail="There is no sample to label yet. Record the sample first")
    _, zone = await tenant_timezone(session, schema)
    visit = await session.get(Visit, order.visit_id)
    patient = await session.get(Patient, visit.patient_id)
    age = patient_labels.age_text(patient, (samples[-1].collected_at or order.ordered_at).astimezone(zone).date())
    return {
        "sample": samples[-1].label, "name": f"{patient.first_name} {patient.last_name}".strip(),
        "who": "  ".join(p for p in (patient.uhid, age, (patient.gender or "").capitalize()) if p),
        "collected_at": samples[-1].collected_at.astimezone(zone).isoformat() if samples[-1].collected_at else None,
        "tests": ", ".join(t.get("test_code") or test_name(t) for t in order.tests or []),
    }


async def send(session: AsyncSession, order: LabOrder, current_user: dict, schema: str) -> DocumentVersion:
    """Queue the message with the link to the (locked) order's report."""
    document = await ensure(session, order, current_user, schema)
    if await session.scalar(select(LabResultCorrection.id).where(
            LabResultCorrection.lab_order_id == order.id, LabResultCorrection.verified_at.is_(None),
            LabResultCorrection.withdrawn_at.is_(None))):
        raise HTTPException(status_code=409, detail="A correction is waiting to be verified. Send the report after that")
    if await session.scalar(select(LabCriticalAlert.id).where(
            LabCriticalAlert.lab_order_id == order.id, LabCriticalAlert.acknowledged_at.is_(None))):
        raise HTTPException(status_code=409, detail="A doctor must see the critical result first. Then the report can be sent")
    visit = await session.get(Visit, order.visit_id)
    patient = await session.get(Patient, visit.patient_id)
    if not (patient.phone or "").strip():
        raise HTTPException(status_code=409, detail="The patient has no phone number")
    if not await session.scalar(select(NotificationTemplate.id).where(
            NotificationTemplate.template_key == TemplateKey.LAB_REPORT_READY, NotificationTemplate.is_active.is_(True)).limit(1)):
        raise HTTPException(status_code=409, detail="No message text for lab reports is registered yet. Ask the hospital admin")
    hospital, _ = await hospital_context(session, schema)
    send_notification(session, patient, TemplateKey.LAB_REPORT_READY, {
        "patient_name": patient.first_name, "hospital_name": hospital,
    }, attachment={"type": "lab_report", "lab_order_id": str(order.id)})
    return document
