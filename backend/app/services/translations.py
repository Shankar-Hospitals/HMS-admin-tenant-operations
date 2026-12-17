"""A-51: prescription instructions in the patient's language.

The hospital picks one second language (a hospital setting) and maintains its own display strings for it
(``display_translations``; no machine translation). When the patient's preferred language is that language, the
prescription snapshot taken at consultation completion carries a ``translation`` section, and the PDF prints each
medicine's instructions in English and in that language. Anything without a translation is printed in English only.

Keys are the English codes or texts the prescription stores, trimmed and lower-cased:

* ``frequency``: OD, BD, TID, QID, SOS, QHS, Q4H, Q6H, Q8H, and the M-A-E-N slots M, A, E, N
  ("1-0-1-0" prints as "<M> 1, <E> 1").
* ``timing``: before food, after food, with food.
* ``route``: oral, topical, iv, im, sc, sublingual, inhaled, rectal.
* ``label``: day, days, week, weeks, month, months (durations like "5 days"), and ``heading``.
* ``medicine``: the medicine name as prescribed (e.g. "paracetamol 650").
"""
from __future__ import annotations

import re
import uuid
from typing import Any, Iterable

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.tenant.translation import TRANSLATION_KINDS, DisplayTranslation
from app.services import hospital_settings

SECOND_LANGUAGE = "second_language"

# Languages the PDF can print: code → (English name, native name, bundled font file).
SUPPORTED_LANGUAGES: dict[str, tuple[str, str, str]] = {
    "kn": ("Kannada", "ಕನ್ನಡ", "NotoSansKannada-Regular.ttf"),
}

STANDARD_KEYS: dict[str, list[tuple[str, str]]] = {
    "frequency": [
        ("od", "OD — once daily"), ("bd", "BD — twice daily"), ("tid", "TID — three times a day"),
        ("qid", "QID — four times a day"), ("sos", "SOS — as needed"), ("qhs", "QHS — at bedtime"),
        ("q4h", "Q4H — every 4 hours"), ("q6h", "Q6H — every 6 hours"), ("q8h", "Q8H — every 8 hours"),
        ("m", "Morning (M of M-A-E-N)"), ("a", "Afternoon (A)"), ("e", "Evening (E)"), ("n", "Night (N)"),
    ],
    "timing": [("before food", "Before food"), ("after food", "After food"), ("with food", "With food")],
    "route": [("oral", "Oral"), ("topical", "Topical"), ("iv", "IV"), ("im", "IM"), ("sc", "SC"),
              ("sublingual", "Sublingual"), ("inhaled", "Inhaled"), ("rectal", "Rectal")],
    "label": [("heading", "Heading above the translated instructions"), ("day", "day"), ("days", "days"),
              ("week", "week"), ("weeks", "weeks"), ("month", "month"), ("months", "months")],
}

_MAEN = re.compile(r"^\s*([0-9½.]+)-([0-9½.]+)-([0-9½.]+)-([0-9½.]+)\s*$")
_DURATION = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*(day|days|week|weeks|month|months)\s*$", re.IGNORECASE)


class TranslationError(ValueError):
    pass


def normalise_key(value: str | None) -> str:
    return " ".join((value or "").split()).lower()


def normalise_language(value: str | None) -> str | None:
    code = (value or "").strip().lower()
    if code in ("", "en"):
        return None
    if code not in SUPPORTED_LANGUAGES:
        raise ValueError(f"Unsupported language '{value}'. Supported: en, {', '.join(SUPPORTED_LANGUAGES)}")
    return code


async def second_language(session: AsyncSession) -> str | None:
    value = await hospital_settings.get_setting(session, SECOND_LANGUAGE)
    return value if value in SUPPORTED_LANGUAGES else None


async def set_second_language(session: AsyncSession, code: str | None, *, updated_by: uuid.UUID | None) -> str | None:
    code = normalise_language(code)
    await hospital_settings.set_setting(session, SECOND_LANGUAGE, code, updated_by=updated_by)
    return code


