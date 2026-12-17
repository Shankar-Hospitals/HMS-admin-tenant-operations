"""Abnormal vitals flags (A-49).

Each flagged vital has a ``low`` bound (flag when the value is below it) and a ``high`` bound (flag when the
value is above it; ``high`` is the highest value that is not flagged). The defaults follow the backlog:

* SpO2 < 92 %; systolic ≥ 180 or < 90 mmHg; diastolic ≥ 110 mmHg; pulse > 120 or < 50 bpm;
* temperature ≥ 39 °C (compared at 0.1 °C, so ``high`` 38.9); respiratory rate > 24 or < 10 /min;
* blood glucose < 70 or > 300 mg/dL.

A hospital overrides any bound in its settings (key ``vital_flag_ranges``); ``null`` turns a bound off. Flags are
advisory: they never block saving or completing vitals. Physiologically impossible values are rejected separately
by the vitals schema (422).
"""
from __future__ import annotations

import uuid
from typing import Any, Iterable, Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.tenant.vitals import Vitals
from app.services import hospital_settings

SETTING_KEY = "vital_flag_ranges"

# field -> (label, unit, decimals used for comparison)
FIELDS: dict[str, tuple[str, str, int]] = {
    "spo2": ("SpO2", "%", 0),
    "bp_systolic": ("Systolic BP", "mmHg", 0),
    "bp_diastolic": ("Diastolic BP", "mmHg", 0),
    "pulse": ("Pulse", "bpm", 0),
    "temperature": ("Temperature", "°C", 1),
    "respiratory_rate": ("Respiratory rate", "/min", 0),
    "blood_glucose": ("Blood glucose", "mg/dL", 1),
}

DEFAULT_RANGES: dict[str, dict[str, Optional[float]]] = {
    "spo2": {"low": 92, "high": None},
    "bp_systolic": {"low": 90, "high": 179},
    "bp_diastolic": {"low": None, "high": 109},
    "pulse": {"low": 50, "high": 120},
    "temperature": {"low": None, "high": 38.9},
    "respiratory_rate": {"low": 10, "high": 24},
    "blood_glucose": {"low": 70, "high": 300},
}


class RangeError(ValueError):
    """A hospital's ranges are not usable (unknown vital, low not below high)."""


def merge(overrides: Optional[dict]) -> dict[str, dict[str, Optional[float]]]:
    ranges = {field: dict(bounds) for field, bounds in DEFAULT_RANGES.items()}
    for field, bounds in (overrides or {}).items():
        if field in ranges and isinstance(bounds, dict):
            for key in ("low", "high"):
                if key in bounds:
                    ranges[field][key] = bounds[key]
    return ranges


def validate_overrides(overrides: dict[str, dict[str, Optional[float]]]) -> dict[str, dict[str, Optional[float]]]:
    """Return the overrides to store, checking each against the default for the other bound."""
    clean: dict[str, dict[str, Optional[float]]] = {}
    for field, bounds in overrides.items():
        if field not in FIELDS:
            raise RangeError(f"Unknown vital '{field}'; use any of: {', '.join(FIELDS)}")
        clean[field] = {k: (None if v is None else float(v)) for k, v in bounds.items() if k in ("low", "high")}
    for field, bounds in merge(clean).items():
        low, high = bounds["low"], bounds["high"]
        if low is not None and high is not None and low > high:
            raise RangeError(f"{FIELDS[field][0]}: the low limit must not be above the high limit")
    return clean


async def get_ranges(session: AsyncSession) -> dict[str, dict[str, Optional[float]]]:
    return merge(await hospital_settings.get_setting(session, SETTING_KEY))


def _number(value: float, decimals: int) -> float | int:
    rounded = round(float(value), decimals)
    return int(rounded) if decimals == 0 else rounded


def compute_flags(vitals: Any, ranges: dict[str, dict[str, Optional[float]]]) -> list[dict[str, Any]]:
    """Flags for the recorded values of ``vitals`` (an ORM row, schema or mapping)."""
    flags = []
    for field, (label, unit, decimals) in FIELDS.items():
        raw = vitals.get(field) if isinstance(vitals, dict) else getattr(vitals, field, None)
        if raw is None:
            continue
        value = _number(raw, decimals)
        bounds = ranges.get(field) or {}
        low, high = bounds.get("low"), bounds.get("high")
        if low is not None and value < low:
            direction, limit = "low", low
        elif high is not None and value > high:
            direction, limit = "high", high
        else:
            continue
        shown_limit = _number(limit, decimals)
        flags.append({"field": field, "label": label, "value": value, "unit": unit, "direction": direction,
                      "limit": shown_limit,
                      "text": f"{label} {value} {unit}, {'below' if direction == 'low' else 'above'} {shown_limit}"})
    return flags


async def flags_for_visits(session: AsyncSession, visit_ids: Iterable[uuid.UUID]) -> dict[uuid.UUID, list[dict]]:
    """Flags from each visit's recorded vitals (draft or completed), in one query."""
    ids = list(visit_ids)
    if not ids:
        return {}
    rows = (await session.scalars(select(Vitals).where(Vitals.visit_id.in_(ids))
                                  .order_by(Vitals.recorded_at.asc()))).all()
    ranges = await get_ranges(session)
    latest = {row.visit_id: row for row in rows}   # one row per visit; the latest wins if there are more
    return {visit_id: compute_flags(row, ranges) for visit_id, row in latest.items()}
