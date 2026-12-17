"""A-51: the hospital's second language and its translated display strings."""
from __future__ import annotations

import uuid
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.dependencies import require_role
from app.db.engine import get_session
from app.models.tenant.translation import DisplayTranslation
from app.schemas.translation import (
    LanguageSettings, LanguageSettingsUpdate, TranslationCatalogue, TranslationRead, TranslationUpsert,
)
from app.services import translations as svc
from app.services.appointment_status import actor_id
from app.services.audit_service import record_audit

router = APIRouter()

READ_ROLES = ("receptionist", "nurse", "doctor", "pharmacist", "billing_officer", "hospital_admin")


def _supported() -> list[dict]:
    return [{"code": code, "name": name, "native_name": native}
            for code, (name, native, _font) in svc.SUPPORTED_LANGUAGES.items()]


@router.get("/settings", response_model=LanguageSettings)
async def get_language_settings(session: AsyncSession = Depends(get_session),
                                current_user: dict = Depends(require_role(*READ_ROLES))):
    return {"second_language": await svc.second_language(session), "supported": _supported()}


@router.put("/settings", response_model=LanguageSettings)
async def put_language_settings(payload: LanguageSettingsUpdate, session: AsyncSession = Depends(get_session),
                                current_user: dict = Depends(require_role("hospital_admin"))):
    old = await svc.second_language(session)
    try:
        code = await svc.set_second_language(session, payload.second_language, updated_by=actor_id(current_user))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    record_audit(session, current_user=current_user, action="UPDATE", resource_type="hospital_setting",
                 resource_id=svc.SECOND_LANGUAGE, old_value={"value": old}, new_value={"value": code})
    await session.commit()
    return {"second_language": code, "supported": _supported()}


@router.get("", response_model=TranslationCatalogue)
async def list_translations(language: Optional[str] = None, session: AsyncSession = Depends(get_session),
                            current_user: dict = Depends(require_role("doctor", "pharmacist", "hospital_admin"))):
    """The standard keys, the hospital's translations and which standard keys are still missing."""
    try:
        code = svc.normalise_language(language) if language else await svc.second_language(session)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if code is None:
        raise HTTPException(status_code=409, detail="Choose the hospital's second language first")
    rows = list((await session.execute(select(DisplayTranslation).where(DisplayTranslation.language == code)
                                       .order_by(DisplayTranslation.kind, DisplayTranslation.source_key)))
                .scalars().all())
    have = {(r.kind, r.source_key) for r in rows}
    standard = [{"kind": kind, "source_key": key, "description": text}
                for kind, keys in svc.STANDARD_KEYS.items() for key, text in keys]
    missing: dict[str, list[str]] = {}
    for item in standard:
        if (item["kind"], item["source_key"]) not in have:
            missing.setdefault(item["kind"], []).append(item["source_key"])
    return {"language": code, "standard_keys": standard, "translations": rows, "missing": missing}


@router.put("", response_model=TranslationRead)
async def upsert_translation(payload: TranslationUpsert, session: AsyncSession = Depends(get_session),
                             current_user: dict = Depends(require_role("hospital_admin"))):
    try:
        row = await svc.upsert_translation(session, language=payload.language, kind=payload.kind,
                                           source_key=payload.source_key, text=payload.text,
                                           updated_by=actor_id(current_user))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    record_audit(session, current_user=current_user, action="UPSERT", resource_type="display_translation",
                 resource_id=row.id, new_value={"language": row.language, "kind": row.kind,
                                                "source_key": row.source_key, "text": row.text})
    await session.commit()
    await session.refresh(row)
    return row


@router.delete("/{translation_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_translation(translation_id: uuid.UUID, session: AsyncSession = Depends(get_session),
                             current_user: dict = Depends(require_role("hospital_admin"))):
    row = await session.get(DisplayTranslation, translation_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Translation not found")
    record_audit(session, current_user=current_user, action="DELETE", resource_type="display_translation",
                 resource_id=row.id, old_value={"language": row.language, "kind": row.kind,
                                                "source_key": row.source_key, "text": row.text})
    await session.delete(row)
    await session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
