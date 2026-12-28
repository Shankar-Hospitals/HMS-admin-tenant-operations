"""A-64: specialist opinions. The visit's doctor asks and decides; the specialist reads the visit and signs an opinion.

No route here writes the consultation, the prescription or the visit's status.
"""
from __future__ import annotations

import asyncio
import uuid
from typing import List

from fastapi import APIRouter, Depends, File, Form, HTTPException, Response, UploadFile, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.dependencies import get_facility_id
from app.core.dependencies import require_role
from app.db.engine import get_session
from app.models.tenant.doctor import Doctor
from app.models.tenant.lab_order import LabOrder, LabResult
from app.models.tenant.specialist_opinion import SpecialistOpinion, SpecialistOpinionFile
from app.models.tenant.visit import Visit
from app.schemas.specialist_opinion import (
    OpinionCase, OpinionCreate, OpinionDraft, OpinionFees, OpinionFileRead, OpinionListItem, OpinionRead,
    OpinionReason, OpinionReceptionItem, OpinionSign,
)
from app.services import hospital_settings
from app.services import specialist_opinions as svc
from app.services.appointment_status import actor_id
from app.services.audit_service import record_audit
from app.websocket.manager import ws_manager

router = APIRouter()

DOCTOR = ("doctor",)
MAIN = ("doctor", "hospital_admin")
DESK = ("receptionist", "billing_officer", "hospital_admin")


def _err(exc: svc.OpinionError) -> HTTPException:
    return HTTPException(status_code=exc.status_code, detail=str(exc))


async def _me(session: AsyncSession, current_user: dict) -> Doctor | None:
    """The calling doctor; None for a hospital admin."""
    if current_user.get("role") != "doctor":
        return None
    doctor = await session.scalar(select(Doctor).where(Doctor.user_id == actor_id(current_user),
                                                       Doctor.is_active.is_(True)))
    if doctor is None:
        raise HTTPException(status_code=403, detail="Doctor account is not linked to an active Doctor record")
    return doctor


async def _read(session: AsyncSession, opinion: SpecialistOpinion, *, draft: bool) -> OpinionRead:
    """``draft``: whether this reader may see what the specialist has not signed yet."""
    [item] = await svc.present(session, [opinion], OpinionRead)
    item.files = [OpinionFileRead.model_validate(f) for f in await svc.files(session, opinion.id)]
    if opinion.status != "ANSWERED" and not draft:
        item.findings = item.advice = item.suggested_medicines = None
        item.advise_visit = False
    return item


async def _readable(session: AsyncSession, opinion_id: uuid.UUID, current_user: dict) -> tuple[SpecialistOpinion, Visit, bool]:
    """An opinion the caller may read, its visit, and whether they are the specialist."""
    opinion = await session.get(SpecialistOpinion, opinion_id)
    if opinion is None:
        raise HTTPException(status_code=404, detail="Opinion request not found")
    visit = await session.get(Visit, opinion.visit_id)
    me = await _me(session, current_user)
    if me is None or svc.is_main_doctor(visit, me):
        return opinion, visit, False
    if svc.is_asked(opinion, visit, me) and opinion.status in (*svc.OPEN, "ANSWERED"):
        return opinion, visit, True
    raise HTTPException(status_code=404, detail="Opinion request not found")


async def _change(session: AsyncSession, opinion_id: uuid.UUID, current_user: dict, event: str, change, *,
                  reason: str | None = None, extra: dict | None = None, notify: bool = True) -> SpecialistOpinion:
    """Apply ``change(opinion, visit)`` to the locked rows, audit it (never the clinical text) and refresh screens."""
    try:
        opinion, visit = await svc.locked(session, opinion_id)
        old = {"status": opinion.status, "billing_status": opinion.billing_status}
        result = change(opinion, visit)
        if asyncio.iscoroutine(result):
            await result
    except svc.OpinionError as exc:
        await session.rollback()
        raise _err(exc) from exc
    record_audit(session, current_user=current_user, action="UPDATE", resource_type="specialist_opinion",
                 resource_id=opinion.id, patient_id=opinion.patient_id, visit_id=opinion.visit_id, old_value=old,
                 new_value={"event": event, "status": opinion.status, "billing_status": opinion.billing_status,
                            "to_doctor_id": str(opinion.to_doctor_id or ""), "fee": str(opinion.fee), **(extra or {})},
                 reason=reason)
    await session.commit()
    if notify:
        await _broadcast(current_user, opinion, event)
    return opinion


