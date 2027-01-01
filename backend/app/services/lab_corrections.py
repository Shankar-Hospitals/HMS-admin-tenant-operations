"""HMS-R050: correcting lab results after they were verified.

Someone enters the right values with a reason; the verified report stays valid until the correction is verified, by
another person where the hospital asks for one. Then the results change, the earlier ones stay in the correction and in the
earlier version of the report, and a critical value alerts the doctor again. Callers hold the order's row lock.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Iterable

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.tenant.lab_critical_alert import LabCriticalAlert
from app.models.tenant.lab_order import LabOrder, LabResult
from app.models.tenant.lab_result_correction import LabResultCorrection
from app.models.tenant.patient import Patient
from app.models.tenant.visit import Visit
from app.services import lab_critical, lab_report_document, lab_samples
from app.services.audit_service import record_audit

OPEN = (LabResultCorrection.verified_at.is_(None), LabResultCorrection.withdrawn_at.is_(None))


async def of_orders(session: AsyncSession, order_ids: Iterable[uuid.UUID]) -> dict[uuid.UUID, list[LabResultCorrection]]:
    """Corrections of each order that were verified or still wait, first to last."""
    found: dict[uuid.UUID, list[LabResultCorrection]] = {}
    for row in (await session.scalars(select(LabResultCorrection).where(
            LabResultCorrection.lab_order_id.in_(list(order_ids)), LabResultCorrection.withdrawn_at.is_(None))
            .order_by(LabResultCorrection.entered_at))).all():
        found.setdefault(row.lab_order_id, []).append(row)
    return found


async def _result(session: AsyncSession, order: LabOrder) -> LabResult:
    if order.status not in lab_report_document.REPORTABLE:
        raise HTTPException(status_code=409, detail="Only verified results are corrected")
    return await session.scalar(select(LabResult).where(LabResult.lab_order_id == order.id))


async def _open(session: AsyncSession, order: LabOrder) -> LabResultCorrection:
    row = await session.scalar(select(LabResultCorrection).where(LabResultCorrection.lab_order_id == order.id, *OPEN))
    if row is None:
        raise HTTPException(status_code=409, detail="No correction is waiting. Load the list again")
    return row


async def enter(session: AsyncSession, order: LabOrder, *, results: dict, notes: str | None, marked: dict | None, reason: str,
                current_user: dict) -> LabResultCorrection:
    """Record the corrected values. Nothing changes for the doctor until they are verified."""
    result = await _result(session, order)
    if await session.scalar(select(LabResultCorrection.id).where(LabResultCorrection.lab_order_id == order.id, *OPEN)):
        raise HTTPException(status_code=409, detail="A correction is already waiting. Verify or withdraw it first")
    row = LabResultCorrection(id=uuid.uuid4(), lab_order_id=order.id, results=results, notes=notes, reason=reason,
                              marked_critical={k: True for k, v in (marked or {}).items() if v} or None,
                              entered_by_user_id=uuid.UUID(current_user["sub"]), entered_at=datetime.now(timezone.utc))
    session.add(row)
    record_audit(session, current_user=current_user, action="CREATE", resource_type="lab_result_correction", resource_id=row.id,
                 visit_id=order.visit_id, old_value={"results": result.results, "notes": result.notes},
                 new_value={"results": results, "notes": notes}, reason=reason)
    return row


async def withdraw(session: AsyncSession, order: LabOrder, *, current_user: dict) -> LabResultCorrection:
    row = await _open(session, order)
    row.withdrawn_at, row.withdrawn_by_user_id = datetime.now(timezone.utc), uuid.UUID(current_user["sub"])
    record_audit(session, current_user=current_user, action="CANCEL", resource_type="lab_result_correction", resource_id=row.id,
                 visit_id=order.visit_id, new_value={"withdrawn": True})
    return row


async def verify(session: AsyncSession, order: LabOrder, *, confirmed: bool, current_user: dict, schema: str) -> bool:
    """Put the waiting correction in force. Returns whether a doctor is alerted. 409 while a critical value is unconfirmed."""
    result, row = await _result(session, order), await _open(session, order)
    await lab_samples.require_second_person(session, row, current_user)
    patient = await session.get(Patient, (await session.get(Visit, order.visit_id)).patient_id)
    if result.results:
        await lab_report_document.ensure(session, order, current_user, schema)      # the earlier version, if nobody opened it
    before = {"results": result.results, "notes": result.notes, "flags": result.flags,
              "reported_by": str(result.reported_by_user_id), "reported_at": result.reported_at.isoformat(),
              "verified_by": str(result.verified_by_user_id), "verified_at": result.verified_at.isoformat() if result.verified_at else None}
    alert = await session.scalar(select(LabCriticalAlert).where(LabCriticalAlert.lab_order_id == order.id).with_for_update())

    result.results, result.notes = row.results, row.notes
    lab_critical.store_flags(result, await lab_critical.assess(session, order, row.results, row.marked_critical, patient))
    alerted = await lab_critical.alert_after_correction(session, order, result, alert, before, reason=row.reason,
                                                        confirmed=confirmed, current_user=current_user)
    now = datetime.now(timezone.utc)
    result.reported_by_user_id, result.reported_at = row.entered_by_user_id, row.entered_at
    result.verified_by_user_id, result.verified_at = uuid.UUID(current_user["sub"]), now
    result.revision, result.corrected_at = result.revision + 1, now
    row.before, row.verified_at, row.verified_by_user_id = before, now, result.verified_by_user_id
    record_audit(session, current_user=current_user, action="UPDATE", resource_type="lab_result", resource_id=result.id,
                 visit_id=order.visit_id, old_value=before, reason=row.reason,
                 new_value={"results": result.results, "notes": result.notes, "flags": result.flags, "version": result.revision})
    await session.flush()
    if result.results:
        await lab_report_document.ensure(session, order, current_user, schema)
    return alerted
