"""HMS-R049: patients say how the visit was, from a link in a message.

Off until the hospital admin turns it on. The worker asks once for a finished visit, ``ASK_AFTER`` later and in the day only,
so that the patient is out of the building and nobody is woken. A patient is asked at most once in ``ASK_AGAIN`` days, and not
when they declined messages (the template is non-essential). The link opens that one visit's question and nothing else.
"""
from __future__ import annotations

import logging
import uuid
from datetime import date, datetime, time, timedelta, timezone
from typing import Optional

from sqlalchemy import exists, select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import aliased

from app.core.config import settings
from app.models.tenant.doctor import Doctor
from app.models.tenant.feedback import Feedback
from app.models.tenant.patient import Patient
from app.models.tenant.visit import Visit, VisitStatus
from app.services import hospital_settings
from app.services.appointment_links import AppointmentLinkError, make_token, read_token
from app.services.notifications import TemplateKey, hospital_context, send_notification
from app.worker.outbox_consumer import quoted_schema

logger = logging.getLogger(__name__)

INTERVAL_SECONDS = 600
BATCH = 200
ASK_AFTER, ASK_UNTIL = timedelta(hours=2), timedelta(hours=48)
ASK_AGAIN = timedelta(days=30)
DAY_STARTS, DAY_ENDS = time(9), time(20)          # the hospital's time
LINK_DAYS = timedelta(days=14)
ASKED = "link"                                    # the channel until the patient answers
_PURPOSE = b"hms-feedback-link-v1:"


def link_url(schema: str, slug: str | None, visit_id: uuid.UUID, now: Optional[datetime] = None) -> str:
    base = (settings.PUBLIC_BASE_URL or "").strip().rstrip("/")
    if not base or not slug:
        raise AppointmentLinkError("PUBLIC_BASE_URL or the hospital's public address is not set; cannot make feedback links")
    return f"{base}/book/{slug}/feedback/{make_token(schema, visit_id, (now or datetime.now(timezone.utc)) + LINK_DAYS, _PURPOSE)}"


def visit_of(schema: str, token: str) -> uuid.UUID:
    return read_token(schema, token, _PURPOSE)


async def answer(session: AsyncSession, visit_id: uuid.UUID, *, rating: int, comments: str | None, channel: str) -> Feedback | None:
    """Keep the first answer of a visit; None when there is one. Commits."""
    await session.execute(insert(Feedback).values(id=uuid.uuid4(), visit_id=visit_id, channel=ASKED).on_conflict_do_nothing(
        index_elements=[Feedback.visit_id]))
    row = await session.scalar(select(Feedback).where(Feedback.visit_id == visit_id).with_for_update())
    if row.submitted_at is not None:
        await session.rollback()
        return None
    row.rating, row.comments, row.channel, row.submitted_at = rating, (comments or "").strip() or None, channel, datetime.now(timezone.utc)
    await session.commit()
    return row


async def answered(session: AsyncSession, visit_id: uuid.UUID) -> bool:
    return await session.scalar(select(Feedback.id).where(Feedback.visit_id == visit_id, Feedback.submitted_at.is_not(None))) is not None


async def results(session: AsyncSession, start: Optional[datetime], end: Optional[datetime], doctor_id: Optional[uuid.UUID],
                  limit: int) -> list[tuple[Feedback, Visit, str | None]]:
    """Answers, newest first; visits that were only asked are left out."""
    stmt = (select(Feedback, Visit, Doctor.full_name).join(Visit, Visit.id == Feedback.visit_id)
            .outerjoin(Doctor, Doctor.id == Visit.doctor_id).where(Feedback.submitted_at.is_not(None)))
    if start is not None:
        stmt = stmt.where(Feedback.submitted_at >= start)
    if end is not None:
        stmt = stmt.where(Feedback.submitted_at < end)
    if doctor_id is not None:
        stmt = stmt.where(Visit.doctor_id == doctor_id)
    return list((await session.execute(stmt.order_by(Feedback.submitted_at.desc()).limit(limit))).all())


async def visit_day(session: AsyncSession, schema: str, visit: Visit) -> date:
    _, tz = await hospital_context(session, schema)
    return (visit.registered_at or visit.created_at).astimezone(tz).date()


class FeedbackRequestJob:
    def __init__(self, session_factory: Optional[async_sessionmaker] = None) -> None:
        if session_factory is None:
            from app.db.engine import AsyncSessionLocal
            session_factory = AsyncSessionLocal
        self.session_factory = session_factory

    async def run(self, schema: str, now: Optional[datetime] = None) -> int:
        """One batch; the rest follows at the next run."""
        now = now or datetime.now(timezone.utc)
        async with self.session_factory() as s:
            await s.execute(text(f"SET search_path TO {quoted_schema(schema)}, public"))
            if not await hospital_settings.get_setting(s, hospital_settings.FEEDBACK_REQUESTS):
                return 0
            hospital_name, tz = await hospital_context(s, schema)
            if not DAY_STARTS <= now.astimezone(tz).time() < DAY_ENDS:
                return 0
            earlier = aliased(Visit)
            rows = (await s.execute(
                select(Visit, Patient, Doctor.full_name).join(Patient, Patient.id == Visit.patient_id)
                .outerjoin(Doctor, Doctor.id == Visit.doctor_id)
                .where(Visit.status == VisitStatus.CLOSED.value, Visit.closed_at <= now - ASK_AFTER, Visit.closed_at > now - ASK_UNTIL,
                       Patient.is_active.is_(True), ~exists().where(Feedback.visit_id == Visit.id),
                       ~exists().where(Feedback.visit_id == earlier.id, earlier.patient_id == Visit.patient_id,
                                       Feedback.link_sent_at > now - ASK_AGAIN))
                .order_by(Visit.closed_at).limit(BATCH).with_for_update(of=Visit, skip_locked=True))).all()
            asked: set[uuid.UUID] = set()
            for visit, patient, doctor in rows:
                if patient.id in asked:             # two visits on one day: one question
                    continue
                asked.add(patient.id)
                s.add(Feedback(id=uuid.uuid4(), visit_id=visit.id, channel=ASKED, link_sent_at=now))
                send_notification(s, patient, TemplateKey.FEEDBACK_REQUEST, {
                    "patient_name": patient.first_name, "hospital_name": hospital_name, "doctor_name": doctor or "",
                    "visit_id": visit.id})          # the link is made from it when the message is sent
            await s.commit()
        if asked:
            logger.info("asked for feedback on %d visit(s) in tenant schema=%s", len(asked), schema)
        return len(asked)
