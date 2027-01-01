"""HMS-R047 (A-24): patients book, move and cancel their own appointments from the website or the app.

The booking itself is the desk's: the same slot check, schedule lock, holds, messages and history. This module adds what
only holds for patients: the hospital's rules, whose appointment it is, and limits that keep one phone from taking many slots.
"""
from __future__ import annotations

import uuid
from datetime import date, datetime, time, timedelta, timezone
from typing import Iterable, Optional

from fastapi import HTTPException
from sqlalchemy import exists, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.dependencies import ensure_feature_enabled
from app.models.public.user import Tenant
from app.models.tenant.appointment import Appointment
from app.models.tenant.department import Department
from app.models.tenant.doctor import Doctor
from app.models.tenant.doctor_schedule import DoctorSchedule
from app.models.tenant.facility import Facility
from app.models.tenant.patient import Patient
from app.models.tenant.schedule_disruption import ScheduleDisruption
from app.schemas.online_booking import BookingDoctor, BookingRules, DaySlots, MyAppointment
from app.services import booking_cache, disruptions, hospital_settings, prepayments, tariff, worklist
from app.services.appointment_holds import HOLD_EXPIRED_REASON
from app.services.appointment_status import set_status
from app.services.audit_service import record_audit
from app.services.doctor_availability_service import available_slots, tenant_timezone
from app.services.outbox import EventType, appointment_payload, emit_event
from app.services.patient_auth import patients_for_phone

SETTING_KEY = "online_booking"
REPLACED_REASON = "another time was chosen"
OPEN = ("held", "scheduled", "confirmed")
CHANGEABLE = ("scheduled", "confirmed")
PAST_SHOWN = 20
CLOSED = "Online booking is not open. Please call the hospital."


def _utc(value: datetime) -> datetime:
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def seconds_left(until: datetime) -> int:
    return max(0, int((until - _now()).total_seconds()))


def acting_patient(tenant: Tenant) -> dict:
    """Who the desk's functions and the audit log see: a patient, not a user of the hospital."""
    return {"role": "patient", "tenant_id": str(tenant.id), "tenant_schema": tenant.schema_name}


async def load_rules(session: AsyncSession) -> BookingRules:
    return BookingRules(**(await hospital_settings.get_setting(session, SETTING_KEY) or {}))


async def current_rules(session: AsyncSession, tenant: Tenant) -> BookingRules:
    """The rules, closed when the hospital's plan has no appointments."""
    rules = await load_rules(session)
    if rules.enabled:
        try:
            await ensure_feature_enabled("appointments", acting_patient(tenant), session)
        except HTTPException:
            rules.enabled = False
    if rules.pay_online != "off" and not await prepayments.possible(session, tenant.schema_name):
        rules.pay_online = "off"
    return rules


def require_open(rules: BookingRules) -> None:
    if not rules.enabled:
        raise HTTPException(status_code=409, detail=CLOSED)


# ── what can be booked ───────────────────────────────────────────────────────

def _bookable(today: date):
    return (select(Doctor, Department.name).outerjoin(Department, Department.id == Doctor.department_id).where(
        Doctor.is_active.is_(True), or_(Department.id.is_(None), Department.is_active.is_(True)),
        exists().where(DoctorSchedule.doctor_id == Doctor.id, DoctorSchedule.is_active.is_(True),
                       or_(DoctorSchedule.effective_to.is_(None), DoctorSchedule.effective_to >= today))))


async def require_bookable(session: AsyncSession, rules: BookingRules, doctor_id: uuid.UUID) -> None:
    today = await tariff.tenant_today(session)
    if doctor_id in rules.hidden_doctor_ids or (
            await session.execute(_bookable(today).where(Doctor.id == doctor_id))).first() is None:
        raise HTTPException(status_code=404, detail="This doctor cannot be booked online.")


async def bookable_doctors(session: AsyncSession, schema: str, rules: BookingRules) -> list[BookingDoctor]:
    """Active doctors with a schedule that the hospital offers online, with today's fee in the general plan."""
    key = booking_cache.doctors_key(schema)
    kept = await booking_cache.read(key)
    if kept is None:
        today = await tariff.tenant_today(session)
        rows = (await session.execute(_bookable(today).order_by(Department.name, Doctor.full_name))).all()
        plan = await tariff.visit_plan_id(session, None)
        kept = [BookingDoctor(
            id=d.id, full_name=d.full_name, specialization=d.specialization, qualification=d.qualification,
            department_id=d.department_id, department_name=name,
            consultation_fee=await tariff.consultation_fee(session, d, rate_plan_id=plan, facility_id=None, on=today),
        ).model_dump(mode="json") for d, name in rows]
        await booking_cache.keep(key, kept)
    hidden = {str(i) for i in rules.hidden_doctor_ids}
    return [BookingDoctor(**d) for d in kept if d["id"] not in hidden]


