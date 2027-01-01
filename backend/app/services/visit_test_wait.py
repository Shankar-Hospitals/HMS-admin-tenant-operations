"""A-61: a patient sent for an ECG, lab test or other immediate test in the middle of a consultation.

The visit stays IN_CONSULTATION; ``visits.sent_for_test_at`` marks that the patient is away, so the doctor can call
the next one. The patient shows as back once every test ordered in HMS is finished: procedures DONE or CANCELLED (a
patient may decline at reception), lab orders verified, because the doctor only sees verified results, or
declined at the billing desk. A test that
finished before the patient was sent does not count. For a test not ordered in HMS nothing can report it finished:
the doctor calls the patient back in when they return.

A specialist opinion asked during the visit (A-64) counts the same way: finished once it is answered, declined or
cancelled.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any, Iterable

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.tenant.lab_order import LabOrder
from app.models.tenant.procedure_order import ProcedureOrder
from app.models.tenant.visit import Visit, VisitStatus
from app.services import specialist_opinions

LAB_FINISHED = ("verified", "completed")


class VisitTestWaitError(ValueError):
    """The visit is not in a state where this is possible (409)."""


def is_waiting(visit: Visit) -> bool:
    return visit.status == VisitStatus.IN_CONSULTATION.value and visit.sent_for_test_at is not None


async def waits_for_visits(session: AsyncSession, visits: Iterable[Visit]) -> dict[uuid.UUID, dict[str, Any]]:
    """For each visit whose patient is away: since when, the tests, and whether the patient is back."""
    waiting = {v.id: v for v in visits if is_waiting(v)}
    if not waiting:
        return {}
    # (visit id, test name, finished at or None while pending)
    tests: list[tuple[uuid.UUID, str, datetime | None]] = []
    for order in (await session.scalars(select(ProcedureOrder).where(ProcedureOrder.visit_id.in_(waiting))
                                        .order_by(ProcedureOrder.ordered_at))).all():
        finished = None if order.status == "ORDERED" else (order.performed_at or order.cancelled_at)
        tests.append((order.visit_id, order.service_name, finished))
    for order in (await session.scalars(select(LabOrder).where(LabOrder.visit_id.in_(waiting))
                                        .order_by(LabOrder.ordered_at))).all():
        finished = (order.verified_at or order.completed_at) if order.status in LAB_FINISHED else order.cancelled_at
        for test in order.tests or []:
            tests.append((order.visit_id, test.get("test_name") or test.get("test") or "Lab test", finished))
    opinions = await specialist_opinions.for_visits(session, waiting)
    who = await specialist_opinions.names(session, opinions)
    for opinion in opinions:
        asked = who[opinion.id]["to_doctor_name"]
        name = f"Opinion from Dr. {asked}" if asked else f"Opinion from {who[opinion.id]['to_department_name']}"
        tests.append((opinion.visit_id, name, opinion.signed_at or opinion.closed_at))

    result = {}
    for visit_id, visit in waiting.items():
        current = [(name, finished) for owner, name, finished in tests
                   if owner == visit_id and (finished is None or finished >= visit.sent_for_test_at)]
        back = bool(current) and all(finished for _, finished in current)
        result[visit_id] = {
            "sent_at": visit.sent_for_test_at,
            "note": visit.sent_for_test_note,
            "tests": [{"name": name, "done": finished is not None} for name, finished in current],
            "back": back,
            "back_at": max(finished for _, finished in current) if back else None,
        }
    return result


def send(visit: Visit, note: str | None) -> None:
    """Mark the (locked) visit's patient as away. Sending again restarts the wait, for a second test."""
    if visit.status != VisitStatus.IN_CONSULTATION.value:
        raise VisitTestWaitError("Only a patient in consultation can be sent for a test")
    visit.sent_for_test_at = datetime.now(timezone.utc)
    visit.sent_for_test_note = (note or "").strip() or None


def call_back(visit: Visit) -> None:
    """The (locked) visit's patient is with the doctor again."""
    if not is_waiting(visit):
        raise VisitTestWaitError("This patient is not waiting for a test")
    visit.sent_for_test_at = visit.sent_for_test_note = None
