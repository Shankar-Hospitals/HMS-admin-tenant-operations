"""HMS-R002: a prescription is locked once the consultation is completed.

Until then the doctor edits it freely. Completion stores the first version. After that only an amendment with a
reason changes it: the new content becomes the next version and earlier versions stay unchanged.

Medicines cannot be amended while the pharmacy is working on the order or after it has handed medicine out,
because the paper, the stock and the prescription would no longer agree.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.tenant.consultation import Consultation
from app.models.tenant.pharmacy_dispense import PharmacyDispense
from app.models.tenant.pharmacy_queue import PharmacyQueue
from app.models.tenant.prescription import Prescription, PrescriptionItem, PrescriptionVersion
from app.models.tenant.visit import Visit, VisitStatus
from app.services import consultation_versions

LOCKED_VISIT_STATUSES = frozenset({VisitStatus.CONSULTATION_COMPLETED, VisitStatus.CLOSED})
LEGACY_REASON = "Recorded at first amendment (completed before version history)"
_GIVEN_OUT = ("CONFIRMED", "PARTIALLY_FULFILLED", "OUTSIDE_FULFILLED")


def is_locked(visit: Visit) -> bool:
    return VisitStatus.normalize(visit.status) in LOCKED_VISIT_STATUSES


def refuse_if_locked(visit: Visit) -> None:
    status = VisitStatus.normalize(visit.status)
    if status == VisitStatus.CANCELLED:
        raise HTTPException(status_code=409, detail="This visit was cancelled")
    if status in LOCKED_VISIT_STATUSES:
        raise HTTPException(status_code=409, detail=(
            "The consultation is completed, so the prescription is locked. Amend it with a reason instead."))


async def _store(session: AsyncSession, prescription: Prescription, current_user: dict | None,
                 reason: str | None) -> PrescriptionVersion:
    try:
        author = uuid.UUID(str((current_user or {}).get("sub")))
    except (TypeError, ValueError):
        author = None
    version = PrescriptionVersion(
        id=uuid.uuid4(), prescription_id=prescription.id, version=prescription.version,
        snapshot={"medicines": prescription.medicines or [], "instructions": prescription.instructions},
        reason=reason, created_by=author, created_by_role=(current_user or {}).get("role"))
    session.add(version)
    await session.flush()
    return version


async def _has_version(session: AsyncSession, prescription_id: uuid.UUID) -> bool:
    return bool(await session.scalar(select(func.count()).select_from(PrescriptionVersion)
                                     .where(PrescriptionVersion.prescription_id == prescription_id)))


async def record_completion(session: AsyncSession, prescription: Prescription, current_user: dict | None) -> None:
    """Keep the prescription as it stood when the consultation was completed. No-op when already stored."""
    if not await _has_version(session, prescription.id):
        await _store(session, prescription, current_user, None)


async def _open_pharmacy_order(session: AsyncSession, prescription: Prescription) -> PharmacyQueue | None:
    """Lock the pharmacy order, if any, and refuse while its medicines may not change."""
    # start_pharmacy_dispense takes the same lock, so a dispense cannot begin on the old medicines meanwhile.
    queue = await session.scalar(select(PharmacyQueue).where(PharmacyQueue.prescription_id == prescription.id)
                                 .with_for_update())
    statuses = (await session.scalars(select(PharmacyDispense.status).where(
        PharmacyDispense.prescription_id == prescription.id,
        PharmacyDispense.status.not_in(("CANCELLED", "EXPIRED"))))).all()
    if any(status in _GIVEN_OUT for status in statuses) or (
            queue and queue.status in ("dispensed", "partially_dispensed")):
        raise HTTPException(status_code=409, detail=(
            "The pharmacy has already completed this order, so its medicines cannot be changed. "
            "Record the advice in the notes, or see the patient in a new visit."))
    if statuses:
        raise HTTPException(status_code=409, detail=(
            "The pharmacy has started this order. Ask the pharmacy to cancel it, then amend the medicines."))
    return queue


async def amend(session: AsyncSession, prescription: Prescription, *, medicines: list[dict] | None,
                items: list[PrescriptionItem] | None, instructions: str | None, reason: str | None,
                current_user: dict) -> PrescriptionVersion:
    """Apply an amendment to a locked prescription whose row the caller holds. ``medicines=None`` leaves them."""
    reason = (reason or "").strip()
    if len(reason) < 3:
        raise HTTPException(status_code=422, detail="An amendment needs a reason")
    if not await _has_version(session, prescription.id):
        await _store(session, prescription, None, LEGACY_REASON)

    if medicines is not None:
        queue = await _open_pharmacy_order(session, prescription)
        now = datetime.now(timezone.utc)
        for item in list(prescription.items):
            item.superseded_at = now
        for item in items or []:
            item.prescription_id = prescription.id
            session.add(item)
        prescription.medicines = medicines
        await session.flush()
        await session.refresh(prescription, attribute_names=["items"])
        if queue is not None:
            if not medicines:
                queue.status, queue.notes = "cancelled", "All medicines were removed by an amendment"
            elif queue.status in ("cancelled", "out_of_stock"):
                queue.status, queue.notes = "pending", "Reopened: the doctor amended the prescription"
    if instructions is not None:
        prescription.instructions = instructions
    prescription.version = (prescription.version or 1) + 1
    version = await _store(session, prescription, current_user, reason)

    consultation = await session.scalar(select(Consultation).where(Consultation.visit_id == prescription.visit_id))
    if consultation is not None:
        await consultation_versions.refresh_document_snapshot(session, consultation)
    return version


async def list_versions(session: AsyncSession, prescription_id: uuid.UUID) -> list[PrescriptionVersion]:
    return list((await session.scalars(select(PrescriptionVersion)
                                       .where(PrescriptionVersion.prescription_id == prescription_id)
                                       .order_by(PrescriptionVersion.version))).all())