async def _free_slots(session: AsyncSession, schema: str, doctor_id: uuid.UUID, day: date) -> list[str]:
    key, field = booking_cache.slots_key(schema, doctor_id), day.isoformat()
    kept = await booking_cache.read(key, field)
    if kept is None:
        _, slots = await available_slots(session, doctor_id, day, tenant_schema=schema, include_unavailable=False)
        kept = [s.slot_time.isoformat() for s in slots]
        await booking_cache.keep(key, kept, field)
    return kept


async def free_days(session: AsyncSession, schema: str, rules: BookingRules, doctor_id: uuid.UUID, first: date,
                    days: int) -> list[DaySlots]:
    today = await tariff.tenant_today(session)
    earliest = _now() + timedelta(minutes=rules.min_notice_minutes)
    result = []
    for n in range(days):
        day = first + timedelta(days=n)
        if day < today or day > today + timedelta(days=rules.days_ahead):
            continue
        slots = [datetime.fromisoformat(s) for s in await _free_slots(session, schema, doctor_id, day)]
        result.append(DaySlots(day=day, slots=[s for s in slots if s >= earliest]))
    return result


async def check_slot_rules(session: AsyncSession, schema: str, rules: BookingRules, doctor_id: uuid.UUID, slot: datetime) -> date:
    """The hospital's rules for this time; whether it is free is checked when it is booked. The slot's day."""
    await require_bookable(session, rules, doctor_id)
    _, tz = await tenant_timezone(session, schema)
    day = _utc(slot).astimezone(tz).date()
    if _utc(slot) < _now() + timedelta(minutes=rules.min_notice_minutes):
        raise HTTPException(status_code=409, detail="This time is too close to book online. Please call the hospital.")
    if day > await tariff.tenant_today(session) + timedelta(days=rules.days_ahead):
        raise HTTPException(status_code=409, detail="This day is not open for online booking yet.")
    return day


# ── whose it is ──────────────────────────────────────────────────────────────

async def my_patients(session: AsyncSession, phone: str) -> list[Patient]:
    """The active patients of this phone, read now: one added a minute ago counts, one merged away does not."""
    return [p for p in await patients_for_phone(session, phone) if p.is_active and p.merged_into_id is None]


async def my_appointment(session: AsyncSession, phone: str, appointment_id: uuid.UUID) -> Appointment:
    """Locked. Someone else's answers like one that does not exist."""
    ids = [p.id for p in await my_patients(session, phone)]
    appt = await session.scalar(select(Appointment).where(
        Appointment.id == appointment_id, Appointment.patient_id.in_(ids)).with_for_update())
    if appt is None:
        raise HTTPException(status_code=404, detail="Appointment not found")
    return appt


async def prepare_hold(session: AsyncSession, schema: str, rules: BookingRules, phone: str, patient_id: uuid.UUID,
                       doctor_id: uuid.UUID, slot: datetime) -> None:
    """Everything that is checked before the slot is held; releases the phone's earlier hold."""
    day = await check_slot_rules(session, schema, rules, doctor_id, slot)
    patients = await my_patients(session, phone)
    if patient_id not in {p.id for p in patients}:
        raise HTTPException(status_code=404, detail="Patient not found")
    # Requests of one phone go one after the other, or two at once would both pass the limits below.
    await session.execute(select(Patient.id).where(Patient.id.in_([p.id for p in patients]))
                          .order_by(Patient.id).with_for_update(key_share=True))
    now = _now()
    mine = list(await session.scalars(select(Appointment).where(
        Appointment.patient_id.in_([p.id for p in patients]), Appointment.status.in_(OPEN)).with_for_update()))
    for appt in [a for a in mine if a.status == "held" and a.channel in ("web", "app")]:
        mine.remove(appt)
        set_status(session, appt, "cancelled", None, REPLACED_REASON)
        emit_event(session, EventType.APPOINTMENT_CANCELLED, ("appointment", appt.id),
                   {**appointment_payload(appt), "previous_status": "held"})
    upcoming = [a for a in mine if _utc(a.slot_time) > now]
    _, tz = await tenant_timezone(session, schema)
    if any(a.patient_id == patient_id and a.doctor_id == doctor_id and _utc(a.slot_time).astimezone(tz).date() == day
           for a in upcoming):
        raise HTTPException(status_code=409, detail="This patient already has an appointment with this doctor on that day.")
    if len(upcoming) >= settings.BOOKING_MAX_OPEN_PER_PHONE:
        raise HTTPException(status_code=409, detail=f"This phone already has {len(upcoming)} appointments to come. "
                                                    "Cancel one, or call the hospital.")
    await session.flush()


