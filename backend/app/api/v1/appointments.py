"""
Appointments API — booking, slot availability, reschedule, cancel, check-in.

Check-in flow:
  appointment → confirmed/scheduled → creates Visit + QueueToken (consultation)
             → broadcasts queue:update → marks appointment checked_in
"""
import uuid
from decimal import Decimal
import asyncio
from datetime import date, datetime, time, timedelta, timezone
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import and_, func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.dependencies import get_facility_id
from app.core.config import settings
from app.core.dependencies import require_role, require_feature
from app.db.engine import get_session
from app.models.tenant.appointment import Appointment, AppointmentStatusHistory
from app.models.tenant.doctor import Doctor
from app.models.tenant.doctor_schedule import DoctorSchedule
from app.models.tenant.patient import Patient
from app.models.tenant.queue_token import QueueToken
from app.models.tenant.visit import Visit, VisitStatus
from app.schemas.appointment import (
    AppointmentCancel,
    AppointmentCreate,
    AppointmentNoShow,
    AppointmentNoShowRevert,
    AppointmentRead,
    AppointmentReschedule,
    AppointmentStatusHistoryRead,
    CheckInBody,
    CheckInResult,
    SlotInfo,
)
from app.core.razorpay_service import create_razorpay_order
from app.services.razorpay_keys import tenant_razorpay_keys
from app.services import patient_labels, patient_merge, tariff
from app.services.token_allocation import TokenAllocationConflict, allocate_and_create_token
from app.services.visit_workflow import VisitTransitionSource, VisitWorkflowService
from app.services.appointment_notifications import notify_appointment
from app.services.appointment_status import actor_id, can_transition, occupies_capacity, set_status
from app.services.audit_service import record_audit
from app.services import follow_up, prepayments
from app.services.invoice_lines import registration_bill
from app.services.doctor_availability_service import active_schedules, available_slots, tenant_timezone, validate_slot
from app.services.notifications import TemplateKey
from app.services.outbox import EventType, appointment_payload, emit_event
from app.websocket.manager import ws_manager

router = APIRouter(dependencies=[Depends(require_feature("appointments"))])

_VALID_CHECK_IN_STATUSES = {"scheduled", "confirmed"}
def _normalize_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _refuse_transition(appt: Appointment, to_status: str, action: str) -> None:
    """400 when ``appt`` cannot move to ``to_status`` (A-10 transition rules)."""
    if appt.status != to_status and not can_transition(appt.status, to_status):
        raise HTTPException(status_code=400, detail=f"Cannot {action} appointment with status '{appt.status}'")


async def _notify_patient(session: AsyncSession, appt: Appointment, template_key: str, current_user: dict) -> None:
    """Queue ``template_key`` with the appointment's details. Walk-ins are at the desk: no message."""
    await notify_appointment(session, appt, template_key, current_user.get("tenant_schema"))


async def _lock_session_schedule(session: AsyncSession, appt: Appointment, tenant_schema: Optional[str]) -> None:
    """Row-lock the schedule session the appointment's slot belongs to (same lock as booking)."""
    _, local_tz = await tenant_timezone(session, tenant_schema)
    local = _normalize_utc(appt.slot_time).astimezone(local_tz)
    schedules = await active_schedules(session, appt.doctor_id, local.date())
    schedule = next((item for item in schedules if item.start_time <= local.time() < item.end_time), None)
    if schedule is not None and session.bind is not None and session.bind.dialect.name != "sqlite":
        await session.execute(select(DoctorSchedule.id).where(DoctorSchedule.id == schedule.id).with_for_update())


