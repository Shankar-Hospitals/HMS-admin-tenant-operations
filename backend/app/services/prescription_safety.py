"""Prescribing safety checks (A-26): drug–allergy and drug–drug interaction warnings.

Checks run when a prescription is saved (and on demand from ``POST /prescriptions/safety-check``):

* **drug–allergy** — each item's generic name, therapeutic class and medicine name against the patient's
  active *drug* allergies (A-17). Always blocking.
* **drug–drug** — each pair of items in the prescription, and each item against the patient's other
  prescriptions from the last ``RECENT_DAYS`` days, against the hospital's ``drug_interactions`` table.
  ``major`` and ``contraindicated`` are blocking; ``minor`` and ``moderate`` only warn.

A blocking warning stops the save unless the doctor gives an override reason on the item (for a pair inside
the prescription, a reason on either item). The data source is the hospital-maintained table for now; a
licensed interaction database can replace ``_interactions`` later without changing callers.
"""
from __future__ import annotations

import re
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Iterable

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.tenant.drug_interaction import BLOCKING_SEVERITIES, DrugInteraction
from app.models.tenant.generic_medicine import GenericMedicine
from app.models.tenant.medicine_master import MedicineMaster
from app.models.tenant.medicine_product import MedicineProduct
from app.models.tenant.patient_allergy import PatientAllergy
from app.models.tenant.prescription import Prescription

RECENT_DAYS = 30
_MIN_PARTIAL = 4   # shorter names only match exactly, so "iron" does not match "irbesartan" etc.


def normalise(value: str | None) -> str:
    return re.sub(r"\s+", " ", (value or "").strip().lower())


@dataclass
class DrugIdentity:
    """What an item can be matched on: its display name plus generic names and therapeutic classes."""
    name: str
    terms: set[str] = field(default_factory=set)


def _contains_word(haystack: str, needle: str) -> bool:
    return bool(re.search(rf"(?<![a-z0-9]){re.escape(needle)}(?![a-z0-9])", haystack))


def _allergen_matches(allergen: str, identity: DrugIdentity) -> bool:
    if not allergen:
        return False
    for term in identity.terms:
        if not term:
            continue
        if allergen == term:
            return True
        if len(allergen) >= _MIN_PARTIAL and _contains_word(term, allergen):
            return True
        if len(term) >= _MIN_PARTIAL and _contains_word(allergen, term):
            return True
    return False


async def _product_terms(session: AsyncSession, product_id: Any) -> set[str]:
    if not product_id:
        return set()
    product = await session.get(MedicineProduct, uuid.UUID(str(product_id)))
    if not product:
        return set()
    terms = {normalise(product.brand_name)}
    generic = await session.get(GenericMedicine, product.generic_medicine_id) if product.generic_medicine_id else None
    if generic:
        terms |= {normalise(generic.name), normalise(generic.therapeutic_class)}
    return {t for t in terms if t}


async def identity_for_data(session: AsyncSession, data: dict) -> DrugIdentity:
    """Identity of a normalised prescription item (the dict built by the prescriptions API)."""
    terms = {normalise(data.get(k)) for k in ("medicine", "generic_name_snapshot", "brand_name_snapshot", "name_snapshot")}
    terms |= await _product_terms(session, data.get("medicine_product_id"))
    if data.get("medicine_master_id"):
        master = await session.get(MedicineMaster, uuid.UUID(str(data["medicine_master_id"])))
        if master:
            terms |= {normalise(master.generic_name), normalise(master.brand_name)}
    name = data.get("brand_name_snapshot") or data.get("medicine") or data.get("generic_name_snapshot") or "medicine"
    return DrugIdentity(name=name, terms={t for t in terms if t})


async def _identity_for_item(session: AsyncSession, item) -> DrugIdentity:
    return await identity_for_data(session, {
        "medicine": item.medicine, "generic_name_snapshot": item.generic_name_snapshot,
        "brand_name_snapshot": item.brand_name_snapshot, "medicine_product_id": item.medicine_product_id,
        "medicine_master_id": item.medicine_master_id,
    })


async def _interactions(session: AsyncSession) -> dict[tuple[str, str], DrugInteraction]:
    rows = (await session.execute(select(DrugInteraction).where(DrugInteraction.is_active.is_(True)))).scalars()
    return {(row.subject_a, row.subject_b): row for row in rows}


