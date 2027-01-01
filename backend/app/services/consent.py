"""A-48: DPDP privacy notice and patient consent.

* The current notice is the highest ``privacy_notices.version``. Publishing a new version means every patient is
  asked again: :func:`consent_status` reports ``needs_consent`` until consent is recorded for the current version.
* Consent is recorded per purpose (``treatment``, ``messaging``, ``research``), always against the current notice
  version, with the channel and the staff member who captured it. Every change is audited.
* Messaging consent gates only non-essential messages (:data:`NON_ESSENTIAL_TEMPLATES`, e.g. reminders and the
  welcome message). Messages the hospital must send about the patient's care or booking are never gated.
  A patient with no messaging record yet (registered before A-48) is not blocked; the reception screen asks at
  the next visit.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any, Mapping, Optional

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.tenant.privacy import CHANNELS, PURPOSES, PatientConsent, PrivacyNotice
from app.services.audit_service import record_audit
from app.services.notifications import TemplateKey

MESSAGING = "messaging"
# Messages that need messaging consent. Everything else (booking confirmations and changes, doctor delays,
# prescription links, sign-in codes) is part of the care or service the patient asked for.
NON_ESSENTIAL_TEMPLATES = frozenset({TemplateKey.APPT_REMINDER, TemplateKey.PATIENT_WELCOME, TemplateKey.FEEDBACK_REQUEST})


def _user_uuid(current_user: Optional[dict]) -> Optional[uuid.UUID]:
    try:
        return uuid.UUID(str((current_user or {}).get("sub")))
    except (TypeError, ValueError):
        return None


async def current_notice(session: AsyncSession) -> Optional[PrivacyNotice]:
    return await session.scalar(select(PrivacyNotice).order_by(PrivacyNotice.version.desc()).limit(1))


async def publish_notice(session: AsyncSession, *, text_en: str, local_language: Optional[str],
                         text_local: Optional[str], current_user: dict) -> PrivacyNotice:
    """Add the next notice version. Earlier versions are never changed."""
    latest = await current_notice(session)
    notice = PrivacyNotice(id=uuid.uuid4(), version=(latest.version + 1) if latest else 1, text_en=text_en,
                           local_language=local_language, text_local=text_local,
                           published_by=_user_uuid(current_user))
    session.add(notice)
    record_audit(session, current_user=current_user, action="PUBLISH", resource_type="privacy_notice",
                 resource_id=notice.id, new_value={"version": notice.version, "local_language": local_language})
    await session.flush()
    return notice


async def _latest(session: AsyncSession, patient_id: uuid.UUID, purpose: str, *, lock: bool = False):
    stmt = (select(PatientConsent).where(PatientConsent.patient_id == patient_id, PatientConsent.purpose == purpose)
            .order_by(PatientConsent.given_at.desc(), PatientConsent.notice_version.desc()).limit(1))
    if lock:
        stmt = stmt.with_for_update()
    return await session.scalar(stmt)


def _row(row: Optional[PatientConsent]) -> Optional[dict]:
    if row is None:
        return None
    return {"granted": row.granted, "active": bool(row.granted and row.withdrawn_at is None),
            "notice_version": row.notice_version, "channel": row.channel, "given_at": row.given_at,
            "withdrawn_at": row.withdrawn_at, "withdraw_reason": row.withdraw_reason}


async def consent_status(session: AsyncSession, patient_id: uuid.UUID) -> dict[str, Any]:
    notice = await current_notice(session)
    purposes = {p: _row(await _latest(session, patient_id, p)) for p in PURPOSES}
    recorded_current = notice is not None and await session.scalar(
        select(PatientConsent.id).where(PatientConsent.patient_id == patient_id,
                                        PatientConsent.notice_version == notice.version).limit(1)) is not None
    return {"current_notice_version": notice.version if notice else None,
            "needs_consent": notice is not None and not recorded_current,
            "purposes": purposes}


async def record_consent(session: AsyncSession, *, patient_id: uuid.UUID, notice_version: int,
                         purposes: Mapping[str, bool], channel: str, current_user: Optional[dict],
                         now: Optional[datetime] = None) -> list[PatientConsent]:
    """Record the patient's answer for every purpose against the current notice version."""
    if channel not in CHANNELS:
        raise ValueError(f"unknown consent channel {channel!r}")
    notice = await current_notice(session)
    if notice is None:
        raise HTTPException(status_code=409, detail="The hospital has not published a privacy notice yet")
    if notice_version != notice.version:
        raise HTTPException(status_code=422, detail={
            "code": "PRIVACY_NOTICE_OUTDATED",
            "message": "The privacy notice has changed. Show the current notice and ask again.",
            "current_notice_version": notice.version,
        })
    missing = [p for p in PURPOSES if p not in purposes]
    if missing:
        raise HTTPException(status_code=422, detail=f"Answer every purpose: missing {', '.join(missing)}")
    now = now or datetime.now(timezone.utc)
    captured_by = _user_uuid(current_user) if channel == "reception" else None
    rows = [PatientConsent(id=uuid.uuid4(), patient_id=patient_id, notice_version=notice.version, purpose=p,
                           granted=bool(purposes[p]), channel=channel, given_at=now, captured_by=captured_by)
            for p in PURPOSES]
    session.add_all(rows)
    record_audit(session, current_user=current_user, action="CONSENT_RECORDED", resource_type="patient_consent",
                 resource_id=patient_id, patient_id=patient_id,
                 new_value={"notice_version": notice.version, "channel": channel,
                            "purposes": {p: bool(purposes[p]) for p in PURPOSES}})
    await session.flush()
    return rows


async def withdraw(session: AsyncSession, *, patient_id: uuid.UUID, purpose: str, reason: Optional[str],
                   current_user: dict) -> PatientConsent:
    if purpose not in PURPOSES:
        raise HTTPException(status_code=404, detail="Unknown consent purpose")
    row = await _latest(session, patient_id, purpose, lock=True)
    if row is None or not row.granted or row.withdrawn_at is not None:
        raise HTTPException(status_code=409, detail="There is no active consent for this purpose to withdraw")
    row.withdrawn_at = datetime.now(timezone.utc)
    row.withdrawn_by = _user_uuid(current_user)
    row.withdraw_reason = (reason or "").strip() or None
    record_audit(session, current_user=current_user, action="CONSENT_WITHDRAWN", resource_type="patient_consent",
                 resource_id=row.id, patient_id=patient_id,
                 old_value={"purpose": purpose, "granted": True},
                 new_value={"purpose": purpose, "withdrawn_at": row.withdrawn_at.isoformat()},
                 reason=row.withdraw_reason)
    await session.flush()
    return row


async def messaging_allowed(session: AsyncSession, patient_id: uuid.UUID, template_key: str) -> bool:
    """False only for a non-essential message to a patient who declined or withdrew messaging consent."""
    if template_key not in NON_ESSENTIAL_TEMPLATES:
        return True
    row = await _latest(session, patient_id, MESSAGING)
    return row is None or (row.granted and row.withdrawn_at is None)