async def _enrich_many(appts: List[Appointment], session: AsyncSession) -> List[AppointmentRead]:
    """Read models with patient/doctor names; two batched queries however many appointments (A-07)."""
    patient_ids = {a.patient_id for a in appts}
    doctor_ids = {a.doctor_id for a in appts}
    patients = {p.id: p for p in (await session.execute(
        select(Patient).where(Patient.id.in_(patient_ids)))).scalars()} if patient_ids else {}
    doctors = {d.id: d for d in (await session.execute(
        select(Doctor).where(Doctor.id.in_(doctor_ids)))).scalars()} if doctor_ids else {}
    today = await tariff.tenant_today(session)
    paid = await prepayments.of(session, [a.id for a in appts])
    result: List[AppointmentRead] = []
    for appt in appts:
        read = AppointmentRead.model_validate(appt)
        patient = patients.get(appt.patient_id)
        if patient:
            read.patient_name = f"{patient.first_name} {patient.last_name}".strip()
            read.patient_uhid = patient.uhid
            patient_labels.add_identity(read, patient, today)
        doctor = doctors.get(appt.doctor_id)
        if doctor:
            read.doctor_name = doctor.full_name
        if appt.id in paid and paid[appt.id].status == "paid":
            read.paid_online = paid[appt.id].amount
        result.append(read)
    return result


async def _enrich(appt: Appointment, session: AsyncSession) -> AppointmentRead:
    return (await _enrich_many([appt], session))[0]


# ── List ──────────────────────────────────────────────────────────────────────

@router.get("", response_model=List[AppointmentRead])
async def list_appointments(
    appt_date: Optional[date] = Query(None, alias="date"),
    doctor_id: Optional[uuid.UUID] = None,
    patient_id: Optional[uuid.UUID] = None,
    appt_status: Optional[str] = Query(None, alias="status"),
    session: AsyncSession = Depends(get_session),
    _: dict = Depends(require_role(
        "operations_manager", "receptionist", "nurse", "doctor", "hospital_admin",
    )),
):
    stmt = select(Appointment).order_by(Appointment.slot_time)
    if appt_date:
        _tz_name, local_tz = await tenant_timezone(session, _.get("tenant_schema"))
        day_start = datetime.combine(appt_date, time.min, tzinfo=local_tz)
        stmt = stmt.where(and_(
            Appointment.slot_time >= day_start.astimezone(timezone.utc),
            Appointment.slot_time < (day_start + timedelta(days=1)).astimezone(timezone.utc),
        ))
    if doctor_id:
        stmt = stmt.where(Appointment.doctor_id == doctor_id)
    if patient_id:
        stmt = stmt.where(Appointment.patient_id == patient_id)
    if appt_status:
        stmt = stmt.where(Appointment.status == appt_status)
    rows = (await session.execute(stmt)).scalars().all()
    return await _enrich_many(list(rows), session)


# ── Slot availability ─────────────────────────────────────────────────────────

@router.get("/slots", response_model=List[SlotInfo])
async def get_slots(
    doctor_id: uuid.UUID,
    slot_date: date = Query(..., alias="date"),
    facility_id: Optional[uuid.UUID] = None,
    session: AsyncSession = Depends(get_session),
    _: dict = Depends(require_role(
        "operations_manager", "receptionist", "hospital_admin",
    )),
):
    _, generated = await available_slots(session, doctor_id, slot_date, tenant_schema=_.get("tenant_schema"),
                                         facility_id=facility_id)
    return [SlotInfo.model_validate(slot.model_dump()) for slot in generated]


# ── Create / Book ─────────────────────────────────────────────────────────────

@router.post("", response_model=AppointmentRead, status_code=status.HTTP_201_CREATED)
async def book_appointment(
    payload: AppointmentCreate,
    session: AsyncSession = Depends(get_session),
    current_user: dict = Depends(require_role(
        "receptionist", "hospital_admin",
    )),
):
    return await _create_appointment(payload, session, current_user, hold=False)


@router.post("/holds", response_model=AppointmentRead, status_code=status.HTTP_201_CREATED)
async def hold_appointment(
    payload: AppointmentCreate,
    session: AsyncSession = Depends(get_session),
    current_user: dict = Depends(require_role(
        "receptionist", "hospital_admin",
    )),
):
    """A-11: reserve a slot for ``APPOINTMENT_HOLD_MINUTES`` (status ``held``); confirm it with
    ``POST /appointments/{id}/confirm``. No message is sent until it is confirmed."""
    return await _create_appointment(payload, session, current_user, hold=True)