async def _broadcast(current_user: dict, opinion: SpecialistOpinion, event: str) -> None:
    await ws_manager.broadcast(current_user.get("tenant_schema", "public"), "visit:update",
                               {"event": event, "visit_id": str(opinion.visit_id), "opinion_id": str(opinion.id)})


# ── hospital settings ────────────────────────────────────────────────────────

@router.get("/settings", response_model=OpinionFees)
async def get_opinion_fees(session: AsyncSession = Depends(get_session),
                           _: dict = Depends(require_role("hospital_admin"))):
    return await svc.fees(session)


@router.put("/settings", response_model=OpinionFees)
async def put_opinion_fees(payload: OpinionFees, session: AsyncSession = Depends(get_session),
                           current_user: dict = Depends(require_role("hospital_admin"))):
    old = await hospital_settings.get_setting(session, hospital_settings.OPINION_FEES)
    new = {"review_fee": str(payload.review_fee),
           "visit_fee": None if payload.visit_fee is None else str(payload.visit_fee)}
    await hospital_settings.set_setting(session, hospital_settings.OPINION_FEES, new, updated_by=actor_id(current_user))
    record_audit(session, current_user=current_user, action="UPDATE", resource_type="hospital_setting",
                 resource_id=hospital_settings.OPINION_FEES, old_value={"value": old}, new_value={"value": new})
    await session.commit()
    return await svc.fees(session)


# ── the visit's doctor ───────────────────────────────────────────────────────

@router.post("", response_model=OpinionRead, status_code=status.HTTP_201_CREATED)
async def request_opinion(payload: OpinionCreate, session: AsyncSession = Depends(get_session),
                          current_user: dict = Depends(require_role(*DOCTOR))):
    me = await _me(session, current_user)
    visit = await session.scalar(select(Visit).where(Visit.id == payload.visit_id).with_for_update())
    if visit is None:
        raise HTTPException(status_code=404, detail="Visit not found")
    try:
        opinion = await svc.request(session, visit, me, to_doctor_id=payload.to_doctor_id,
                                    to_department_id=payload.to_department_id, question=payload.question,
                                    urgency=payload.urgency)
    except svc.OpinionError as exc:
        await session.rollback()
        raise _err(exc) from exc
    record_audit(session, current_user=current_user, action="CREATE", resource_type="specialist_opinion",
                 resource_id=opinion.id, patient_id=opinion.patient_id, visit_id=opinion.visit_id,
                 new_value={"to_doctor_id": str(opinion.to_doctor_id or ""),
                            "to_department_id": str(opinion.to_department_id or ""), "urgency": opinion.urgency})
    await session.commit()
    await session.refresh(opinion)
    await _broadcast(current_user, opinion, "opinion_requested")
    return await _read(session, opinion, draft=False)


@router.get("/mine", response_model=List[OpinionListItem])
async def my_requests(session: AsyncSession = Depends(get_session),
                      current_user: dict = Depends(require_role(*DOCTOR))):
    """On the caller's open visits: awaited, declined, or answered and not read yet."""
    me = await _me(session, current_user)
    return await svc.present(session, await svc.awaiting_main_doctor(session, me), OpinionListItem)


@router.get("/incoming", response_model=List[OpinionListItem])
async def incoming_requests(session: AsyncSession = Depends(get_session),
                            current_user: dict = Depends(require_role(*DOCTOR))):
    """Asked of the caller or their department: open (urgent first), then answered in the last 7 days."""
    me = await _me(session, current_user)
    return await svc.present(session, await svc.incoming(session, me), OpinionListItem)


