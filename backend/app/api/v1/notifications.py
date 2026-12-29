"""Patient messages that did not go out (HMS-R023), for the hospital admin.

``/api/v1/notifications/summary``: how many messages were requested per day and what became of them.
``/api/v1/notifications/failed``: the failed ones, newest first, with the reason.

A message not sent because the patient did not agree to messages is counted apart: it is not a fault.
"""
from __future__ import annotations

import uuid
from datetime import date, datetime, timedelta, timezone
from typing import Optional

from fastapi import APIRouter, Depends, Query, Response
from pydantic import BaseModel
from sqlalchemy import and_, case, false, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.dependencies import require_role
from app.db.engine import get_session, tenant_schema_var
from app.models.tenant.notification import Notification, NotificationStatus
from app.models.tenant.patient import Patient
from app.services import worklist
from app.services.doctor_availability_service import tenant_timezone
from app.services.notification_delivery import CONSENT_SKIPPED
from app.services.notifications import TEMPLATE_KEYS

router = APIRouter()
require_admin = require_role("hospital_admin")

STUCK_AFTER = timedelta(minutes=15)   # the worker picks a message up within seconds

_FAILED = Notification.status == NotificationStatus.FAILED.value
_NO_CONSENT = and_(_FAILED, func.coalesce(Notification.error, "") == CONSENT_SKIPPED)
_FAULT = and_(_FAILED, func.coalesce(Notification.error, "") != CONSENT_SKIPPED)


class MessageDay(BaseModel):
    day: date
    sent: int = 0            # accepted by the vendor, delivered or read
    failed: int = 0
    waiting: int = 0
    no_consent: int = 0


class MessageSummary(BaseModel):
    days: list[MessageDay]   # today first; every day is listed, also one without messages
    stuck: int               # still waiting after 15 minutes: the background worker is probably not running


class FailedMessage(BaseModel):
    id: uuid.UUID
    created_at: datetime
    failed_at: Optional[datetime] = None
    message: str
    channels: list[str]
    patient_name: Optional[str] = None
    uhid: Optional[str] = None
    reason: Optional[str] = None


@router.get("/summary", response_model=MessageSummary)
async def message_summary(
    days: int = Query(7, ge=1, le=31),
    session: AsyncSession = Depends(get_session),
    _: dict = Depends(require_admin),
):
    _name, tz = await tenant_timezone(session, tenant_schema_var.get())
    today = datetime.now(tz).date()
    start = datetime.combine(today - timedelta(days=days - 1), datetime.min.time(), tz).astimezone(timezone.utc)
    kind = case((_NO_CONSENT, "no_consent"), (_FAILED, "failed"),
                (Notification.status == NotificationStatus.QUEUED.value, "waiting"), else_="sent")
    day = func.date(func.timezone(str(tz), Notification.created_at))
    counted = select(day.label("day"), kind.label("kind")).where(Notification.created_at >= start).subquery()
    rows = (await session.execute(
        select(counted.c.day, counted.c.kind, func.count()).group_by(counted.c.day, counted.c.kind))).all()
    result = {today - timedelta(days=n): MessageDay(day=today - timedelta(days=n)) for n in range(days)}
    for on, name, count in rows:
        if on in result:
            setattr(result[on], name, count)
    stuck = await session.scalar(select(func.count()).select_from(Notification).where(
        Notification.status == NotificationStatus.QUEUED.value, Notification.created_at >= start,
        Notification.created_at < datetime.now(timezone.utc) - STUCK_AFTER))
    return MessageSummary(days=list(result.values()), stuck=stuck or 0)


@router.get("/failed", response_model=list[FailedMessage])
async def failed_messages(
    date_from: worklist.DateFrom = None,
    date_to: worklist.DateTo = None,
    page: worklist.Page = 1,
    page_size: worklist.PageSize = 50,
    response: Response = None,
    session: AsyncSession = Depends(get_session),
    _: dict = Depends(require_admin),
):
    """Today's failed messages, or those of the days asked for. The reason never holds patient data."""
    stmt = select(Notification).where(_FAULT)
    for condition in await worklist.scope(
        session, Notification.created_at, start=await worklist.today_start(session), still_open=false(),
        date_from=date_from, date_to=date_to,
    ):
        stmt = stmt.where(condition)
    rows = await worklist.fetch(session, stmt, order_by=(Notification.created_at.desc(),), key=Notification.id,
                                page=page, page_size=page_size, response=response)
    patients = await worklist.load(session, Patient, (n.patient_id for n in rows))
    result = []
    for n in rows:
        patient = patients.get(n.patient_id)
        result.append(FailedMessage(
            id=n.id, created_at=n.created_at, failed_at=n.failed_at, channels=n.channels, reason=n.error,
            message=TEMPLATE_KEYS[n.template_key][0] if n.template_key in TEMPLATE_KEYS else n.template_key,
            patient_name=f"{patient.first_name} {patient.last_name}".strip() if patient else None,
            uhid=patient.uhid if patient else None))
    return result