async def _create_appointment(payload: AppointmentCreate, session: AsyncSession, current_user: dict, *,
                              hold: bool, before_commit=None) -> AppointmentRead:
    """``before_commit(appt)`` (A-18) lets a caller link its own row to the appointment in the same transaction."""
    patient = await session.get(Patient, payload.patient_id)
    if not patient:
        raise HTTPException(status_code=404, detail="Patient not found")
    try:   # A-52: never book onto a merged record
        await patient_merge.refuse_if_merged(session, patient.id)
    except patient_merge.MergeError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    doctor = await session.get(Doctor, payload.doctor_id)
    if not doctor:
        raise HTTPException(status_code=404, detail="Doctor not found")

    normalized_slot_time = _normalize_utc(payload.slot_time)
    try:
        matching_slot, matching_schedule = await validate_slot(
            session, payload.doctor_id, payload.slot_time,
            tenant_schema=current_user.get("tenant_schema"),
        )
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    # Hold the schedule row in the same transaction as the capacity read and insert.
    # This prevents competing calls from both seeing the final seat as available.
    backend_name = session.bind.url.get_backend_name() if session.bind is not None else ""
    if backend_name == "sqlite" and not session.in_transaction():
        await session.execute(text("BEGIN IMMEDIATE"))
    elif backend_name != "sqlite":
        await session.execute(
            select(DoctorSchedule).where(DoctorSchedule.id == matching_schedule.id).with_for_update()
        )

    now = datetime.now(timezone.utc)
    booked_count = (await session.execute(
        select(func.count(Appointment.id)).where(
            and_(
                Appointment.doctor_id == payload.doctor_id,
                Appointment.slot_time == normalized_slot_time,
                occupies_capacity(now),            # A-11: expired holds free their place
                Appointment.slot_kind == "slot",   # A-09: overflow walk-ins never use a slot
            )
        )
    )).scalar() or 0
    if booked_count >= matching_slot.capacity:
        raise HTTPException(status_code=409, detail="Slot capacity reached for this doctor")

    booked_by_user_id = actor_id(current_user)
    legacy_type, channel, appt_type = payload.resolved_types()

    appt = Appointment(
        id=uuid.uuid4(),
        patient_id=payload.patient_id,
        uhid=patient.uhid,
        doctor_id=payload.doctor_id,
        department_id=doctor.department_id if doctor else None,
        slot_time=payload.slot_time,
        original_slot_time=normalized_slot_time,
        type=legacy_type,
        channel=channel,
        appt_type=appt_type,
        slot_kind="slot",
        notes=payload.notes,
        booked_by_user_id=booked_by_user_id,
        facility_id=matching_schedule.facility_id,   # A-06: the facility of the booked session
        hold_expires_at=now + timedelta(minutes=settings.APPOINTMENT_HOLD_MINUTES) if hold else None,
    )
    session.add(appt)
    if hold:
        set_status(session, appt, "held", booked_by_user_id, initial=True)
        emit_event(session, EventType.APPOINTMENT_HELD, ("appointment", appt.id), {
            **appointment_payload(appt),
            "hold_expires_at": appt.hold_expires_at,
            "booked_by_user_id": booked_by_user_id,
        })
    else:
        set_status(session, appt, "scheduled", booked_by_user_id, initial=True)
        emit_event(session, EventType.APPOINTMENT_BOOKED, ("appointment", appt.id), {
            **appointment_payload(appt),
            "booked_by_user_id": booked_by_user_id,
        })
        await _notify_patient(session, appt, TemplateKey.APPT_CONFIRMED, current_user)
    if before_commit is not None:
        await before_commit(appt)
    await session.commit()
    await session.refresh(appt)

    tenant = current_user.get("tenant_schema", "public")
    await ws_manager.broadcast(tenant, "appointment:update", {
        "event": "appointment_held" if hold else "appointment_booked",
        "appointment_id": str(appt.id),
        "slot_time": appt.slot_time.isoformat(),
    })

    return await _enrich(appt, session)