@router.get("/reception", response_model=List[OpinionReceptionItem])
async def reception_opinions(session: AsyncSession = Depends(get_session),
                             _: dict = Depends(require_role(*DESK)),
                             facility_id: uuid.UUID = Depends(get_facility_id)):
    """Fees to bill, refunds due and patients advised to book a visit with the specialist. No clinical text."""
    return await svc.reception_list(session, facility_id)


@router.get("/visit/{visit_id}", response_model=List[OpinionRead])
async def visit_opinions(visit_id: uuid.UUID, session: AsyncSession = Depends(get_session),
                         current_user: dict = Depends(require_role(*MAIN))):
    """For the visit's current doctor and hospital admins. An unsigned draft is never included."""
    visit = await session.get(Visit, visit_id)
    me = await _me(session, current_user)
    if visit is None or (me is not None and not svc.is_main_doctor(visit, me)):
        raise HTTPException(status_code=404, detail="Visit not found")
    return [await _read(session, o, draft=False) for o in await svc.for_visits(session, [visit_id])]


@router.post("/{opinion_id}/files", response_model=OpinionFileRead, status_code=status.HTTP_201_CREATED)
async def attach_opinion_file(opinion_id: uuid.UUID, file: UploadFile = File(...),
                              label: str = Form(..., min_length=1, max_length=120),
                              session: AsyncSession = Depends(get_session),
                              current_user: dict = Depends(require_role(*DOCTOR))):
    """An ECG, X-ray or outside report (PDF, JPEG or PNG, up to 10 MB, 10 per request)."""
    me = await _me(session, current_user)
    data = await file.read(svc.MAX_FILE_BYTES + 1)
    try:
        content_type, ext = await asyncio.to_thread(svc.check_file, data)
        opinion, visit = await svc.locked(session, opinion_id)
        row = await svc.attach_file(session, opinion, visit, me, label=label.strip() or "File",
                                    content_type=content_type, ext=ext, data=data)
    except svc.OpinionError as exc:
        await session.rollback()
        raise _err(exc) from exc
    try:
        await asyncio.to_thread(svc.file_storage.write, row.file_key, data)
    except Exception as exc:
        await session.rollback()
        raise HTTPException(status_code=503, detail="The file could not be stored; try again") from exc
    record_audit(session, current_user=current_user, action="CREATE", resource_type="specialist_opinion_file",
                 resource_id=row.id, patient_id=opinion.patient_id, visit_id=opinion.visit_id,
                 new_value={"opinion_id": str(opinion.id), "content_type": content_type, "size_bytes": len(data)})
    await session.commit()
    await session.refresh(row)
    await _broadcast(current_user, opinion, "opinion_file_added")
    return row


@router.post("/{opinion_id}/cancel", response_model=OpinionRead)
async def cancel_opinion(opinion_id: uuid.UUID, payload: OpinionReason, session: AsyncSession = Depends(get_session),
                         current_user: dict = Depends(require_role(*MAIN))):
    me = await _me(session, current_user)
    opinion = await _change(session, opinion_id, current_user, "opinion_cancelled",
                            lambda o, v: svc.cancel(o, v, me, by=actor_id(current_user), reason=payload.reason),
                            reason=payload.reason)
    return await _read(session, opinion, draft=False)


@router.post("/{opinion_id}/read", response_model=OpinionRead)
async def mark_opinion_read(opinion_id: uuid.UUID, session: AsyncSession = Depends(get_session),
                            current_user: dict = Depends(require_role(*MAIN))):
    me = await _me(session, current_user)
    opinion = await _change(session, opinion_id, current_user, "opinion_read",
                            lambda o, v: svc.mark_read(o, v, me, by=actor_id(current_user)))
    return await _read(session, opinion, draft=False)


