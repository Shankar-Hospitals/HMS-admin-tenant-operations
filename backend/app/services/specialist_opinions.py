"""A-64: specialist opinions — another doctor reviews, the visit's doctor keeps the patient.

* The visit's doctor asks a doctor, or a department (the first of its doctors to act takes it), a question. The
  visit stays IN_CONSULTATION and stays theirs. The specialist reads the visit but writes only the opinion.
* The specialist answers from the reports, or replies that they need to **see the patient** (``visit_needed``, routine
  or urgent). Either way the signed reply goes to the visit's doctor first (decision 28 Dec).
* The signed reply (ANSWERED) is never changed. It goes to the visit's *current* doctor, so it follows a hand-over.
  That doctor writes the prescription and closes the visit; the visit cannot be completed while an opinion is awaited
  or unread (``check_ready_to_complete``).
* Seeing the specialist is then a new visit, arranged at reception like any other: a walk-in token, an appointment for
  later, or for an urgent patient a token with urgent priority. The new visit carries the specialist's normal fee, and
  reception decides whether it is paid before or after. Reception's list (``reception_list``) drops a patient once
  that visit or appointment exists, or once the patient declines.
* ``review_fee`` (a hospital setting, default 0) is charged for an answer from the reports, by reception. A reply that
  sends the patient to the specialist is not charged, because the new visit is.

Lock order: the visit, then the opinion (``locked``), everywhere; completing the visit locks the same visit row first.
"""
from __future__ import annotations

import hashlib
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any, Iterable

from sqlalchemy import and_, exists, not_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased, selectinload

from app.core.prescription_pdf_service import registration_line
from app.models.tenant.appointment import Appointment
from app.models.tenant.consultation import Consultation
from app.models.tenant.department import Department
from app.models.tenant.doctor import Doctor
from app.models.tenant.lab_order import LabOrder, LabResult
from app.models.tenant.patient import Patient
from app.models.tenant.prescription import Prescription
from app.models.tenant.specialist_opinion import SpecialistOpinion, SpecialistOpinionFile
from app.models.tenant.visit import Visit, VisitStatus
from app.services import certificates, hospital_settings
from app.services.document_storage import LocalFileDocumentStorage
from app.services.invoice_lines import LineInput, add_lines, consultation_line, open_visit_bill, visit_has_line
from app.services.prescription_clinical import clinical_sections
from app.services.tariff import money, tenant_today

OPEN = ("REQUESTED",)
MAX_FILES = 10
MAX_FILE_BYTES = 10 * 1024 * 1024
LAB_VISIBLE = ("verified", "completed")   # like the visit's own doctor, only verified results
file_storage = LocalFileDocumentStorage("opinions")


class OpinionError(ValueError):
    status_code = 409


class OpinionInvalid(OpinionError):
    status_code = 422


class OpinionForbidden(OpinionError):
    status_code = 403


class OpinionNotFound(OpinionError):
    status_code = 404


def _now() -> datetime:
    return datetime.now(timezone.utc)


# ── who may do what ──────────────────────────────────────────────────────────

def is_main_doctor(visit: Visit, doctor: Doctor) -> bool:
    return visit.doctor_id == doctor.id


def is_asked(opinion: SpecialistOpinion, visit: Visit, doctor: Doctor) -> bool:
    """The doctor who was asked, or any other doctor of the asked department while nobody has taken it."""
    if is_main_doctor(visit, doctor):
        return False
    if opinion.to_doctor_id is not None:
        return opinion.to_doctor_id == doctor.id
    return doctor.department_id is not None and opinion.to_department_id == doctor.department_id


async def locked(session: AsyncSession, opinion_id: uuid.UUID) -> tuple[SpecialistOpinion, Visit]:
    """The opinion and its visit, both locked, visit first."""
    visit_id = await session.scalar(select(SpecialistOpinion.visit_id).where(SpecialistOpinion.id == opinion_id))
    if visit_id is None:
        raise OpinionNotFound("Opinion request not found")
    visit = await session.scalar(select(Visit).where(Visit.id == visit_id).with_for_update()
                                 .execution_options(populate_existing=True))
    opinion = await session.scalar(select(SpecialistOpinion).where(SpecialistOpinion.id == opinion_id)
                                   .with_for_update().execution_options(populate_existing=True))
    return opinion, visit


def _require_open(opinion: SpecialistOpinion, visit: Visit) -> None:
    if opinion.status not in OPEN:
        raise OpinionError(f"The request is already {opinion.status.lower()}")
    if visit.status != VisitStatus.IN_CONSULTATION.value:
        raise OpinionError("The visit is no longer in consultation")