@router.post("/{appt_id}/confirm", response_model=AppointmentRead)
async def confirm_hold(
    appt_id: uuid.UUID,
    session: AsyncSession = Depends(get_session),
    current_user: dict = Depends(require_role(
        "receptionist", "hospital_admin",
    )),
):
    """A-11: turn a live hold into a booking (``scheduled``) and send the confirmation."""
    appt = (await session.execute(
        select(Appointment).where(Appointment.id == appt_id).with_for_update()
    )).scalar_one_or_none()
    if not appt:
        raise HTTPException(status_code=404, detail="Appointment not found")
    if appt.status != "held":
        raise HTTPException(status_code=400, detail=f"Appointment status '{appt.status}' is not a hold")
    # Same lock as booking, so a booking that already counted this hold as expired cannot race the confirm.
    await _lock_session_schedule(session, appt, current_user.get("tenant_schema"))
    if appt.hold_expires_at is None or _normalize_utc(appt.hold_expires_at) <= datetime.now(timezone.utc):
        raise HTTPException(status_code=409, detail="The hold has expired; book the slot again")
    actor = actor_id(current_user)
    appt.hold_expires_at = None
    set_status(session, appt, "scheduled", actor, "hold confirmed")
    emit_event(session, EventType.APPOINTMENT_BOOKED, ("appointment", appt.id), {
        **appointment_payload(appt),
        "booked_by_user_id": actor,
        "confirmed_hold": True,
    })
    await _notify_patient(session, appt, TemplateKey.APPT_CONFIRMED, current_user)
    await session.commit()
    await session.refresh(appt)

    tenant = current_user.get("tenant_schema", "public")
    await ws_manager.broadcast(tenant, "appointment:update", {
        "event": "appointment_booked",
        "appointment_id": str(appt.id),
        "slot_time": appt.slot_time.isoformat(),
    })
    return await _enrich(appt, session)


# ── Single get ────────────────────────────────────────────────────────────────

@router.get("/{appt_id}", response_model=AppointmentRead)
async def get_appointment(
    appt_id: uuid.UUID,
    session: AsyncSession = Depends(get_session),
    _: dict = Depends(require_role(
        "operations_manager", "receptionist", "nurse", "doctor", "hospital_admin",
    )),
):
    appt = await session.get(Appointment, appt_id)
    if not appt:
        raise HTTPException(status_code=404, detail="Appointment not found")
    return await _enrich(appt, session)


@router.get("/{appt_id}/history", response_model=List[AppointmentStatusHistoryRead])
async def appointment_status_history(
    appt_id: uuid.UUID,
    session: AsyncSession = Depends(get_session),
    _: dict = Depends(require_role(
        "operations_manager", "receptionist", "nurse", "doctor", "hospital_admin",
    )),
):
    """Status changes of one appointment, oldest first (A-07)."""
    if await session.get(Appointment, appt_id) is None:
        raise HTTPException(status_code=404, detail="Appointment not found")
    rows = (await session.execute(
        select(AppointmentStatusHistory)
        .where(AppointmentStatusHistory.appointment_id == appt_id)
        .order_by(AppointmentStatusHistory.changed_at, AppointmentStatusHistory.id)
    )).scalars().all()
    return [AppointmentStatusHistoryRead.model_validate(row) for row in rows]


# ── Reschedule ────────────────────────────────────────────────────────────────