def _find_interaction(table: dict[tuple[str, str], DrugInteraction], a: DrugIdentity,
                      b: DrugIdentity) -> DrugInteraction | None:
    worst = None
    order = {s: i for i, s in enumerate(("minor", "moderate", "major", "contraindicated"))}
    for x in a.terms:
        for y in b.terms:
            if x == y:
                continue
            row = table.get((x, y) if x < y else (y, x))
            if row and (worst is None or order[row.severity] > order[worst.severity]):
                worst = row
    return worst


async def _recent_items(session: AsyncSession, patient_id: uuid.UUID, visit_id: uuid.UUID,
                        now: datetime) -> list[DrugIdentity]:
    from app.models.tenant.visit import Visit

    since = now - timedelta(days=RECENT_DAYS)
    rows = (await session.execute(
        select(Prescription).options(selectinload(Prescription.items))
        .join(Visit, Visit.id == Prescription.visit_id)
        .where(Visit.patient_id == patient_id, Prescription.visit_id != visit_id,
               Prescription.created_at >= since, Prescription.status != "cancelled")
    )).scalars().all()
    return [await _identity_for_item(session, item) for rx in rows for item in rx.items]


async def evaluate(session: AsyncSession, *, patient_id: uuid.UUID, visit_id: uuid.UUID,
                   items: list[dict], now: datetime | None = None) -> list[dict]:
    """Warnings for normalised prescription items, each tagged with ``item_index`` (and ``other_index``)."""
    now = now or datetime.now(timezone.utc)
    identities = [await identity_for_data(session, data) for data in items]
    warnings: list[dict] = []

    allergies = (await session.execute(
        select(PatientAllergy).where(PatientAllergy.patient_id == patient_id, PatientAllergy.is_active.is_(True),
                                     PatientAllergy.allergy_type == "drug")
    )).scalars().all()
    for index, identity in enumerate(identities):
        for allergy in allergies:
            if _allergen_matches(normalise(allergy.allergen), identity):
                warnings.append({
                    "type": "allergy", "severity": "allergy", "blocking": True, "item_index": index,
                    "medicine": identity.name, "other": allergy.allergen,
                    "note": f"Patient has a recorded {allergy.severity} drug allergy to {allergy.allergen}"
                            + (f" ({allergy.reaction})" if allergy.reaction else "") + ".",
                })

    table = await _interactions(session)
    if table:
        for i, a in enumerate(identities):
            for j in range(i + 1, len(identities)):
                row = _find_interaction(table, a, identities[j])
                if row:
                    warnings.append(_interaction_warning(row, i, a.name, identities[j].name, "this_prescription", j))
        for recent in await _recent_items(session, patient_id, visit_id, now):
            for i, a in enumerate(identities):
                row = _find_interaction(table, a, recent)
                if row:
                    warnings.append(_interaction_warning(row, i, a.name, recent.name, "recent_prescription"))
    return warnings


def _interaction_warning(row: DrugInteraction, index: int, medicine: str, other: str, source: str,
                         other_index: int | None = None) -> dict:
    warning = {
        "type": "interaction", "severity": row.severity, "blocking": row.severity in BLOCKING_SEVERITIES,
        "item_index": index, "medicine": medicine, "other": other, "source": source,
        "note": row.note or f"{row.severity.capitalize()} interaction between {medicine} and {other}.",
    }
    if other_index is not None:
        warning["other_index"] = other_index
    return warning


def unresolved(warnings: Iterable[dict], reasons: list[str | None]) -> list[dict]:
    """Blocking warnings that no override reason covers."""
    def has_reason(index: int | None) -> bool:
        return index is not None and 0 <= index < len(reasons) and bool((reasons[index] or "").strip())

    return [w for w in warnings
            if w["blocking"] and not (has_reason(w["item_index"]) or has_reason(w.get("other_index")))]


def warnings_for_item(warnings: Iterable[dict], index: int) -> list[dict]:
    """Warnings that concern item ``index`` (as the item or as the other half of a pair), without indexes."""
    out = []
    for w in warnings:
        if w["item_index"] == index or w.get("other_index") == index:
            entry = {k: v for k, v in w.items() if k not in ("item_index", "other_index")}
            if w.get("other_index") == index:
                entry["medicine"], entry["other"] = w["other"], w["medicine"]
            out.append(entry)
    return out