async def unavailable_doctor(session: AsyncSession, appts: Iterable[Appointment]) -> set[uuid.UUID]:
    """Appointments whose doctor is away and that nobody has moved or cancelled yet (A-12)."""
    waiting = {a.id: a for a in appts if a.disruption_id and a.status in CHANGEABLE
               and a.disruption_reply not in disruptions.RESOLVED}
    found = await worklist.load(session, ScheduleDisruption, (a.disruption_id for a in waiting.values()))
    return {i for i, a in waiting.items() if (d := found.get(a.disruption_id)) is not None
            and d.cancelled_at is None and d.disruption_type in ("block", "leave")}


def _change_until(appt: Appointment, rules: BookingRules, unavailable: bool) -> datetime:
    return _utc(appt.slot_time) - (timedelta(0) if unavailable else timedelta(hours=rules.change_until_hours))


async def require_changeable(session: AsyncSession, appt: Appointment, rules: BookingRules) -> bool:
    """Refuses a change that is too late or not allowed; whether the doctor is away."""
    require_open(rules)
    if appt.status not in CHANGEABLE:
        raise HTTPException(status_code=409, detail="This appointment can no longer be changed.")
    unavailable = appt.id in await unavailable_doctor(session, [appt])
    if _now() > _change_until(appt, rules, unavailable):
        raise HTTPException(status_code=409, detail="It is too late to change this online. Please call the hospital.")
    return unavailable


def audit(session: AsyncSession, tenant: Tenant, appt: Appointment, action: str, **value) -> None:
    record_audit(session, current_user=acting_patient(tenant), action=action, resource_type="appointment",
                 resource_id=appt.id, patient_id=appt.patient_id,
                 new_value={k: v.isoformat() if isinstance(v, datetime) else v for k, v in value.items()})


# ── what the patient sees ────────────────────────────────────────────────────

async def describe(session: AsyncSession, schema: str, appts: list[Appointment], rules: BookingRules) -> list[MyAppointment]:
    patients = await worklist.load(session, Patient, (a.patient_id for a in appts))
    doctors = await worklist.load(session, Doctor, (a.doctor_id for a in appts))
    departments = await worklist.load(session, Department, (a.department_id for a in appts))
    places = await worklist.load(session, Facility, (a.facility_id for a in appts))
    away, now = await unavailable_doctor(session, appts), _now()
    payments = await prepayments.of(session, (a.id for a in appts))
    result = []
    for a in appts:
        until = _change_until(a, rules, a.id in away)
        changeable = rules.enabled and a.status in CHANGEABLE and now <= until
        department, place, doctor = departments.get(a.department_id), places.get(a.facility_id), doctors.get(a.doctor_id)
        money = payments.get(a.id)
        paid = money is not None and money.paid_at is not None
        back = paid and money.status in ("to_return", "returning", "returned")
        to_pay = (await prepayments.fee_to_pay(session, schema, a)
                  if a.status == "held" and not paid and rules.pay_online != "off" else None)
        result.append(MyAppointment(
            id=a.id, status=a.status, slot_time=_utc(a.slot_time), expected_time=a.expected_time, hold_expires_at=a.hold_expires_at,
            hold_seconds_left=seconds_left(a.hold_expires_at) if a.status == "held" and a.hold_expires_at else None,
            patient_id=a.patient_id, patient_first_name=patients[a.patient_id].first_name,
            doctor_id=a.doctor_id, doctor_name=doctor.full_name if doctor else "",
            department_name=department.name if department else None, place=place.name if place else None,
            doctor_unavailable=a.id in away, can_change=changeable, change_until=until if changeable else None,
            to_pay=to_pay or None, paid_online=money.amount if paid else None, to_return=prepayments.left(money) if back else None,
            returned=paid and money.status == "returned"))
    return result


async def my_appointments(session: AsyncSession, schema: str, phone: str) -> tuple[list[Appointment], list[Appointment]]:
    """To come (today's included), soonest first, and the latest past ones. Holds that came to nothing are left out."""
    ids = [p.id for p in await my_patients(session, phone)]
    if not ids:
        return [], []
    _, tz = await tenant_timezone(session, schema)
    start = datetime.combine(await tariff.tenant_today(session), time.min, tz).astimezone(timezone.utc)
    mine = select(Appointment).where(
        Appointment.patient_id.in_(ids),
        or_(Appointment.status != "held", Appointment.hold_expires_at > _now()),
        func.coalesce(Appointment.cancel_reason, "").not_in((HOLD_EXPIRED_REASON, REPLACED_REASON)))
    upcoming = list(await session.scalars(mine.where(
        Appointment.slot_time >= start, Appointment.status.in_((*OPEN, "checked_in"))).order_by(Appointment.slot_time)))
    past = list(await session.scalars(mine.where(
        or_(Appointment.slot_time < start, Appointment.status.not_in((*OPEN, "checked_in"))))
        .order_by(Appointment.slot_time.desc()).limit(PAST_SHOWN)))
    return upcoming, past