@router.patch("/{appt_id}/reschedule", response_model=AppointmentRead)
async def reschedule_appointment(
    appt_id: uuid.UUID,
    payload: AppointmentReschedule,
    session: AsyncSession = Depends(get_session),
    current_user: dict = Depends(require_role(
        "receptionist", "hospital_admin",
    )),
):
    appt = await session.get(Appointment, appt_id)
    if not appt:
        raise HTTPException(status_code=404, detail="Appointment not found")
    if appt.status == "held":
        raise HTTPException(status_code=400, detail="Confirm or cancel the hold instead of rescheduling it")
    _refuse_transition(appt, "scheduled", "reschedule")

    try:
        matching_slot, schedule = await validate_slot(
            session, appt.doctor_id, payload.slot_time,
            tenant_schema=current_user.get("tenant_schema"),
            exclude_appointment_id=appt.id,
        )
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    await session.execute(select(DoctorSchedule).where(DoctorSchedule.id == schedule.id).with_for_update())
    booked_count = (await session.execute(select(func.count(Appointment.id)).where(
        Appointment.doctor_id == appt.doctor_id,
        Appointment.slot_time == _normalize_utc(payload.slot_time),
        Appointment.id != appt.id,
        occupies_capacity(datetime.now(timezone.utc)),
        Appointment.slot_kind == "slot",
    ))).scalar() or 0
    if booked_count >= matching_slot.capacity:
        raise HTTPException(status_code=409, detail="New slot capacity reached for this doctor")

    previous_slot_time = appt.slot_time
    previous_status = appt.status
    if appt.original_slot_time is None:
        appt.original_slot_time = previous_slot_time
    appt.slot_time = _normalize_utc(payload.slot_time)
    appt.reminder_day_before_at = None      # A-11: reminders follow the new time
    appt.reminder_hours_before_at = None
    if payload.notes is not None:
        appt.notes = payload.notes
    set_status(session, appt, "scheduled", actor_id(current_user), "rescheduled")
    emit_event(session, EventType.APPOINTMENT_RESCHEDULED, ("appointment", appt.id), {
        **appointment_payload(appt),
        "previous_slot_time": previous_slot_time,
        "previous_status": previous_status,
    })
    await _notify_patient(session, appt, TemplateKey.APPT_RESCHEDULED, current_user)

    await session.commit()
    await session.refresh(appt)

    tenant = current_user.get("tenant_schema", "public")
    await ws_manager.broadcast(tenant, "appointment:update", {
        "event": "appointment_rescheduled",
        "appointment_id": str(appt.id),
        "new_slot_time": appt.slot_time.isoformat(),
    })

    return await _enrich(appt, session)


# ── Cancel ────────────────────────────────────────────────────────────────────

@router.patch("/{appt_id}/cancel", response_model=AppointmentRead)
async def cancel_appointment(
    appt_id: uuid.UUID,
    payload: Optional[AppointmentCancel] = None,
    session: AsyncSession = Depends(get_session),
    current_user: dict = Depends(require_role(
        "receptionist", "hospital_admin",
    )),
):
    appt = await session.get(Appointment, appt_id)
    if not appt:
        raise HTTPException(status_code=404, detail="Appointment not found")
    if appt.status == "cancelled":
        raise HTTPException(status_code=400, detail="Cannot cancel appointment with status 'cancelled'")
    if appt.status == "checked_in" and await session.scalar(select(Visit.id).where(
            Visit.appointment_id == appt.id,
            Visit.status.not_in((VisitStatus.CANCELLED.value, VisitStatus.CLOSED.value))).limit(1)):
        # HMS-R011: cancelling only the appointment would leave the patient in the queue and the bill open.
        raise HTTPException(status_code=409, detail="The patient is already checked in. Cancel the token on the queue page.")
    _refuse_transition(appt, "cancelled", "cancel")
    previous_status = appt.status
    set_status(session, appt, "cancelled", actor_id(current_user), payload.reason if payload else None)
    emit_event(session, EventType.APPOINTMENT_CANCELLED, ("appointment", appt.id), {
        **appointment_payload(appt),
        "previous_status": previous_status,
    })
    if previous_status != "held":           # A-11: a hold was never confirmed to the patient
        await _notify_patient(session, appt, TemplateKey.APPT_CANCELLED, current_user)
    await session.commit()
    await session.refresh(appt)

    tenant = current_user.get("tenant_schema", "public")
    await ws_manager.broadcast(tenant, "appointment:update", {
        "event": "appointment_cancelled",
        "appointment_id": str(appt.id),
    })

    return await _enrich(appt, session)