# ── the specialist ───────────────────────────────────────────────────────────

@router.get("/{opinion_id}/case", response_model=OpinionCase)
async def opinion_case(opinion_id: uuid.UUID, session: AsyncSession = Depends(get_session),
                       current_user: dict = Depends(require_role(*DOCTOR))):
    """The visit to read, with the question and the caller's own draft."""
    opinion, visit, specialist = await _readable(session, opinion_id, current_user)
    return {"opinion": await _read(session, opinion, draft=specialist), **await svc.case(session, visit)}


@router.get("/{opinion_id}/files/{file_id}")
async def opinion_file(opinion_id: uuid.UUID, file_id: uuid.UUID, session: AsyncSession = Depends(get_session),
                       current_user: dict = Depends(require_role(*MAIN))):
    await _readable(session, opinion_id, current_user)
    row = await session.scalar(select(SpecialistOpinionFile).where(SpecialistOpinionFile.id == file_id,
                                                                   SpecialistOpinionFile.opinion_id == opinion_id))
    if row is None:
        raise HTTPException(status_code=404, detail="File not found")
    try:
        data = await asyncio.to_thread(svc.read_file, row)
    except OSError as exc:
        raise HTTPException(status_code=503, detail="The file could not be read") from exc
    return Response(content=data, media_type=row.content_type,
                    headers={"Content-Disposition": f'inline; filename="{row.id}"', "Cache-Control": "no-store",
                             "X-Content-Type-Options": "nosniff"})


@router.get("/{opinion_id}/lab-reports/{order_id}")
async def opinion_lab_report(opinion_id: uuid.UUID, order_id: uuid.UUID, session: AsyncSession = Depends(get_session),
                             current_user: dict = Depends(require_role(*DOCTOR))):
    """A link to a verified lab report of this visit."""
    from app.api.v1.lab import signed_report_url

    opinion, _visit, _specialist = await _readable(session, opinion_id, current_user)
    url = await session.scalar(select(LabResult.report_url).join(LabOrder, LabOrder.id == LabResult.lab_order_id).where(
        LabOrder.id == order_id, LabOrder.visit_id == opinion.visit_id, LabOrder.status.in_(svc.LAB_VISIBLE)))
    if not url:
        raise HTTPException(status_code=404, detail="No report available for this order")
    return {"url": signed_report_url(url)}


@router.post("/{opinion_id}/see-patient", response_model=OpinionRead)
async def see_patient(opinion_id: uuid.UUID, session: AsyncSession = Depends(get_session),
                      current_user: dict = Depends(require_role(*DOCTOR))):
    me = await _me(session, current_user)
    opinion = await _change(session, opinion_id, current_user, "opinion_see_patient",
                            lambda o, v: svc.see_patient(session, o, v, me, current_user.get("timezone")))
    return await _read(session, opinion, draft=True)


@router.post("/{opinion_id}/reports-only", response_model=OpinionRead)
async def answer_from_reports(opinion_id: uuid.UUID, session: AsyncSession = Depends(get_session),
                              current_user: dict = Depends(require_role(*DOCTOR))):
    me = await _me(session, current_user)
    opinion = await _change(session, opinion_id, current_user, "opinion_reports_only",
                            lambda o, v: svc.reports_only(o, v, me))
    return await _read(session, opinion, draft=True)


@router.post("/{opinion_id}/call-in", response_model=OpinionRead)
async def call_patient_in(opinion_id: uuid.UUID, session: AsyncSession = Depends(get_session),
                          current_user: dict = Depends(require_role(*DOCTOR))):
    me = await _me(session, current_user)
    opinion = await _change(session, opinion_id, current_user, "opinion_called_in", lambda o, v: svc.call_in(o, v, me))
    return await _read(session, opinion, draft=True)


