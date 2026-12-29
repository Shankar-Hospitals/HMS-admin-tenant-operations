"""Finding a patient's row in a worklist by what staff have at hand: name, phone, UHID or today's token number."""
from __future__ import annotations

import re
from datetime import datetime

from sqlalchemy import func, or_, select

from app.models.tenant.patient import Patient
from app.models.tenant.queue_token import QueueToken


def matches(q: str, visit_id, *, today_start: datetime, also: tuple = ()):
    """A condition for a statement that joins ``Patient``. ``visit_id`` is the statement's visit column.

    A number of up to three digits is a token of today and nothing else: nearly every UHID contains such a number.
    """
    term = " ".join(q.split())
    token = visit_id.in_(select(QueueToken.visit_id).where(
        QueueToken.token_no == int(term), QueueToken.issued_at >= today_start, QueueToken.visit_id.is_not(None),
    )) if re.fullmatch(r"[0-9]{1,4}", term) else None
    if token is not None and len(term) < 4:
        return token
    conditions = [
        Patient.uhid.icontains(term, autoescape=True),
        Patient.legacy_uhid.icontains(term, autoescape=True),
        func.concat(Patient.first_name, " ", Patient.last_name).icontains(term, autoescape=True),
        *also,
    ]
    if token is not None:
        conditions.append(token)
    digits = re.sub(r"[^0-9]", "", term)
    if len(digits) >= 4 and re.fullmatch(r"[+0-9\s-]+", term):
        conditions.append(Patient.phone.contains(digits[-10:]))
    return or_(*conditions)