# ── No-show (A-10) ────────────────────────────────────────────────────────────

@router.post("/{appt_id}/no-show", response_model=AppointmentRead)
async def no_show_appointment(
    appt_id: uuid.UUID,
    payload: Optional[AppointmentNoShow] = None,
    session: AsyncSession = Depends(get_session),
    current_user: dict = Depends(require_role(
        "receptionist", "hospital_admin",
    )),
):
    """Mark a scheduled/confirmed appointment whose slot time has passed as ``no_show``."""
    appt = (await session.execute(
        select(Appointment).where(Appointment.id == appt_id).with_for_update()
    )).scalar_one_or_none()
    if not appt:
        raise HTTPException(status_code=404, detail="Appointment not found")
    if appt.status == "no_show":
        raise HTTPException(status_code=400, detail="Appointment is already marked no-show")
    _refuse_transition(appt, "no_show", "mark no-show for")
    if _normalize_utc(appt.slot_time) > datetime.now(timezone.utc):
        raise HTTPException(status_code=400, detail="The appointment time has not passed yet")
    previous_status = appt.status
    set_status(session, appt, "no_show", actor_id(current_user), payload.reason if payload else None)
    emit_event(session, EventType.APPOINTMENT_NO_SHOW, ("appointment", appt.id), {
        **appointment_payload(appt),
        "previous_status": previous_status,
        "automatic": False,
    })
    await session.commit()
    await session.refresh(appt)

    tenant = current_user.get("tenant_schema", "public")
    await ws_manager.broadcast(tenant, "appointment:update", {
        "event": "appointment_no_show",
        "appointment_id": str(appt.id),
    })
    return await _enrich(appt, session)


# ── Undo a wrong no-show (A-10a) ──────────────────────────────────────────────

@router.post("/{appt_id}/revert-no-show", response_model=AppointmentRead)
async def revert_no_show(
    appt_id: uuid.UUID,
    payload: AppointmentNoShowRevert,
    session: AsyncSession = Depends(get_session),
    current_user: dict = Depends(require_role("hospital_admin")),
):
    """Put a no-show back to ``scheduled`` on the slot's own (tenant-local) day, with a reason."""
    appt = (await session.execute(
        select(Appointment).where(Appointment.id == appt_id).with_for_update()
    )).scalar_one_or_none()
    if not appt:
        raise HTTPException(status_code=404, detail="Appointment not found")
    if appt.status != "no_show":
        raise HTTPException(status_code=400, detail=f"Appointment status '{appt.status}' is not a no-show")
    _, tenant_tz = await tenant_timezone(session, current_user.get("tenant_schema"))
    if _normalize_utc(appt.slot_time).astimezone(tenant_tz).date() != datetime.now(tenant_tz).date():
        raise HTTPException(status_code=400, detail="Only a no-show from today can be undone")
    actor = actor_id(current_user)
    set_status(session, appt, "scheduled", actor, payload.reason, correction=True)
    emit_event(session, EventType.APPOINTMENT_NO_SHOW_REVERTED, ("appointment", appt.id), {
        **appointment_payload(appt),
        "previous_status": "no_show",
    })
    record_audit(session, current_user=current_user, action="NO_SHOW_REVERTED", resource_type="appointment",
                 resource_id=appt.id, patient_id=appt.patient_id, reason=payload.reason,
                 old_value={"status": "no_show"}, new_value={"status": "scheduled"})
    await session.commit()
    await session.refresh(appt)

    tenant = current_user.get("tenant_schema", "public")
    await ws_manager.broadcast(tenant, "appointment:update", {
        "event": "appointment_no_show_reverted",
        "appointment_id": str(appt.id),
    })
    return await _enrich(appt, session)


# ── Check-in (→ Visit + QueueToken) ──────────────────────────────────────────