def _as_specialist(opinion: SpecialistOpinion, visit: Visit, doctor: Doctor) -> None:
    """Checks the doctor was asked and takes a department request for them."""
    if not is_asked(opinion, visit, doctor):
        raise OpinionForbidden("This opinion was not asked of you")
    _require_open(opinion, visit)
    opinion.to_doctor_id = doctor.id


def _as_main_doctor(visit: Visit, doctor: Doctor | None) -> None:
    """``doctor`` is None for a hospital admin."""
    if doctor is not None and not is_main_doctor(visit, doctor):
        raise OpinionForbidden("This visit is not assigned to your doctor")


# ── the visit's doctor ───────────────────────────────────────────────────────

async def request(session: AsyncSession, visit: Visit, doctor: Doctor, *, to_doctor_id: uuid.UUID | None,
                  to_department_id: uuid.UUID | None, question: str, urgency: str) -> SpecialistOpinion:
    """``visit`` must be locked."""
    _as_main_doctor(visit, doctor)
    if visit.status != VisitStatus.IN_CONSULTATION.value:
        raise OpinionError("An opinion can be asked only while the patient is in consultation")
    if to_doctor_id is not None:
        target = await session.get(Doctor, to_doctor_id)
        if target is None or not target.is_active:
            raise OpinionInvalid("Doctor not found or inactive")
        if target.id == doctor.id:
            raise OpinionInvalid("Ask another doctor")
        same = SpecialistOpinion.to_doctor_id == to_doctor_id
    else:
        if await session.get(Department, to_department_id) is None:
            raise OpinionInvalid("Department not found")
        if await session.scalar(select(Doctor.id).where(Doctor.department_id == to_department_id, Doctor.id != doctor.id,
                                                        Doctor.is_active.is_(True)).limit(1)) is None:
            raise OpinionInvalid("No other doctor works in this department")
        same = and_(SpecialistOpinion.to_department_id == to_department_id, SpecialistOpinion.to_doctor_id.is_(None))
    if await session.scalar(select(SpecialistOpinion.id).where(
            SpecialistOpinion.visit_id == visit.id, SpecialistOpinion.status.in_(OPEN), same).limit(1)):
        raise OpinionError("You have already asked them about this visit")
    opinion = SpecialistOpinion(
        id=uuid.uuid4(), visit_id=visit.id, patient_id=visit.patient_id, from_doctor_id=doctor.id,
        to_doctor_id=to_doctor_id, to_department_id=to_department_id, question=question, urgency=urgency,
        status="REQUESTED", fee=Decimal("0"), billing_status="NONE")
    session.add(opinion)
    await session.flush()
    return opinion


def check_file(data: bytes) -> tuple[str, str]:
    if not data:
        raise OpinionInvalid("The file is empty")
    if len(data) > MAX_FILE_BYTES:
        raise OpinionInvalid("The file is larger than 10 MB")
    try:
        content_type, ext = certificates.sniff(data)
        if content_type != "application/pdf":
            certificates.verify_image(data)
    except certificates.SignedFileError as exc:
        raise OpinionInvalid(str(exc)) from exc
    return content_type, ext


async def attach_file(session: AsyncSession, opinion: SpecialistOpinion, visit: Visit, doctor: Doctor, *, label: str,
                      content_type: str, ext: str, data: bytes) -> SpecialistOpinionFile:
    _as_main_doctor(visit, doctor)
    _require_open(opinion, visit)
    if len(await files(session, opinion.id)) >= MAX_FILES:
        raise OpinionError(f"A request can have {MAX_FILES} files")
    digest = hashlib.sha256(data).hexdigest()
    row = SpecialistOpinionFile(id=uuid.uuid4(), opinion_id=opinion.id, label=label, content_type=content_type,
                                size_bytes=len(data), file_key=f"{opinion.id}/{digest}.{ext}", sha256=digest,
                                uploaded_by=doctor.user_id)
    session.add(row)
    await session.flush()
    return row


async def files(session: AsyncSession, opinion_id: uuid.UUID) -> list[SpecialistOpinionFile]:
    return list((await session.scalars(select(SpecialistOpinionFile).where(
        SpecialistOpinionFile.opinion_id == opinion_id).order_by(SpecialistOpinionFile.created_at))).all())


def read_file(row: SpecialistOpinionFile) -> bytes:
    data = file_storage.read(row.file_key)
    if hashlib.sha256(data).hexdigest() != row.sha256:
        raise OSError("Stored file does not match its checksum")
    return data


