"""A-59: the hospital's library of pictures for the patient screen.

Doctors and hospital admins upload; only a doctor approves; only approved pictures are suggested for a diagnosis.
"""
import asyncio
import uuid
from datetime import datetime, timezone
from typing import List, Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile, status
from fastapi.responses import Response
from redis.exceptions import RedisError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.dependencies import require_role
from app.core.rate_limit import hit_rate_limit
from app.db.engine import get_session
from app.models.tenant.patient_picture import PatientPicture
from app.schemas.patient_picture import (
    PatientPictureRead, PictureStatus, PictureSuggestionRead, PictureSuggestionRequest,
)
from app.services import patient_pictures as svc, picture_suggestions
from app.services.appointment_status import actor_id
from app.services.audit_service import record_audit

router = APIRouter()
ROLES = ("doctor", "hospital_admin")


async def _picture(session: AsyncSession, picture_id: uuid.UUID, *, lock: bool = False) -> PatientPicture:
    picture = await session.get(PatientPicture, picture_id, with_for_update=lock)
    if picture is None:
        raise HTTPException(status_code=404, detail="Picture not found")
    return picture


def _audit(session: AsyncSession, current_user: dict, action: str, picture: PatientPicture, old: Optional[str]) -> None:
    record_audit(session, current_user=current_user, action=action, resource_type="patient_picture",
                 resource_id=picture.id, old_value={"status": old} if old else None,
                 new_value={"status": picture.status, "title": picture.title, "icd10_codes": picture.icd10_codes})


@router.get("", response_model=List[PatientPictureRead])
async def list_pictures(
    status_filter: Optional[PictureStatus] = Query(None, alias="status"),
    codes: Optional[List[str]] = Query(None, description="Diagnosis codes: approved matches, best first"),
    session: AsyncSession = Depends(get_session),
    _: dict = Depends(require_role(*ROLES)),
):
    stmt = select(PatientPicture).order_by(PatientPicture.title)
    if codes:
        status_filter = "APPROVED"
    if status_filter:
        stmt = stmt.where(PatientPicture.status == status_filter)
    pictures = (await session.scalars(stmt)).all()
    return svc.match(pictures, codes) if codes else pictures


@router.post("", response_model=PatientPictureRead, status_code=status.HTTP_201_CREATED)
async def upload_picture(
    title: str = Form(min_length=1, max_length=200),
    icd10_codes: str = Form(description="Comma-separated; M17 also covers M17.1"),
    source: str = Form(min_length=1, max_length=300),
    licence: str = Form(min_length=1, max_length=200),
    credit: Optional[str] = Form(None, max_length=300),
    file: UploadFile = File(...),
    session: AsyncSession = Depends(get_session),
    current_user: dict = Depends(require_role(*ROLES)),
):
    try:
        codes = svc.parse_codes(icd10_codes)
        image = await asyncio.to_thread(svc.prepare_image, await file.read(svc.MAX_UPLOAD_BYTES + 1))
    except svc.PictureError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    picture_id = uuid.uuid4()
    picture = PatientPicture(
        id=picture_id, title=title.strip(), icd10_codes=codes, source=source.strip(), licence=licence.strip(),
        credit=(credit or "").strip() or None, storage_key=f"{current_user['tenant_schema']}/{picture_id}.png",
        content_type="image/png", status="PENDING", uploaded_by=actor_id(current_user))
    await asyncio.to_thread(svc.picture_storage.write, picture.storage_key, image)
    session.add(picture)
    _audit(session, current_user, "CREATE", picture, None)
    await session.commit()
    await session.refresh(picture)
    return picture


@router.post("/suggestions", response_model=PictureSuggestionRead, status_code=status.HTTP_202_ACCEPTED)
async def suggest_pictures(payload: PictureSuggestionRequest, session: AsyncSession = Depends(get_session),
                           current_user: dict = Depends(require_role("doctor"))):
    """A-60: ask the hospital's local model which approved pictures fit these notes. The worker does the work."""
    if not picture_suggestions.available():
        raise HTTPException(status_code=409, detail="Suggestions from the notes are not set up on this server")
    notes = payload.notes.strip()[:picture_suggestions.MAX_NOTES_CHARS]
    if not notes:
        raise HTTPException(status_code=422, detail="Write some notes first")
    if not await hit_rate_limit("picture-suggestion", current_user["sub"], limit=10, window_seconds=60):
        raise HTTPException(status_code=429, detail="Too many requests. Wait a minute and try again.")
    try:
        request_id = await picture_suggestions.request_suggestion(
            session, tenant_schema=current_user["tenant_schema"], user_id=current_user["sub"], notes=notes)
    except RedisError as exc:
        raise HTTPException(status_code=503, detail="Suggestions are not available right now") from exc
    await session.commit()
    return {"id": request_id, "status": "pending"}


@router.get("/suggestions/{request_id}", response_model=PictureSuggestionRead)
async def read_picture_suggestions(request_id: uuid.UUID, session: AsyncSession = Depends(get_session),
                                   current_user: dict = Depends(require_role("doctor"))):
    try:
        state = await picture_suggestions.read_suggestion(
            current_user["tenant_schema"], current_user["sub"], request_id)
    except RedisError as exc:
        raise HTTPException(status_code=503, detail="Suggestions are not available right now") from exc
    if state is None:
        raise HTTPException(status_code=404, detail="Suggestion not found")
    ids = [uuid.UUID(i) for i in state["picture_ids"]]
    found = {p.id: p for p in (await session.scalars(select(PatientPicture).where(   # it may have been retired since
        PatientPicture.id.in_(ids), PatientPicture.status == "APPROVED"))).all()} if ids else {}
    return {"id": request_id, "status": state["status"], "pictures": [found[i] for i in ids if i in found]}


@router.post("/{picture_id}/approve", response_model=PatientPictureRead)
async def approve_picture(picture_id: uuid.UUID, session: AsyncSession = Depends(get_session),
                          current_user: dict = Depends(require_role("doctor"))):
    picture = await _picture(session, picture_id, lock=True)
    if picture.status != "PENDING":
        raise HTTPException(status_code=409, detail="Only a picture waiting for approval can be approved")
    picture.status, picture.approved_by = "APPROVED", actor_id(current_user)
    picture.approved_at = datetime.now(timezone.utc)
    _audit(session, current_user, "APPROVE", picture, "PENDING")
    await session.commit()
    await session.refresh(picture)
    return picture


@router.post("/{picture_id}/retire", response_model=PatientPictureRead)
async def retire_picture(picture_id: uuid.UUID, session: AsyncSession = Depends(get_session),
                         current_user: dict = Depends(require_role(*ROLES))):
    """Stop using a picture. To correct one, retire it and upload it again, so it is approved again."""
    picture = await _picture(session, picture_id, lock=True)
    if picture.status == "RETIRED":
        raise HTTPException(status_code=409, detail="This picture is already retired")
    old, picture.status = picture.status, "RETIRED"
    _audit(session, current_user, "RETIRE", picture, old)
    await session.commit()
    await session.refresh(picture)
    return picture


@router.get("/{picture_id}/image")
async def picture_image(picture_id: uuid.UUID, session: AsyncSession = Depends(get_session),
                        _: dict = Depends(require_role(*ROLES))):
    picture = await _picture(session, picture_id)
    try:
        data = await asyncio.to_thread(svc.picture_storage.read, picture.storage_key)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail="The picture file is missing") from exc
    return Response(data, media_type=picture.content_type, headers={
        "Cache-Control": "private, max-age=86400", "X-Content-Type-Options": "nosniff"})