async def translation_map(session: AsyncSession, language: str) -> dict[tuple[str, str], str]:
    rows = (await session.execute(select(DisplayTranslation.kind, DisplayTranslation.source_key,
                                         DisplayTranslation.text)
                                  .where(DisplayTranslation.language == language))).all()
    return {(kind, key): text for kind, key, text in rows}


async def upsert_translation(session: AsyncSession, *, language: str, kind: str, source_key: str, text: str,
                             updated_by: uuid.UUID | None) -> DisplayTranslation:
    language = normalise_language(language)
    if language is None:
        raise TranslationError("English needs no translation")
    if kind not in TRANSLATION_KINDS:
        raise TranslationError(f"kind must be one of {', '.join(TRANSLATION_KINDS)}")
    key, text = normalise_key(source_key), (text or "").strip()
    if not key or not text:
        raise TranslationError("Both the English text and the translation are required")
    row = await session.scalar(select(DisplayTranslation).where(
        DisplayTranslation.language == language, DisplayTranslation.kind == kind,
        DisplayTranslation.source_key == key).with_for_update())
    if row is None:
        row = DisplayTranslation(id=uuid.uuid4(), language=language, kind=kind, source_key=key, text=text,
                                 updated_by=updated_by)
        session.add(row)
    else:
        row.text, row.updated_by = text, updated_by
    await session.flush()
    return row


def _frequency(value: str | None, words: dict[tuple[str, str], str]) -> str | None:
    if not value:
        return None
    direct = words.get(("frequency", normalise_key(value)))
    if direct:
        return direct
    match = _MAEN.match(value)
    if not match:
        return None
    parts = []
    for slot, dose in zip("maen", match.groups()):
        if dose in ("0", "0.0"):
            continue
        name = words.get(("frequency", slot))
        if not name:
            return None  # a slot name is missing: print English only rather than half a sentence
        parts.append(f"{name} {dose}")
    return ", ".join(parts) or None


def _duration(value: str | None, words: dict[tuple[str, str], str]) -> str | None:
    match = _DURATION.match(value or "")
    if not match:
        return None
    unit = words.get(("label", match.group(2).lower()))
    return f"{match.group(1)} {unit}" if unit else None


def translate_medicines(medicines: Iterable[dict[str, Any]], words: dict[tuple[str, str], str]) -> list[dict]:
    """Per medicine: the translated name, frequency, timing, route and duration (None where missing)."""
    out = []
    for m in medicines:
        out.append({
            "medicine": words.get(("medicine", normalise_key(m.get("medicine") or m.get("name_snapshot")))),
            "frequency": _frequency(m.get("frequency"), words),
            "timing": words.get(("timing", normalise_key(m.get("timing_relative_to_food")))),
            "route": words.get(("route", normalise_key(m.get("route")))),
            "duration": _duration(m.get("duration"), words),
        })
    return out


async def translation_section(session: AsyncSession, patient: Any, medicines: list[dict]) -> dict | None:
    """The snapshot's ``translation`` section, or None when the patient reads English (or the hospital has no
    second language, or it is not the patient's language)."""
    language = getattr(patient, "preferred_language", None) if patient is not None else None
    if not language or language != await second_language(session):
        return None
    words = await translation_map(session, language)
    native = SUPPORTED_LANGUAGES[language][1]
    return {
        "language": language,
        "language_name": native,
        "heading": words.get(("label", "heading")),
        "medicines": translate_medicines(medicines, words),
    }


__all__ = [
    "SECOND_LANGUAGE", "STANDARD_KEYS", "SUPPORTED_LANGUAGES", "TranslationError", "normalise_key",
    "normalise_language", "second_language", "set_second_language", "translate_medicines", "translation_map",
    "translation_section", "upsert_translation",
]
