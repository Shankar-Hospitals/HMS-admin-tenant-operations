"""HMS-R047 (A-24): online booking under ``/api/public/v1/{tenant_slug}/...``.

Open to all (rate limited per address): ``booking``, ``doctors``, ``doctors/{id}/slots``.
Signed in with a phone code: ``me/patients``, ``me/appointments`` and below it ``holds``, ``{id}/confirm``, ``move``, ``cancel``,
``payment`` and ``payment/check``.
With the link from a message, without signing in: ``appointment-links/{token}`` and below it ``move`` and ``cancel``.

A time is held for a signed-in phone only, so nobody can block a doctor's day without a phone that receives codes.
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import date
from typing import Annotated, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.public.v1.deps import current_patient, enforce_limit, public_session, public_tenant
from app.api.public.v1.patient_auth import PatientChoice
from app.api.v1.appointments import _create_appointment, cancel_appointment, confirm_hold, reschedule_appointment
from app.api.v1.patients import register
from app.core.config import settings
from app.core.rate_limit import client_ip
from app.models.public.user import Tenant
from app.models.tenant.appointment import Appointment
from app.schemas.appointment import AppointmentCancel, AppointmentCreate, AppointmentReschedule
from app.schemas.online_booking import (
    BookingDoctor, BookingInfo, CancelRequest, DaySlots, HoldRequest, MoveRequest, MyAppointment, MyAppointments, OnlinePatientCreate,
    PaymentOrder,
)
from app.schemas.patient import PatientCreate
from app.services import booking_cache, consent, disruptions, online_booking as booking, prepayments, tariff
from app.services.appointment_links import AppointmentLinkError, read_token
from app.services.patient_auth import active_session, phone_key
from app.websocket.manager import ws_manager

router = APIRouter(prefix="/{tenant_slug}", tags=["public-booking"])
HOUR = 3600
CANCELLED_ONLINE = "cancelled online by the patient"

TenantDep = Annotated[Tenant, Depends(public_tenant)]
SessionDep = Annotated[AsyncSession, Depends(public_session)]


@dataclass
class Visitor:
    """A signed-in phone."""
    phone: str


async def visitor(payload: Annotated[dict, Depends(current_patient)], session: SessionDep) -> Visitor:
    signed_in = await active_session(session, uuid.UUID(str(payload["sub"])))
    if signed_in is None:
        raise HTTPException(status_code=401, detail="Sign in required")
    return Visitor(phone=signed_in.phone)


VisitorDep = Annotated[Visitor, Depends(visitor)]


async def _limit(tenant: Tenant, request: Request, identity: str) -> None:
    """Every write counts. Without Redis nothing can be counted, so nothing is written."""
    await enforce_limit("booking_ip", f"{tenant.id}:{client_ip(request)}", settings.BOOKING_LIMIT_PER_IP, HOUR, fail_open=False)
    await enforce_limit("booking_who", f"{tenant.id}:{identity}", settings.BOOKING_LIMIT_PER_PHONE, HOUR, fail_open=False)


async def _answer(session: AsyncSession, tenant: Tenant, appt_id: uuid.UUID, *doctors: uuid.UUID) -> MyAppointment:
    appt = await session.scalar(select(Appointment).where(Appointment.id == appt_id).execution_options(populate_existing=True))
    await booking_cache.drop(*(booking_cache.slots_key(tenant.schema_name, d) for d in {appt.doctor_id, *doctors}))
    return (await booking.describe(session, tenant.schema_name, [appt], await booking.current_rules(session, tenant)))[0]


# ── open to all ──────────────────────────────────────────────────────────────

@router.get("/booking", response_model=BookingInfo)
async def booking_info(tenant: TenantDep, session: SessionDep):
    rules = await booking.current_rules(session, tenant)
    return BookingInfo(hospital_name=tenant.hospital_name, logo_url=tenant.logo_url, contact_phone=tenant.contact_phone,
                       timezone=tenant.timezone, open=rules.enabled, days_ahead=rules.days_ahead,
                       change_until_hours=rules.change_until_hours, today=await tariff.tenant_today(session), pay_online=rules.pay_online)


@router.get("/doctors", response_model=list[BookingDoctor])
async def doctors(tenant: TenantDep, session: SessionDep):
    rules = await booking.current_rules(session, tenant)
    return await booking.bookable_doctors(session, tenant.schema_name, rules) if rules.enabled else []


@router.get("/doctors/{doctor_id}/slots", response_model=list[DaySlots])
async def free_slots(doctor_id: uuid.UUID, tenant: TenantDep, session: SessionDep,
                     first_day: Optional[date] = Query(None, alias="from", description="Today when left out"),
                     days: int = Query(7, ge=1, le=14)):
    """Free times by day. Days outside the booking window are left out; a day without free times has none listed."""
    rules = await booking.current_rules(session, tenant)
    booking.require_open(rules)
    await booking.require_bookable(session, rules, doctor_id)
    return await booking.free_days(session, tenant.schema_name, rules, doctor_id,
                                   first_day or await tariff.tenant_today(session), days)


# ── signed in ────────────────────────────────────────────────────────────────

@router.post("/me/patients", response_model=PatientChoice, status_code=status.HTTP_201_CREATED)
async def add_patient(body: OnlinePatientCreate, request: Request, tenant: TenantDep, session: SessionDep, who: VisitorDep):
    """A new patient with this phone. Refresh the sign-in afterwards to use the other patient routes for them."""
    booking.require_open(await booking.current_rules(session, tenant))
    await _limit(tenant, request, phone_key(who.phone))
    known = await booking.my_patients(session, who.phone)
    if any((p.first_name.casefold(), (p.last_name or "").casefold()) == (body.first_name.casefold(), body.last_name.casefold()) for p in known):
        raise HTTPException(status_code=409, detail="This phone already has a patient with this name. Choose them from the list.")
    if len(known) >= settings.BOOKING_MAX_PATIENTS_PER_PHONE:
        raise HTTPException(status_code=409, detail="This phone has too many patients. Please register at the hospital.")
    if body.dob is not None and body.dob > await tariff.tenant_today(session):
        raise HTTPException(status_code=422, detail="The birth date is in the future.")
    if body.consent is None and await consent.current_notice(session) is not None:
        raise HTTPException(status_code=409, detail="Please read and answer the privacy notice first.")
    patient = await register(
        PatientCreate(**body.model_dump(exclude={"consent"}), phone=who.phone, override_duplicate=True, consent=body.consent),
        session, booking.acting_patient(tenant), channel="public")
    return PatientChoice(id=patient.id, first_name=patient.first_name, uhid=patient.uhid)


@router.get("/me/appointments", response_model=MyAppointments)
async def my_appointments(tenant: TenantDep, session: SessionDep, who: VisitorDep):
    rules = await booking.current_rules(session, tenant)
    upcoming, past = await booking.my_appointments(session, tenant.schema_name, who.phone)
    return MyAppointments(upcoming=await booking.describe(session, tenant.schema_name, upcoming, rules), past=await booking.describe(session, tenant.schema_name, past, rules))


@router.post("/me/appointments/holds", response_model=MyAppointment, status_code=status.HTTP_201_CREATED)
async def hold(body: HoldRequest, request: Request, tenant: TenantDep, session: SessionDep, who: VisitorDep):
    """Keeps the time for ``APPOINTMENT_HOLD_MINUTES`` until it is confirmed. A phone has one hold: a new one frees the last."""
    rules = await booking.current_rules(session, tenant)
    booking.require_open(rules)
    await _limit(tenant, request, phone_key(who.phone))
    await booking.prepare_hold(session, tenant.schema_name, rules, who.phone, body.patient_id, body.doctor_id, body.slot_time)
    if (await consent.consent_status(session, body.patient_id))["needs_consent"]:
        raise HTTPException(status_code=409, detail="Please read and answer the privacy notice first.")
    created = await _create_appointment(
        AppointmentCreate(patient_id=body.patient_id, doctor_id=body.doctor_id, slot_time=body.slot_time, channel=body.channel, appt_type="opd"),
        session, booking.acting_patient(tenant), hold=True)
    return await _answer(session, tenant, created.id)


@router.post("/me/appointments/{appointment_id}/confirm", response_model=MyAppointment)
async def confirm(appointment_id: uuid.UUID, tenant: TenantDep, session: SessionDep, who: VisitorDep):
    """Books the held time; the confirmation message goes out. Asking twice books once."""
    rules = await booking.current_rules(session, tenant)
    booking.require_open(rules)
    appt = await booking.my_appointment(session, who.phone, appointment_id)
    if appt.status in booking.CHANGEABLE:
        return await _answer(session, tenant, appt.id)
    if appt.status != "held":
        raise HTTPException(status_code=409, detail="This time is no longer held. Please choose a time again.")
    if rules.pay_online == "required" and await prepayments.fee_to_pay(session, tenant.schema_name, appt) > 0:
        raise HTTPException(status_code=409, detail="Please pay the fee to book this appointment.")
    booking.audit(session, tenant, appt, "BOOKED_ONLINE", slot_time=appt.slot_time, channel=appt.channel)
    await confirm_hold(appt.id, session, booking.acting_patient(tenant))
    return await _answer(session, tenant, appt.id)


@router.post("/me/appointments/{appointment_id}/payment", response_model=PaymentOrder)
async def pay(appointment_id: uuid.UUID, request: Request, tenant: TenantDep, session: SessionDep, who: VisitorDep):
    """Start paying the fee of a held time; the time stays held for a quarter of an hour more. Asking again gives the same order."""
    rules = await booking.current_rules(session, tenant)
    booking.require_open(rules)
    await _limit(tenant, request, phone_key(who.phone))
    if rules.pay_online == "off":
        raise HTTPException(status_code=409, detail="Paying online is not possible now. Please pay at the hospital.")
    appt = await booking.my_appointment(session, who.phone, appointment_id)
    order = await prepayments.start(session, tenant.schema_name, appt.id)
    return PaymentOrder(key_id=order.key_id, order_id=order.order_id, amount_paise=int(order.amount * 100),
                        hold_seconds_left=booking.seconds_left(order.held_until))


@router.post("/me/appointments/{appointment_id}/payment/check", response_model=MyAppointment)
async def check_payment(appointment_id: uuid.UUID, request: Request, tenant: TenantDep, session: SessionDep, who: VisitorDep):
    """After the payment window: HMS asks Razorpay whether the money arrived, and books the time. What the page says is not believed."""
    await enforce_limit("booking_pay_ip", f"{tenant.id}:{client_ip(request)}", settings.BOOKING_LIMIT_PER_IP * 4, HOUR, fail_open=False)
    await enforce_limit("booking_pay_who", f"{tenant.id}:{phone_key(who.phone)}", settings.BOOKING_LIMIT_PER_PHONE * 4, HOUR, fail_open=False)
    appt = await booking.my_appointment(session, who.phone, appointment_id)
    money = (await prepayments.of(session, [appt.id])).get(appt.id)
    if money is not None:
        await prepayments.ask_razorpay(session, tenant.schema_name, money)
    return await _answer(session, tenant, appt.id)


@router.post("/me/appointments/{appointment_id}/move", response_model=MyAppointment)
async def move(appointment_id: uuid.UUID, body: MoveRequest, request: Request, tenant: TenantDep, session: SessionDep, who: VisitorDep):
    """Another time with the same doctor."""
    await _limit(tenant, request, phone_key(who.phone))
    return await _move(session, tenant, await booking.my_appointment(session, who.phone, appointment_id), body)


@router.post("/me/appointments/{appointment_id}/cancel", response_model=MyAppointment)
async def cancel(appointment_id: uuid.UUID, body: CancelRequest, request: Request, tenant: TenantDep, session: SessionDep, who: VisitorDep):
    """Also gives a hold back."""
    await _limit(tenant, request, phone_key(who.phone))
    return await _cancel(session, tenant, await booking.my_appointment(session, who.phone, appointment_id), body)


# ── with the link from a message ─────────────────────────────────────────────

async def _linked(session: AsyncSession, tenant: Tenant, token: str, *, lock: bool = False) -> Appointment:
    try:
        appointment_id = read_token(tenant.schema_name, token)
    except AppointmentLinkError:
        raise HTTPException(status_code=404, detail="This link is not valid any more.") from None
    appt = await session.get(Appointment, appointment_id, with_for_update=lock or None)
    if appt is None:
        raise HTTPException(status_code=404, detail="This link is not valid any more.")
    return appt


@router.get("/appointment-links/{token}", response_model=MyAppointment)
async def linked_appointment(token: str, tenant: TenantDep, session: SessionDep):
    appt = await _linked(session, tenant, token)
    return (await booking.describe(session, tenant.schema_name, [appt], await booking.current_rules(session, tenant)))[0]


@router.post("/appointment-links/{token}/move", response_model=MyAppointment)
async def move_linked(token: str, body: MoveRequest, request: Request, tenant: TenantDep, session: SessionDep):
    appt = await _linked(session, tenant, token, lock=True)
    await _limit(tenant, request, str(appt.id))
    return await _move(session, tenant, appt, body)


@router.post("/appointment-links/{token}/cancel", response_model=MyAppointment)
async def cancel_linked(token: str, body: CancelRequest, request: Request, tenant: TenantDep, session: SessionDep):
    appt = await _linked(session, tenant, token, lock=True)
    await _limit(tenant, request, str(appt.id))
    return await _cancel(session, tenant, appt, body)


# ── the change itself ────────────────────────────────────────────────────────

async def _broadcast(tenant: Tenant, event: str, appt: Appointment) -> None:
    await ws_manager.broadcast(tenant.schema_name, "appointment:update", {"event": event, "appointment_id": str(appt.id)})


async def _move(session: AsyncSession, tenant: Tenant, appt: Appointment, body: MoveRequest) -> MyAppointment:
    rules = await booking.current_rules(session, tenant)
    doctor_away = await booking.require_changeable(session, appt, rules)
    await booking.check_slot_rules(session, tenant.schema_name, rules, appt.doctor_id, body.slot_time)
    booking.audit(session, tenant, appt, "MOVED_ONLINE", slot_time=body.slot_time, previous_slot_time=appt.slot_time)
    if doctor_away:        # A-12: the disruption counts as answered
        try:
            await disruptions.move_appointment(session, appt, appt.doctor_id, body.slot_time, None, tenant.schema_name,
                                               resolution="reschedule", reason="patient chose another time online")
        except disruptions.DisruptionError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from None
        await session.commit()
        await _broadcast(tenant, "appointment_rescheduled", appt)
    else:
        await reschedule_appointment(appt.id, AppointmentReschedule(slot_time=body.slot_time), session, booking.acting_patient(tenant))
    return await _answer(session, tenant, appt.id)


async def _cancel(session: AsyncSession, tenant: Tenant, appt: Appointment, body: CancelRequest) -> MyAppointment:
    given = " ".join((body.reason or "").split())
    reason = f"{CANCELLED_ONLINE}: {given}" if given else CANCELLED_ONLINE
    if appt.status == "cancelled":
        return await _answer(session, tenant, appt.id)
    if appt.status == "held":
        reason = booking.REPLACED_REASON
    elif await booking.require_changeable(session, appt, await booking.current_rules(session, tenant)):
        booking.audit(session, tenant, appt, "CANCELLED_ONLINE", slot_time=appt.slot_time)
        await disruptions.cancel_for_disruption(session, appt, None, tenant.schema_name, reason)
        await session.commit()
        await _broadcast(tenant, "appointment_cancelled", appt)
        return await _answer(session, tenant, appt.id)
    else:
        booking.audit(session, tenant, appt, "CANCELLED_ONLINE", slot_time=appt.slot_time)
    await cancel_appointment(appt.id, AppointmentCancel(reason=reason), session, booking.acting_patient(tenant))
    return await _answer(session, tenant, appt.id)
