"""A-21: UHID series and Aadhaar storage.

UHID: ``<prefix><separator><number>``, e.g. ``SSSH-00001``. The number comes from the tenant schema's
``uhid_seq`` PostgreSQL sequence, so concurrent registrations never get the same number and no lock or retry
is needed. Prefix, separator and padding are a per-hospital setting (``uhid_format``); the next number can be
moved forward to continue an existing series (e.g. the previous system's). A generated UHID that already
exists (an imported or legacy record) is skipped.

Aadhaar: optional; stored encrypted with a keyed lookup hash and the last four digits (see ``app.core.pii_crypto``).
"""
from __future__ import annotations

import re
import uuid
from typing import Any

from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import pii_crypto
from app.models.tenant.patient import Patient
from app.services.hospital_settings import get_setting, set_setting

UHID_FORMAT = "uhid_format"
DEFAULT_FORMAT = {"prefix": "UHID", "separator": "-", "digits": 5}
UHID_MAX_LENGTH = 20            # patients.uhid is String(20)
SEPARATORS = ("-", "/", "")
PREFIX_RE = re.compile(r"^[A-Za-z0-9]{1,10}$")
_SKIP_LIMIT = 1000


class UhidFormatError(ValueError):
    pass


def render(fmt: dict[str, Any], number: int) -> str:
    return f"{fmt['prefix']}{fmt['separator']}{number:0{int(fmt['digits'])}d}"


def validate_format(prefix: str, separator: str, digits: int) -> dict[str, Any]:
    if not PREFIX_RE.match(prefix or ""):
        raise UhidFormatError("Prefix must be 1 to 10 letters or digits")
    if separator not in SEPARATORS:
        raise UhidFormatError("Separator must be '-', '/' or none")
    if not 3 <= digits <= 9:
        raise UhidFormatError("Number of digits must be between 3 and 9")
    fmt = {"prefix": prefix, "separator": separator, "digits": digits}
    if len(render(fmt, 0)) > UHID_MAX_LENGTH:
        raise UhidFormatError(f"A UHID in this format is longer than {UHID_MAX_LENGTH} characters")
    return fmt


async def uhid_format(session: AsyncSession) -> dict[str, Any]:
    return {**DEFAULT_FORMAT, **(await get_setting(session, UHID_FORMAT) or {})}


def _has_sequences(session: AsyncSession) -> bool:
    return session.get_bind().dialect.name == "postgresql"


async def _sqlite_next(session: AsyncSession) -> int:
    """SQLite unit tests only (no sequences there): one more than the patients so far. Not concurrency-safe."""
    return int(await session.scalar(select(func.count()).select_from(Patient)) or 0) + 1


async def peek_next_number(session: AsyncSession) -> int:
    if not _has_sequences(session):
        return await _sqlite_next(session)
    last_value, is_called = (await session.execute(text("SELECT last_value, is_called FROM uhid_seq"))).one()
    return int(last_value) + 1 if is_called else int(last_value)


async def next_uhid(session: AsyncSession) -> str:
    """The next free UHID. Safe under concurrency: ``nextval`` hands each caller its own number."""
    fmt = await uhid_format(session)
    for _ in range(_SKIP_LIMIT):
        if _has_sequences(session):
            number = (await session.execute(text("SELECT nextval('uhid_seq')"))).scalar_one()
        else:
            number = await _sqlite_next(session)
        uhid = render(fmt, int(number))
        if len(uhid) > UHID_MAX_LENGTH:
            raise UhidFormatError("The UHID series has run out of digits; widen the number in UHID settings")
        taken = await session.scalar(select(Patient.id).where(Patient.uhid == uhid).limit(1))
        if taken is None:
            return uhid
    raise UhidFormatError("Could not find a free UHID; check the next number in UHID settings")


async def update_settings(session: AsyncSession, *, prefix: str, separator: str, digits: int,
                          next_number: int | None, updated_by: uuid.UUID | None) -> dict[str, Any]:
    fmt = validate_format(prefix, separator, digits)
    if next_number is not None:
        current = await peek_next_number(session)
        if next_number < current:
            raise UhidFormatError(f"The next number can only move forward (it is {current} now)")
        if len(render(fmt, next_number)) > UHID_MAX_LENGTH:
            raise UhidFormatError(f"A UHID in this format is longer than {UHID_MAX_LENGTH} characters")
        await session.execute(text("SELECT setval('uhid_seq', :n, false)"), {"n": next_number})
    await set_setting(session, UHID_FORMAT, fmt, updated_by=updated_by)
    return fmt


async def settings_view(session: AsyncSession) -> dict[str, Any]:
    fmt = await uhid_format(session)
    number = await peek_next_number(session)
    return {**fmt, "next_number": number, "next_uhid": render(fmt, number)}


# ── Aadhaar ────────────────────────────────────────────────────────────────

def set_aadhaar(patient: Patient, number: str | None) -> None:
    """Store (or clear) a patient's Aadhaar: ciphertext, keyed hash and last four digits only."""
    if not number:
        patient.aadhaar_encrypted = patient.aadhaar_hash = patient.aadhaar_last4 = None
        return
    patient.aadhaar_encrypted = pii_crypto.encrypt(number)
    patient.aadhaar_hash = pii_crypto.lookup_hash(number)
    patient.aadhaar_last4 = pii_crypto.last4(number)


def aadhaar_matches(number: str):
    """SQL condition: the patient's stored Aadhaar is this number."""
    return Patient.aadhaar_hash == pii_crypto.lookup_hash(number)