def _close(opinion: SpecialistOpinion, status: str, by: uuid.UUID, reason: str) -> None:
    opinion.status, opinion.closed_at, opinion.closed_by, opinion.close_reason = status, _now(), by, reason


def cancel(opinion: SpecialistOpinion, visit: Visit, doctor: Doctor | None, *, by: uuid.UUID, reason: str) -> None:
    """Always possible while open, so a silent specialist never stops the visit from closing."""
    _as_main_doctor(visit, doctor)
    if opinion.status not in OPEN:
        raise OpinionError(f"The request is already {opinion.status.lower()}")
    _close(opinion, "CANCELLED", by, reason)


def mark_read(opinion: SpecialistOpinion, visit: Visit, doctor: Doctor | None, *, by: uuid.UUID) -> None:
    _as_main_doctor(visit, doctor)
    if opinion.status != "ANSWERED":
        raise OpinionError("There is no opinion to read yet")
    if opinion.read_at is None:
        opinion.read_at, opinion.read_by = _now(), by


# ── the specialist ───────────────────────────────────────────────────────────

async def fees(session: AsyncSession) -> dict[str, Decimal]:
    raw = await hospital_settings.get_setting(session, hospital_settings.OPINION_FEES)
    return {"review_fee": money(raw.get("review_fee"))}


def _write(opinion: SpecialistOpinion, text: dict[str, Any]) -> None:
    for field in ("findings", "advice", "suggested_medicines"):
        setattr(opinion, field, text.get(field) or None)
    opinion.visit_needed = text.get("visit_needed")


def save_draft(opinion: SpecialistOpinion, visit: Visit, doctor: Doctor, text: dict[str, Any]) -> None:
    _as_specialist(opinion, visit, doctor)
    _write(opinion, text)


async def sign(session: AsyncSession, opinion: SpecialistOpinion, visit: Visit, doctor: Doctor,
               text: dict[str, Any]) -> None:
    _as_specialist(opinion, visit, doctor)
    _write(opinion, text)
    if opinion.visit_needed is None:
        fee = (await fees(session))["review_fee"]
        opinion.fee, opinion.billing_status = fee, "UNBILLED" if fee > 0 else "NONE"
    opinion.status, opinion.signed_at, opinion.signed_by = "ANSWERED", _now(), doctor.user_id
    opinion.signed_name = doctor.full_name
    opinion.signed_registration = registration_line(doctor.registration_number, doctor.registration_council)
    await session.flush()


def decline(opinion: SpecialistOpinion, visit: Visit, doctor: Doctor, *, reason: str) -> None:
    """The specialist cannot answer; the visit's doctor can ask someone else."""
    _as_specialist(opinion, visit, doctor)
    _close(opinion, "DECLINED", doctor.user_id, reason)


# ── reception ────────────────────────────────────────────────────────────────

async def bill(session: AsyncSession, opinion: SpecialistOpinion, visit: Visit, *, by: uuid.UUID):
    """Adds the report review fee to the visit bill."""
    if opinion.billing_status != "UNBILLED":
        raise OpinionError("There is nothing to bill for this opinion")
    if visit.status == VisitStatus.CANCELLED.value:
        raise OpinionError("The visit is cancelled")
    ref = f"opinion:{opinion.id}"
    if await visit_has_line(session, visit.id, "consultation", ref):
        raise OpinionError("This opinion is already on the bill")
    doctor = await session.get(Doctor, opinion.to_doctor_id)
    base = await consultation_line(session, doctor, opinion.fee)   # the specialist's SAC code and GST rate
    invoice = await open_visit_bill(session, visit)
    [line] = await add_lines(session, invoice, [LineInput(
        description=f"Specialist report review — Dr. {doctor.full_name}", rate=base.rate, gst_rate=base.gst_rate,
        hsn_sac=base.hsn_sac, service_id=base.service_id, source="consultation", source_ref=ref,
        details={"opinion_id": str(opinion.id)})])
    opinion.billing_status, opinion.billed_at, opinion.billed_by = "BILLED", _now(), by
    opinion.invoice_line_id = line.id
    if visit.billing_started_at is None:
        visit.billing_started_at = opinion.billed_at
    await session.flush()
    return invoice, line


def patient_declines(opinion: SpecialistOpinion, *, reason: str) -> None:
    """The patient does not want to see the specialist."""
    if opinion.status != "ANSWERED" or opinion.visit_needed is None:
        raise OpinionError("The specialist has not asked to see this patient")
    if opinion.visit_declined_reason:
        raise OpinionError("This is already recorded")
    opinion.visit_declined_reason = reason


