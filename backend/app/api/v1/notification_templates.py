"""Notification template registry admin API (A-05).

``/api/v1/notification-templates`` — hospital admins map each template key, channel and
vendor (MSG91, Twilio) to the vendor's approved template. Templates are deactivated rather
than deleted, so sent notifications keep their reference. ``GET .../keys`` lists the keys HMS
sends and the variables each needs (A-05b).
"""
from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.dependencies import require_role
from app.db.engine import get_session
from app.models.tenant.notification import NotificationTemplate
from app.schemas.notification import (
    NotificationTemplateCreate,
    NotificationTemplateRead,
    NotificationTemplateUpdate,
    TemplateKeyRead,
)
from app.services.notifications import TEMPLATE_KEYS, TemplateKey
from app.services.audit_service import record_audit

router = APIRouter()
require_template_admin = require_role("hospital_admin")
# HMS-R047: not listed as a variable, because a template does not have to use it.
_MAY_LINK = {TemplateKey.APPT_CONFIRMED, TemplateKey.APPT_RESCHEDULED, TemplateKey.APPT_REMINDER, TemplateKey.DOCTOR_UNAVAILABLE}
_LINK_NOTE = "; may also use appointment_link, where the patient moves or cancels it"

_FIELDS = ("language", "provider", "provider_template_ref", "dlt_template_id", "variables", "buttons",
           "has_document", "is_active")
_LEGACY = ("msg91_template_id", "whatsapp_template_name")


def _snapshot(t: NotificationTemplate) -> dict:
    return {"template_key": t.template_key, "channel": t.channel, **{f: getattr(t, f) for f in _FIELDS}}


async def _exists(session: AsyncSession, key: str, channel: str, language: str, provider: str,
                  exclude: uuid.UUID | None = None) -> bool:
    query = select(NotificationTemplate.id).where(
        NotificationTemplate.template_key == key,
        NotificationTemplate.channel == channel,
        NotificationTemplate.language == language,
        NotificationTemplate.provider == provider,
    )
    if exclude is not None:
        query = query.where(NotificationTemplate.id != exclude)
    return (await session.scalar(query)) is not None


@router.get("/keys", response_model=list[TemplateKeyRead])
async def list_template_keys(current_user: dict = Depends(require_template_admin)):
    """The template keys HMS sends and the variables a registered template must list."""
    return [TemplateKeyRead(template_key=str(key), description=description + (_LINK_NOTE if key in _MAY_LINK else ""), variables=list(variables),
                            channels=list(channels))
            for key, (description, variables, channels) in TEMPLATE_KEYS.items()]


@router.get("", response_model=list[NotificationTemplateRead])
async def list_templates(
    session: AsyncSession = Depends(get_session),
    current_user: dict = Depends(require_template_admin),
):
    rows = await session.execute(select(NotificationTemplate).order_by(
        NotificationTemplate.template_key, NotificationTemplate.channel, NotificationTemplate.language,
        NotificationTemplate.provider))
    return list(rows.scalars().all())


@router.post("", response_model=NotificationTemplateRead, status_code=status.HTTP_201_CREATED)
async def create_template(
    payload: NotificationTemplateCreate,
    session: AsyncSession = Depends(get_session),
    current_user: dict = Depends(require_template_admin),
):
    if await _exists(session, payload.template_key, payload.channel, payload.language, payload.provider):
        raise HTTPException(status_code=409,
                            detail="A template for this key, channel, language and vendor already exists")
    template = NotificationTemplate(id=uuid.uuid4(), **payload.row_values())
    session.add(template)
    await session.flush()
    record_audit(session, current_user=current_user, action="CREATE", resource_type="notification_template",
                 resource_id=template.id, new_value=_snapshot(template))
    await session.commit()
    await session.refresh(template)
    return template


@router.patch("/{template_id}", response_model=NotificationTemplateRead)
async def update_template(
    template_id: uuid.UUID,
    payload: NotificationTemplateUpdate,
    session: AsyncSession = Depends(get_session),
    current_user: dict = Depends(require_template_admin),
):
    template = await session.get(NotificationTemplate, template_id)
    if template is None:
        raise HTTPException(status_code=404, detail="Template not found")
    before = _snapshot(template)
    changes = payload.model_dump(exclude_unset=True)
    base = dict(before)
    if any(changes.get(name) for name in _LEGACY):      # the MSG91 field replaces the ref
        base.pop("provider_template_ref", None)
    merged = {**base, **changes}
    try:
        checked = NotificationTemplateCreate(**merged)
    except ValidationError as exc:
        raise HTTPException(status_code=422, detail=exc.errors(include_url=False, include_context=False)) from None
    if await _exists(session, checked.template_key, checked.channel, checked.language, checked.provider,
                     exclude=template.id):
        raise HTTPException(status_code=409,
                            detail="A template for this key, channel, language and vendor already exists")
    for field in _FIELDS:
        setattr(template, field, getattr(checked, field))
    record_audit(session, current_user=current_user, action="UPDATE", resource_type="notification_template",
                 resource_id=template.id, old_value=before, new_value=_snapshot(template))
    await session.commit()
    await session.refresh(template)
    return template
