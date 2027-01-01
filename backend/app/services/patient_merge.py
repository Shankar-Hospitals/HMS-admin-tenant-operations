"""A-52: merge a duplicate patient record into the one kept, and undo it.

* Admin only. Both patient rows are locked (``FOR UPDATE``, in id order) for the whole transaction.
* Every tenant table with a ``patient_id`` is listed below as moved or kept; a test fails if a new table is in
  neither list. Moved rows are re-pointed at the kept patient and their ids are recorded on the merge, so undo
  moves back exactly those rows (rows created after the merge stay with the kept patient).
* Audit history (``audit_logs``) is never rewritten: it keeps the patient id each action was taken on.
* Allergies: a duplicate's active allergy that the kept patient already has (same allergen) is switched off and
  moved as history (one active row per allergen); undo moves it back and switches it on.
* The duplicate becomes inactive with ``merged_into_id`` set, so a search for its UHID finds the kept patient.
  The kept patient's demographics are not changed.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy import bindparam, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.tenant.patient import Patient
from app.models.tenant.patient_merge import PatientMerge

# Every row here belongs to the patient's care or money and follows the kept record.
MOVED_TABLES = (
    "visits", "appointments", "queue_tokens", "vitals", "consultations", "prescriptions", "lab_orders",
    "lab_results", "invoices", "pharmacy_queue", "pharmacy_dispenses", "pharmacy_retail_sales", "patient_returns",
    "patient_allergies", "clinical_alerts", "medical_certificates", "consent_forms", "patient_consents",
    "notifications", "referrals", "patient_routes", "procedure_orders", "follow_up_recalls",
    "specialist_opinions", "patient_packages", "patient_cards",
)
# Never rewritten: the record of what happened, to which record, at the time.
KEPT_TABLES = ("audit_logs", "patients")
ALLERGIES_OFF = "patient_allergies_deactivated"
OPEN_VISIT_STATES = ("REGISTERED", "WAITING_FOR_NURSE", "IN_PRE_VITAL", "WAITING_FOR_DOCTOR", "IN_CONSULTATION")


class MergeError(Exception):
    status_code = 409


class MergeInvalid(MergeError):
    status_code = 422


async def _lock(session: AsyncSession, *ids: uuid.UUID) -> dict[uuid.UUID, Patient]:
    rows = (await session.execute(select(Patient).where(Patient.id.in_(ids)).order_by(Patient.id)
                                  .with_for_update().execution_options(populate_existing=True))).scalars().all()
    return {p.id: p for p in rows}


async def _existing_tables(session: AsyncSession) -> set[str]:
    rows = await session.execute(text("SELECT table_name FROM information_schema.columns"
                                      " WHERE table_schema = current_schema() AND column_name = 'patient_id'"))
    return {r[0] for r in rows}


async def preview(session: AsyncSession, source_id: uuid.UUID, target_id: uuid.UUID) -> dict[str, int]:
    """How many rows of each kind would move."""
    present = await _existing_tables(session)
    counts = {}
    for table in MOVED_TABLES:
        if table in present:
            n = await session.scalar(text(f"SELECT count(*) FROM {table} WHERE patient_id = :p"), {"p": source_id})
            if n:
                counts[table] = n
    return counts


async def merge(session: AsyncSession, *, source_id: uuid.UUID, target_id: uuid.UUID, reason: str,
                merged_by: uuid.UUID) -> PatientMerge:
    if not (reason or "").strip():
        raise MergeInvalid("A reason is required")
    if source_id == target_id:
        raise MergeInvalid("Choose two different patients")
    patients = await _lock(session, source_id, target_id)
    source, target = patients.get(source_id), patients.get(target_id)
    if source is None or target is None:
        raise MergeInvalid("Patient not found")
    if source.merged_into_id or target.merged_into_id:
        raise MergeError("One of these records was already merged")
    if not target.is_active:
        raise MergeError("The record to keep is inactive")
    open_visit = await session.scalar(
        text("SELECT 1 FROM visits WHERE patient_id = :p AND status IN :s LIMIT 1")
        .bindparams(bindparam("s", expanding=True)), {"p": source_id, "s": list(OPEN_VISIT_STATES)})
    if open_visit:
        raise MergeError("The duplicate has a visit in progress: finish or cancel it first")

    present = await _existing_tables(session)
    moved: dict[str, list[str]] = {}
    if "patient_allergies" in present:
        off = (await session.execute(text(
            "UPDATE patient_allergies a SET is_active = false WHERE a.patient_id = :s AND a.is_active"
            " AND EXISTS (SELECT 1 FROM patient_allergies t WHERE t.patient_id = :t AND t.is_active"
            " AND lower(t.allergen) = lower(a.allergen)) RETURNING a.id"), {"s": source_id, "t": target_id})).scalars().all()
        if off:
            moved[ALLERGIES_OFF] = [str(i) for i in off]
    for table in MOVED_TABLES:
        if table not in present:
            continue
        ids = (await session.execute(text(f"UPDATE {table} SET patient_id = :t WHERE patient_id = :s RETURNING id"),
                                     {"s": source_id, "t": target_id})).scalars().all()
        if ids:
            moved[table] = [str(i) for i in ids]

    now = datetime.now(timezone.utc)
    source.is_active, source.merged_into_id, source.merged_at = False, target.id, now
    record = PatientMerge(id=uuid.uuid4(), source_patient_id=source.id, target_patient_id=target.id,
                          source_uhid=source.uhid, target_uhid=target.uhid, reason=reason.strip(), moved=moved,
                          status="MERGED", merged_by=merged_by, merged_at=now)
    session.add(record)
    await session.flush()
    return record


async def undo(session: AsyncSession, record: PatientMerge, *, by: uuid.UUID, reason: str) -> PatientMerge:
    if not (reason or "").strip():
        raise MergeInvalid("A reason is required")
    if record.status != "MERGED":
        raise MergeError("This merge was already undone")
    patients = await _lock(session, record.source_patient_id, record.target_patient_id)
    source, target = patients[record.source_patient_id], patients[record.target_patient_id]
    if target.merged_into_id:
        raise MergeError("The kept record was merged again since: undo that merge first")
    present = await _existing_tables(session)
    for table, ids in record.moved.items():
        if table == ALLERGIES_OFF or table not in present or not ids:
            continue
        await session.execute(text(f"UPDATE {table} SET patient_id = :s WHERE patient_id = :t"
                                   f" AND id = ANY(CAST(:ids AS uuid[]))"),
                              {"s": source.id, "t": target.id, "ids": ids})
    if record.moved.get(ALLERGIES_OFF):
        await session.execute(text(
            "UPDATE patient_allergies a SET is_active = true WHERE a.id = ANY(CAST(:ids AS uuid[]))"
            " AND NOT EXISTS (SELECT 1 FROM patient_allergies o WHERE o.patient_id = a.patient_id AND o.is_active"
            " AND lower(o.allergen) = lower(a.allergen))"), {"ids": record.moved[ALLERGIES_OFF]})
    source.is_active, source.merged_into_id, source.merged_at = True, None, None
    record.status, record.undone_by, record.undone_at = "UNDONE", by, datetime.now(timezone.utc)
    record.undo_reason = reason.strip()
    await session.flush()
    return record


async def refuse_if_merged(session: AsyncSession, patient_id: uuid.UUID) -> None:
    """New visits and bookings must not land on a merged record (that would split the history again).

    Takes a share lock on the patient row, so it waits for a merge in progress and then sees its result."""
    row = (await session.execute(select(Patient.merged_into_id).where(Patient.id == patient_id)
                                 .with_for_update(read=True))).first()
    if row is None or row.merged_into_id is None:
        return
    kept = await resolve(session, await session.get(Patient, patient_id))
    raise MergeError(f"This record was merged into UHID {kept.uhid}: use that record")


async def resolve(session: AsyncSession, patient: Patient) -> Patient:
    """Follow ``merged_into_id`` to the record in use (at most a few hops)."""
    seen = set()
    while patient.merged_into_id and patient.id not in seen:
        seen.add(patient.id)
        nxt = await session.get(Patient, patient.merged_into_id)
        if nxt is None:
            break
        patient = nxt
    return patient


__all__ = ["ALLERGIES_OFF", "KEPT_TABLES", "MOVED_TABLES", "MergeError", "MergeInvalid", "merge", "preview",
           "refuse_if_merged", "resolve", "undo"]