def _visit_arranged():
    """The patient has a visit or a booking with the specialist, made after the reply was signed."""
    later, booked = aliased(Visit), Appointment
    return or_(
        exists().where(later.patient_id == SpecialistOpinion.patient_id,
                       later.doctor_id == SpecialistOpinion.to_doctor_id,
                       later.created_at > SpecialistOpinion.signed_at, later.status != VisitStatus.CANCELLED.value),
        exists().where(booked.patient_id == SpecialistOpinion.patient_id,
                       booked.doctor_id == SpecialistOpinion.to_doctor_id,
                       booked.created_at > SpecialistOpinion.signed_at,
                       booked.status.not_in(("cancelled", "no_show"))))


async def reception_list(session: AsyncSession, facility_id: uuid.UUID) -> list[dict[str, Any]]:
    """Report review fees to bill, and patients to send to the specialist: for 24 hours after their doctor closed the
    case. An urgent one is listed earlier, not ``ready`` yet, so reception can keep the patient close."""
    to_bill = SpecialistOpinion.billing_status == "UNBILLED"
    to_see = and_(
        SpecialistOpinion.visit_needed.is_not(None), SpecialistOpinion.visit_declined_reason.is_(None),
        or_(Visit.closed_at >= _now() - timedelta(hours=24),
            and_(Visit.closed_at.is_(None), SpecialistOpinion.visit_needed == "urgent")),
        not_(_visit_arranged()))
    rows = (await session.execute(
        select(SpecialistOpinion, Visit.closed_at, Doctor.full_name).join(Visit, Visit.id == SpecialistOpinion.visit_id)
        .outerjoin(Doctor, Doctor.id == Visit.doctor_id)
        .where(Visit.facility_id == facility_id, Visit.status != VisitStatus.CANCELLED.value,
               SpecialistOpinion.status == "ANSWERED", or_(to_bill, to_see))
        .order_by(SpecialistOpinion.signed_at).limit(200))).all()
    by_opinion = await names(session, [o for o, *_ in rows])
    items = []
    for opinion, closed_at, main_doctor in rows:   # one row is one kind: a reply that needs a visit has no fee
        n = by_opinion[opinion.id]
        items.append({
            "id": opinion.id, "visit_id": opinion.visit_id, "patient_id": opinion.patient_id,
            "kind": "see_specialist" if opinion.visit_needed else "to_bill", "patient_name": n["patient_name"],
            "uhid": n["uhid"], "doctor_id": opinion.to_doctor_id, "doctor_name": n["to_doctor_name"],
            "department_id": n["to_department_id"], "department_name": n["to_department_name"],
            "main_doctor_name": main_doctor, "visit_needed": opinion.visit_needed, "ready": closed_at is not None,
            "fee": opinion.fee})
    return sorted(items, key=lambda i: i["visit_needed"] != "urgent")


# ── reading ──────────────────────────────────────────────────────────────────

async def names(session: AsyncSession, opinions: Iterable[SpecialistOpinion]) -> dict[uuid.UUID, dict[str, Any]]:
    opinions = list(opinions)
    if not opinions:
        return {}

    async def by_id(model, ids):
        return {row.id: row for row in (await session.scalars(select(model).where(model.id.in_(ids - {None})))).all()}

    patients = await by_id(Patient, {o.patient_id for o in opinions})
    doctors = await by_id(Doctor, {o.from_doctor_id for o in opinions} | {o.to_doctor_id for o in opinions})
    departments = await by_id(Department, {o.to_department_id for o in opinions}
                              | {d.department_id for d in doctors.values()})
    out = {}
    for o in opinions:
        patient, to = patients.get(o.patient_id), doctors.get(o.to_doctor_id)
        department = departments.get(to.department_id if to else o.to_department_id)
        out[o.id] = {
            "patient_name": " ".join(p for p in (patient.first_name, patient.last_name) if p) if patient else None,
            "uhid": patient.uhid if patient else None,
            "from_doctor_name": doctors[o.from_doctor_id].full_name if o.from_doctor_id in doctors else None,
            "to_doctor_name": to.full_name if to else None,
            "to_department_id": department.id if department else None,
            "to_department_name": department.name if department else None}
    return out


async def present(session: AsyncSession, opinions: Iterable[SpecialistOpinion], schema) -> list:
    opinions = list(opinions)
    joined = await names(session, opinions)
    for n in joined.values():
        n.pop("to_department_id")   # the item keeps what was asked: a doctor, or a department
    return [schema.model_validate(o).model_copy(update=joined[o.id]) for o in opinions]