@router.post("/{appt_id}/checkin", response_model=CheckInResult)
async def checkin_appointment(
    appt_id: uuid.UUID,
    body: CheckInBody = CheckInBody(),
    session: AsyncSession = Depends(get_session),
    current_user: dict = Depends(require_role(
        "receptionist", "hospital_admin",
    )),
    facility_id: uuid.UUID = Depends(get_facility_id),
):
    appt = await session.get(Appointment, appt_id)
    if not appt:
        raise HTTPException(status_code=404, detail="Appointment not found")
    if appt.status not in _VALID_CHECK_IN_STATUSES:
        raise HTTPException(
            status_code=400,
            detail=f"Appointment status '{appt.status}' cannot be checked in (need scheduled/confirmed)",
        )

    # Check no duplicate open visit
    existing_visit = (await session.execute(
        select(Visit).where(
            and_(
                Visit.appointment_id == appt_id,
                Visit.status != VisitStatus.CLOSED.value,
            )
        )
    )).scalar_one_or_none()
    if existing_visit:
        # Already checked in — return existing token
        existing_token = (await session.execute(
            select(QueueToken).where(QueueToken.appointment_id == appt_id)
        )).scalar_one_or_none()
        if existing_token:
            return CheckInResult(
                appointment_id=appt_id,
                visit_id=existing_visit.id,
                token_id=existing_token.id,
                token_no=existing_token.token_no,
                queue_type=existing_token.queue_type,
            )
        raise HTTPException(status_code=409, detail="Visit already opened for this appointment")

    # Determine priority based on patient age / flags (simple: always normal for now)
    patient = await session.get(Patient, appt.patient_id)
    try:   # A-52: never book onto a merged record
        await patient_merge.refuse_if_merged(session, appt.patient_id)
    except patient_merge.MergeError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    priority = "normal"
    if patient and patient.dob:
        age = (await tariff.tenant_today(session) - patient.dob).days // 365
        if age >= 60:
            priority = "senior_citizen"

    # Derive department from doctor
    doctor = await session.get(Doctor, appt.doctor_id)
    department_id = doctor.department_id if doctor else None

    # Determine whether consultation fee applies
    # A-13: priced under the patient's rate plan (else the default plan) at this facility, from the tariff.
    visit_rate_plan_id = await tariff.visit_plan_id(session, patient.rate_plan_id if patient else None)
    fee = (await tariff.consultation_fee(session, doctor, rate_plan_id=visit_rate_plan_id, facility_id=facility_id,
                                         on=await tariff.tenant_today(session))
           if doctor else Decimal("0"))
    # A-17: the doctor's free follow-up rule decides the waiver; the client flag can no longer force one.
    try:
        follow = await follow_up.apply_at_check_in(session, appt.patient_id, doctor,
                                                   requested=body.waive_fee and fee > 0)
    except follow_up.FollowUpNotEligible as exc:
        await session.rollback()
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    waive_fee = follow.eligible and fee > 0
    needs_payment = fee > 0 and not waive_fee

    # Create Visit in the canonical OPD lifecycle; billing remains a separate downstream concern.
    visit = Visit(
        id=uuid.uuid4(),
        facility_id=facility_id,
        patient_id=appt.patient_id,
        uhid=patient.uhid if patient else None,
        doctor_id=appt.doctor_id,
        appointment_id=appt_id,
        department_id=department_id,
        rate_plan_id=visit_rate_plan_id,
        status=VisitStatus.REGISTERED.value,
        follow_up_of_visit_id=follow.index_visit_id if waive_fee else None,
    )
    session.add(visit)
    await session.flush()  # ensure visit.id exists before invoice FK

    # Reception hands off to the nurse queue; must not skip ahead to doctor consultation.
    await VisitWorkflowService.transition(
        session,
        visit,
        VisitStatus.WAITING_FOR_NURSE,
        current_user.get("sub"),
        VisitTransitionSource.RECEPTION,
    )

    # A-14: open the visit's consolidated bill with the consultation line (₹0 paid bill for a waived follow-up)
    now = datetime.now(timezone.utc)
    invoice = await registration_bill(session, visit, doctor, fee, waive_fee=waive_fee,
                                      uhid=patient.uhid if patient else None, now=now)
    needs_payment = needs_payment and invoice.balance > 0        # HMS-R047: paid while booking

    # Create QueueToken — numbered per department when available, via the
    # shared concurrency-safe allocation service (same one used by walk-ins).
    def _build_token(token_no: int, token_scope: str, token_date) -> QueueToken:
        return QueueToken(
            id=uuid.uuid4(),
            patient_id=appt.patient_id,
            uhid=patient.uhid if patient else None,
            appointment_id=appt_id,
            visit_id=visit.id,
            department_id=department_id,
            doctor_id=appt.doctor_id,
            token_no=token_no,
            token_scope=token_scope,
            token_date=token_date,
            queue_type="consultation",
            priority=priority,
            status="checked_in",
            issued_at=now,
        )

    try:
        token = await allocate_and_create_token(
            session,
            _build_token,
            "consultation",
            department_id,
            current_user.get("timezone"),
        )
    except TokenAllocationConflict as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Could not allocate a unique token number right now; please retry.",
        ) from exc
    token_no = token.token_no

    # Mark appointment checked_in
    set_status(session, appt, "checked_in", actor_id(current_user))
    emit_event(session, EventType.APPOINTMENT_CHECKED_IN, ("appointment", appt.id), {
        **appointment_payload(appt),
        "visit_id": visit.id,
        "token_id": token.id,
        "token_no": token_no,
        "queue_type": "consultation",
    })

    await session.commit()
    await session.refresh(visit)
    await session.refresh(token)

    tenant = current_user.get("tenant_schema", "public")

    # Razorpay order (the hospital's own keys) + POS broadcast if payment needed. The check-in is already
    # committed: without a Razorpay connection the invoice stays open for payment at the counter.
    rz_keys = await tenant_razorpay_keys(session, tenant) if invoice and needs_payment and doctor else None
    if invoice and needs_payment and doctor and rz_keys:
        razorpay_order = await asyncio.to_thread(
            create_razorpay_order,
            amount_rupees=float(invoice.balance),
            receipt=str(invoice.id)[:40],
            key_id=rz_keys.key_id,
            key_secret=rz_keys.key_secret,
            notes={
                "tenant_schema": tenant,
                "invoice_id": str(invoice.id),
                "uhid": patient.uhid if patient else "",
            },
        )
        if razorpay_order:
            invoice.razorpay_order_id = razorpay_order["id"]
            await session.commit()

        await ws_manager.broadcast(tenant, "pos:payment", {
            "event": "payment_request",
            "razorpay_key_id": rz_keys.key_id,
            "razorpay_order_id": invoice.razorpay_order_id,
            "invoice_id": str(invoice.id),
            "amount": int(Decimal(str(invoice.balance)) * 100),
            "amount_display": f"₹{invoice.balance:.0f}",
            "patient_name": f"{patient.first_name} {patient.last_name}".strip() if patient else "",
            "uhid": patient.uhid if patient else "",
            "description": f"Consultation Fee — Dr. {doctor.full_name}",
        })

    # Broadcast real-time updates
    await ws_manager.broadcast(tenant, "queue:update", {
        "event": "token_issued",
        "token_id": str(token.id),
        "token_no": token_no,
        "queue_type": "consultation",
        "department_id": str(department_id) if department_id else None,
        "priority": priority,
        "appointment_id": str(appt_id),
    })
    await ws_manager.broadcast(tenant, "visit:update", {
        "event": "visit_registered",
        "visit_id": str(visit.id),
        "appointment_id": str(appt_id),
        "patient_id": str(visit.patient_id),
        "doctor_id": str(visit.doctor_id),
        "department_id": str(department_id) if department_id else None,
    })

    return CheckInResult(
        appointment_id=appt_id,
        visit_id=visit.id,
        token_id=token.id,
        token_no=token_no,
        queue_type="consultation",
        needs_payment=needs_payment,
        invoice_id=invoice.id if invoice else None,
    )