@router.put("/{opinion_id}/draft", response_model=OpinionRead)
async def save_opinion_draft(opinion_id: uuid.UUID, payload: OpinionDraft, session: AsyncSession = Depends(get_session),
                             current_user: dict = Depends(require_role(*DOCTOR))):
    me = await _me(session, current_user)
    opinion = await _change(session, opinion_id, current_user, "opinion_draft_saved",
                            lambda o, v: svc.save_draft(o, v, me, payload.model_dump()), notify=False)
    return await _read(session, opinion, draft=True)


@router.post("/{opinion_id}/sign", response_model=OpinionRead)
async def sign_opinion(opinion_id: uuid.UUID, payload: OpinionSign, session: AsyncSession = Depends(get_session),
                       current_user: dict = Depends(require_role(*DOCTOR))):
    """Final: sends the opinion to the visit's doctor. It cannot be changed afterwards."""
    me = await _me(session, current_user)
    opinion = await _change(session, opinion_id, current_user, "opinion_answered",
                            lambda o, v: svc.sign(session, o, v, me, payload.model_dump()))
    return await _read(session, opinion, draft=True)


@router.post("/{opinion_id}/decline", response_model=OpinionRead)
async def decline_opinion(opinion_id: uuid.UUID, payload: OpinionReason, session: AsyncSession = Depends(get_session),
                          current_user: dict = Depends(require_role(*DOCTOR))):
    me = await _me(session, current_user)
    opinion = await _change(session, opinion_id, current_user, "opinion_declined",
                            lambda o, v: svc.decline(o, v, me, reason=payload.reason), reason=payload.reason)
    return await _read(session, opinion, draft=False)


# ── reception ────────────────────────────────────────────────────────────────

async def _desk_item(session: AsyncSession, opinion: SpecialistOpinion) -> dict:
    n = (await svc.names(session, [opinion]))[opinion.id]
    return {"id": opinion.id, "visit_id": opinion.visit_id, "kind": "to_bill", "patient_name": n["patient_name"],
            "uhid": n["uhid"], "doctor_name": n["to_doctor_name"], "department_name": n["to_department_name"],
            "urgency": opinion.urgency, "status": opinion.status, "fee": opinion.fee, "token_no": opinion.token_no}


async def _desk_facility(session: AsyncSession, opinion_id: uuid.UUID, facility_id: uuid.UUID) -> None:
    if await session.scalar(select(SpecialistOpinion.id).join(Visit, Visit.id == SpecialistOpinion.visit_id).where(
            SpecialistOpinion.id == opinion_id, Visit.facility_id == facility_id)) is None:
        raise HTTPException(status_code=404, detail="Opinion request not found")


@router.post("/{opinion_id}/bill", response_model=OpinionReceptionItem)
async def bill_opinion(opinion_id: uuid.UUID, session: AsyncSession = Depends(get_session),
                       current_user: dict = Depends(require_role(*DESK)),
                       facility_id: uuid.UUID = Depends(get_facility_id)):
    """The patient agrees: the fee goes on the visit bill, and a patient to be seen gets the token."""
    await _desk_facility(session, opinion_id, facility_id)
    opinion = await _change(session, opinion_id, current_user, "opinion_billed",
                            lambda o, v: svc.bill(session, o, v, by=actor_id(current_user),
                                                  tenant_timezone=current_user.get("timezone")))
    return await _desk_item(session, opinion)


@router.post("/{opinion_id}/patient-declines", response_model=OpinionReceptionItem)
async def patient_declines(opinion_id: uuid.UUID, payload: OpinionReason, session: AsyncSession = Depends(get_session),
                           current_user: dict = Depends(require_role(*DESK)),
                           facility_id: uuid.UUID = Depends(get_facility_id)):
    """The patient does not want to be seen: nothing is charged and the specialist answers from the reports."""
    await _desk_facility(session, opinion_id, facility_id)
    opinion = await _change(session, opinion_id, current_user, "opinion_patient_declined",
                            lambda o, v: svc.patient_declines(o, reason=payload.reason), reason=payload.reason)
    return await _desk_item(session, opinion)