async def incoming(session: AsyncSession, doctor: Doctor) -> list[SpecialistOpinion]:
    """Asked of this doctor or their department: open ones, urgent first, then those answered in the last 7 days."""
    asked = SpecialistOpinion.to_doctor_id == doctor.id
    if doctor.department_id is not None:
        asked = or_(asked, and_(SpecialistOpinion.to_doctor_id.is_(None),
                                SpecialistOpinion.to_department_id == doctor.department_id))
    rows = (await session.scalars(
        select(SpecialistOpinion).join(Visit, Visit.id == SpecialistOpinion.visit_id)
        .where(asked, Visit.doctor_id.is_distinct_from(doctor.id), or_(
            and_(SpecialistOpinion.status.in_(OPEN), Visit.status == VisitStatus.IN_CONSULTATION.value),
            and_(SpecialistOpinion.status == "ANSWERED", SpecialistOpinion.signed_at >= _now() - timedelta(days=7))))
        .order_by(SpecialistOpinion.created_at).limit(200))).all()
    return sorted(rows, key=lambda o: (o.status == "ANSWERED", o.urgency != "urgent"))


async def awaiting_main_doctor(session: AsyncSession, doctor: Doctor) -> list[SpecialistOpinion]:
    """For the visit's doctor: everything on their open visits that is awaited, unread or declined."""
    return list((await session.scalars(
        select(SpecialistOpinion).join(Visit, Visit.id == SpecialistOpinion.visit_id)
        .where(Visit.doctor_id == doctor.id, Visit.status == VisitStatus.IN_CONSULTATION.value, or_(
            SpecialistOpinion.status.in_((*OPEN, "DECLINED")),
            and_(SpecialistOpinion.status == "ANSWERED", SpecialistOpinion.read_at.is_(None))))
        .order_by(SpecialistOpinion.created_at).limit(200))).all())


async def for_visits(session: AsyncSession, visit_ids: Iterable[uuid.UUID]) -> list[SpecialistOpinion]:
    return list((await session.scalars(select(SpecialistOpinion).where(SpecialistOpinion.visit_id.in_(visit_ids))
                                       .order_by(SpecialistOpinion.created_at))).all())


async def case(session: AsyncSession, visit: Visit) -> dict[str, Any]:
    """The visit for the specialist to read: saved notes, vitals, allergies, medicines and verified lab results."""
    patient = await session.get(Patient, visit.patient_id)
    notes = await session.scalar(select(Consultation.notes).where(Consultation.visit_id == visit.id))
    prescription = await session.scalar(select(Prescription).options(selectinload(Prescription.items))
                                        .where(Prescription.visit_id == visit.id))
    today = await tenant_today(session)
    dob = patient.dob if patient else None
    labs = []
    for order in (await session.scalars(select(LabOrder).where(LabOrder.visit_id == visit.id)
                                        .order_by(LabOrder.ordered_at))).all():
        result = await session.scalar(select(LabResult).where(LabResult.lab_order_id == order.id)) \
            if order.status in LAB_VISIBLE else None
        labs.append({"id": str(order.id), "status": order.status, "tests": order.tests or [],
                     "results": result.results if result else None, "notes": result.notes if result else None,
                     "critical_flags": result.critical_flags if result else None,
                     "has_report": bool(result and result.report_url)})
    return {
        "patient": {"name": " ".join(p for p in (patient.first_name, patient.last_name) if p) if patient else None,
                    "uhid": visit.uhid, "gender": patient.gender if patient else None,
                    "age": today.year - dob.year - ((today.month, today.day) < (dob.month, dob.day)) if dob else None},
        "clinical": await clinical_sections(session, visit),
        "notes": notes,
        "medicines": [{f: getattr(item, f) for f in ("medicine", "strength", "dose", "route", "frequency", "duration",
                                                     "instructions")}
                      for item in (prescription.items if prescription else [])],
        "prescription_instructions": prescription.instructions if prescription else None,
        "lab_orders": labs,
    }


async def check_ready_to_complete(session: AsyncSession, visit: Visit) -> None:
    """Called with the visit locked: the case is not closed while an opinion is awaited or unread."""
    for opinion in await for_visits(session, [visit.id]):
        if opinion.status not in OPEN and not (opinion.status == "ANSWERED" and opinion.read_at is None):
            continue
        n = (await names(session, [opinion]))[opinion.id]
        who = f"Dr. {n['to_doctor_name']}" if n["to_doctor_name"] else n["to_department_name"] or "the specialist"
        if opinion.status in OPEN:
            raise OpinionError(f"The opinion from {who} is still awaited. Wait for it, or cancel the request first.")
        raise OpinionError(f"Read the opinion from {who} and mark it as read first.")
