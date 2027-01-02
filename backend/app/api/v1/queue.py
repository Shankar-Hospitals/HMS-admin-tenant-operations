"""
Queue tokens API — priority-based token allocation engine.

Lists are ordered by priority (``queue_sla.PRIORITY_ORDER``), then by token number:
  emergency > urgent > pregnant > disabled > senior_citizen > normal

Token numbering is per-department per-day when department_id is provided,
falling back to per-queue_type per-day for legacy/undepartment tokens.
Daily sequence resets at midnight.
"""
import asyncio
import uuid
from decimal import Decimal
from datetime import datetime, timezone
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import case, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.dependencies import ensure_feature_enabled, get_current_user, require_role, require_feature
from app.core.config import settings
from app.core.razorpay_service import create_razorpay_order
from app.services.hospital_day import today_window
from app.services.razorpay_keys import tenant_razorpay_keys
from app.db.engine import get_session
from app.models.tenant.appointment import Appointment
from app.models.tenant.department import Department
from app.models.tenant.doctor import Doctor
from app.models.tenant.patient import Patient
from app.models.tenant.queue_token import QueueToken
from app.models.tenant.visit import Visit, VisitStatus
from app.schemas.queue import CancelTokenRequest, QueueTokenCreate, QueueTokenRead, QueueTokenStatusUpdate, QueueTokenUpdate
from app.schemas.queue_summary import QueueStageSummary, QueueSummaryRead
from app.services.audit_service import record_audit
from app.services import follow_up, vital_flags
from app.services.invoice_lines import registration_bill
from app.services.queue_sla import PRIORITY_ORDER, queue_stage_summary
from app.services.appointment_status import actor_id, can_transition, set_status
from app.services.facility_service import default_facility
from app.services.outbox import EventType, appointment_payload, emit_event
from app.services.token_allocation import TokenAllocationConflict, allocate_and_create_token
from app.services.walkin_booking import WalkInError, WalkInRefused, book_walkin
from app.services.visit_workflow import VisitTransitionSource, VisitWorkflowService
from app.services import patient_labels, patient_merge, tariff, token_desk, token_duplicates
from app.websocket.manager import ws_manager

router = APIRouter(dependencies=[Depends(require_feature("opd_queue"))])

def _user_uuid(user_id: object) -> uuid.UUID | None:
    try:
        return uuid.UUID(str(user_id)) if user_id is not None else None
    except (TypeError, ValueError):
        return None


def _session_full(exc: WalkInRefused) -> HTTPException:
    return HTTPException(status_code=status.HTTP_409_CONFLICT, detail={
        "code": "walkin_session_full",
        "message": exc.message,
        "schedule_id": str(exc.schedule_id),
        "capacity": exc.capacity,
        "overflow_capacity": exc.overflow_capacity,
    })


async def _read(session: AsyncSession, token: QueueToken) -> QueueTokenRead:
    patient = await session.get(Patient, token.patient_id)
    dept = await session.get(Department, token.department_id) if token.department_id else None
    doctor = await session.get(Doctor, token.doctor_id) if token.doctor_id else None
    result = QueueTokenRead.model_validate(token)
    if patient:
        result.patient_name = f"{patient.first_name} {patient.last_name}".strip()
        patient_labels.add_identity(result, patient, await tariff.tenant_today(session))
        result.patient_phone = patient.phone
    result.department_name = dept.name if dept else None
    result.doctor_name = doctor.full_name if doctor else None
    return result


async def _announce_desk_change(tenant: str, token: QueueToken, event: str) -> None:
    """The visit left or changed a queue: the nurse, doctor and appointment screens refresh too."""
    if token.visit_id:
        await ws_manager.broadcast(tenant, "visit:update", {"event": event, "visit_id": str(token.visit_id)})
    if token.appointment_id:
        await ws_manager.broadcast(tenant, "appointment:update", {"event": event, "appointment_id": str(token.appointment_id)})


@router.post("", response_model=QueueTokenRead, status_code=status.HTTP_201_CREATED)
async def issue_token(
    payload: QueueTokenCreate,
    session: AsyncSession = Depends(get_session),
    current_user: dict = Depends(require_role("receptionist", "hospital_admin")),
):
    patient = await session.get(Patient, payload.patient_id)
    if not patient:
        raise HTTPException(status_code=404, detail="Patient not found")
    # HMS-R012. Before the check below: its share lock on the patient, taken first, would deadlock two submissions.
    issued = await token_duplicates.already_issued(session, payload)
    if issued is not None:
        return await _read(session, issued)
    try:   # A-52: never book onto a merged record
        await patient_merge.refuse_if_merged(session, patient.id)
    except patient_merge.MergeError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc

    earlier = await token_duplicates.open_visit_today(session, payload, current_user.get("timezone"))
    second_visit_reason = (payload.second_visit_reason or "").strip()
    if earlier is not None and not second_visit_reason:
        refusal = await token_duplicates.refusal(session, earlier)
        await session.rollback()
        raise refusal

    now = datetime.now(timezone.utc)

    # A-10a: a token for an existing appointment checks that appointment in.
    appointment_id = payload.appointment_id
    linked_appt = None
    if appointment_id is not None:
        linked_appt = (await session.execute(
            select(Appointment).where(Appointment.id == appointment_id).with_for_update()
        )).scalar_one_or_none()
        if linked_appt is None:
            raise HTTPException(status_code=404, detail="Appointment not found")
        if linked_appt.patient_id != payload.patient_id:
            raise HTTPException(status_code=400, detail="The appointment belongs to another patient")
        if linked_appt.status == "checked_in":
            raise HTTPException(status_code=409, detail="The appointment is already checked in")
        if not can_transition(linked_appt.status, "checked_in"):
            raise HTTPException(status_code=400,
                                detail=f"Appointment status '{linked_appt.status}' cannot be checked in")

    # A-09: a walk-in for a doctor becomes an appointment in the doctor's session today
    # (free slot, else overflow, else refused unless overridden with a reason).
    walkin = None
    if payload.doctor_id and appointment_id is None:
        walkin_doctor = await session.get(Doctor, payload.doctor_id)
        if walkin_doctor is None:
            raise HTTPException(status_code=404, detail="Doctor not found")
        try:
            walkin = await book_walkin(
                session, patient=patient, doctor_id=walkin_doctor.id,
                department_id=payload.department_id or walkin_doctor.department_id,
                current_user=current_user, override_reason=payload.walkin_override_reason,
            )
        except WalkInRefused as exc:
            await session.rollback()
            raise _session_full(exc) from exc
        except WalkInError as exc:
            await session.rollback()
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
        appointment_id = walkin.appointment.id

    def _build_token(token_no: int, token_scope: str, token_date) -> QueueToken:
        return QueueToken(
            id=uuid.uuid4(),
            patient_id=payload.patient_id,
            uhid=patient.uhid,
            appointment_id=appointment_id,
            department_id=payload.department_id,
            doctor_id=payload.doctor_id,
            token_no=token_no,
            token_scope=token_scope,
            token_date=token_date,
            queue_type=payload.queue_type,
            priority=payload.priority,
            priority_reason=payload.priority_reason,
            priority_assigned_by=_user_uuid(current_user.get("sub")),
            priority_assigned_at=now,
            status="checked_in",
            called_at=now,
            idempotency_key=payload.idempotency_key,
        )

    try:
        token = await allocate_and_create_token(
            session,
            _build_token,
            payload.queue_type,
            payload.department_id,
            current_user.get("timezone"),
        )
    except TokenAllocationConflict as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Could not allocate a unique token number right now; please retry.",
        ) from exc

    if earlier is not None:
        record_audit(session, current_user=current_user, action="SECOND_VISIT", resource_type="queue_token",
                     resource_id=token.id, patient_id=patient.id, reason=second_visit_reason,
                     old_value={"token_id": str(earlier.id), "token_no": earlier.token_no}, new_value={"token_no": token.token_no})
    if payload.priority != "normal" or payload.priority_reason:
        record_audit(
            session,
            current_user=current_user,
            action="CREATE",
            resource_type="queue_priority",
            resource_id=token.id,
            new_value={
                "priority": payload.priority,
                "reason": payload.priority_reason,
                "assigned_at": now,
            },
        )

    # --- Determine consultation fee and whether to request upfront payment ---
    doctor = await session.get(Doctor, payload.doctor_id) if payload.doctor_id else None

    # visits.facility_id is NOT NULL since 0092: the walk-in session's facility, else the default one.
    if walkin is not None:
        visit_facility_id = walkin.appointment.facility_id
    elif linked_appt is not None:
        visit_facility_id = linked_appt.facility_id
    else:
        facility = await default_facility(session)
        visit_facility_id = facility.id if facility else None

    # A-13: the visit is priced under the patient's rate plan (else the default plan); the fee comes from the tariff.
    visit_rate_plan_id = await tariff.visit_plan_id(session, patient.rate_plan_id)
    fee = (await tariff.consultation_fee(session, doctor, rate_plan_id=visit_rate_plan_id,
                                         facility_id=visit_facility_id, on=await tariff.tenant_today(session))
           if doctor else Decimal("0"))
    # A-17: the doctor's free follow-up rule decides the waiver; the client flag can no longer force one.
    try:
        follow = await follow_up.apply_at_check_in(session, payload.patient_id, doctor,
                                                   requested=payload.waive_fee and fee > 0, now=now)
    except follow_up.FollowUpNotEligible as exc:
        await session.rollback()
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    waive_fee = follow.eligible and fee > 0
    needs_payment = fee > 0 and not waive_fee

    # Canonical OPD lifecycle — not billing state.
    visit = Visit(
        id=uuid.uuid4(),
        facility_id=visit_facility_id,
        rate_plan_id=visit_rate_plan_id,
        patient_id=payload.patient_id,
        uhid=patient.uhid,
        doctor_id=payload.doctor_id,
        appointment_id=appointment_id,
        department_id=payload.department_id,
        status=VisitStatus.REGISTERED.value,
        arrived_at=now,
        registered_at=now,
        follow_up_of_visit_id=follow.index_visit_id if waive_fee else None,
    )
    session.add(visit)
    # Flush visit so its PK exists in the DB before invoice FK references it
    await session.flush()

    # Persist visit_id on the token so list queries can surface payment status
    token.visit_id = visit.id

    # Reception hands off to the nurse queue; must not skip ahead to doctor consultation.
    await VisitWorkflowService.transition(
        session,
        visit,
        VisitStatus.WAITING_FOR_NURSE,
        current_user.get("sub"),
        VisitTransitionSource.RECEPTION,
    )

    if linked_appt is not None:
        set_status(session, linked_appt, "checked_in", actor_id(current_user))
    checked_in_appt = walkin.appointment if walkin is not None else linked_appt
    if checked_in_appt is not None:
        emit_event(session, EventType.APPOINTMENT_CHECKED_IN, ("appointment", checked_in_appt.id), {
            **appointment_payload(checked_in_appt),
            "visit_id": visit.id,
            "token_id": token.id,
            "token_no": token.token_no,
            "queue_type": token.queue_type,
        })

    # A-14: open the visit's consolidated bill with the consultation line (or a ₹0 paid bill for a waived follow-up)
    invoice = await registration_bill(session, visit, doctor, fee, waive_fee=waive_fee,
                                      uhid=patient.uhid, now=now)
    needs_payment = needs_payment and invoice.balance > 0        # A-31: or it is part of a package

    await session.commit()
    await session.refresh(token)

    dept = await session.get(Department, payload.department_id) if payload.department_id else None
    if not doctor:  # may have been fetched above already; re-fetch only if None
        doctor = await session.get(Doctor, payload.doctor_id) if payload.doctor_id else None

    tenant = current_user.get("tenant_schema", "public")

    # Create a Razorpay order with the hospital's own keys and push it to the POS screen. The registration is
    # already committed: without the Razorpay feature or a Razorpay connection the invoice simply stays open
    # for payment at the counter.
    rz_keys = None
    if invoice and needs_payment:
        try:
            await ensure_feature_enabled("razorpay", current_user, session)
            rz_keys = await tenant_razorpay_keys(session, tenant)
        except HTTPException:
            rz_keys = None
    if invoice and needs_payment and rz_keys:
        razorpay_order = await asyncio.to_thread(
            create_razorpay_order,
            amount_rupees=float(invoice.balance),
            receipt=str(invoice.id)[:40],
            key_id=rz_keys.key_id,
            key_secret=rz_keys.key_secret,
            notes={
                "tenant_schema": tenant,
                "invoice_id": str(invoice.id),
                "uhid": patient.uhid,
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
            "amount": int(Decimal(str(invoice.balance)) * 100),  # paise
            "amount_display": f"₹{invoice.balance:.0f}",
            "patient_name": f"{patient.first_name} {patient.last_name}".strip(),
            "uhid": patient.uhid,
            "description": f"Consultation Fee — Dr. {doctor.full_name}" if doctor else "Consultation Fee",
        })

    await ws_manager.broadcast(tenant, "queue:update", {
        "event": "token_issued",
        "queue_type": token.queue_type,
        "department_id": str(token.department_id) if token.department_id else None,
        "department_name": (await session.get(Department, token.department_id)).name if token.department_id else None,
        "doctor_name": doctor.full_name if doctor else None,
        "token_no": token.token_no,
        # Neutral priority flag only (no clinical reason) — the public display
        # must never render this as "Emergency"/clinical status, only as a
        # generic priority-handling indicator.
        "is_priority": token.priority != "normal",
        # No patient_name/patient_id/uhid/phone here — this channel is readable
        # by the unauthenticated public display board (see websocket/router.py).
        # Staff screens refresh full details from the authenticated REST API.
    })
    await ws_manager.broadcast(tenant, "visit:update", {
        "event": "visit_registered",
        "visit_id": str(visit.id),
        "patient_id": str(visit.patient_id),
        "department_id": str(visit.department_id) if visit.department_id else None,
    })

    result = QueueTokenRead.model_validate(token)
    result.patient_name = f"{patient.first_name} {patient.last_name}".strip()
    patient_labels.add_identity(result, patient, await tariff.tenant_today(session))
    result.patient_phone = patient.phone
    result.department_name = dept.name if dept else None
    result.doctor_name = doctor.full_name if doctor else None
    result.visit_id = visit.id
    return result


@router.get("", response_model=List[QueueTokenRead])
async def list_queue(
    queue_type: Optional[str] = Query(None),
    department_id: Optional[uuid.UUID] = Query(None),
    status_filter: Optional[str] = Query(None, alias="status"),
    session: AsyncSession = Depends(get_session),
    _: dict = Depends(require_role("operations_manager", "receptionist", "nurse", "doctor", "hospital_admin")),
):
    """Returns today's queue, sorted by priority then token_no."""
    today_start, _tomorrow = await today_window(session)
    stmt = (
        select(QueueToken, Patient)
        .join(Patient, QueueToken.patient_id == Patient.id)
        .where(QueueToken.issued_at >= today_start)
    )
    if queue_type:
        stmt = stmt.where(QueueToken.queue_type == queue_type)
    if department_id:
        stmt = stmt.where(QueueToken.department_id == department_id)
    if status_filter:
        stmt = stmt.where(QueueToken.status == status_filter)

    # Sort: priority ASC (emergency=0), then token_no ASC
    stmt = stmt.order_by(
        case(PRIORITY_ORDER, value=QueueToken.priority, else_=PRIORITY_ORDER["normal"]),
        QueueToken.token_no,
    )

    rows = (await session.execute(stmt)).all()
    flags_by_visit = await vital_flags.flags_for_visits(
        session, [token.visit_id for token, _ in rows if token.visit_id])   # A-49
    today = await tariff.tenant_today(session)
    items = []
    for token, patient in rows:
        item = QueueTokenRead.model_validate(token)
        item.vital_flags = flags_by_visit.get(token.visit_id, []) if token.visit_id else []
        item.patient_name = f"{patient.first_name} {patient.last_name}".strip()
        patient_labels.add_identity(item, patient, today)
        item.patient_phone = patient.phone
        if token.department_id:
            dept = await session.get(Department, token.department_id)
            item.department_name = dept.name if dept else None
        if token.doctor_id:
            doctor = await session.get(Doctor, token.doctor_id)
            item.doctor_name = doctor.full_name if doctor else None
        items.append(item)
    return items


@router.get("/summary", response_model=QueueSummaryRead)
async def queue_summary(
    session: AsyncSession = Depends(get_session),
    _: dict = Depends(require_role("operations_manager", "receptionist", "nurse", "doctor", "hospital_admin")),
):
    """Who waits now, of the patients who came today: the same day as the token list on the page."""
    today_start, _tomorrow = await today_window(session)
    visits = (await session.execute(
        select(Visit).where(
            func.coalesce(Visit.registered_at, Visit.created_at) >= today_start,
            Visit.status.in_([
                VisitStatus.WAITING_FOR_NURSE.value,
                VisitStatus.WAITING_FOR_DOCTOR.value,
            ])
        )
    )).scalars().all()
    return QueueSummaryRead(
        as_of=datetime.now(timezone.utc).isoformat(),
        waiting_for_nurse=QueueStageSummary(**queue_stage_summary(
            [visit for visit in visits if visit.status == VisitStatus.WAITING_FOR_NURSE.value],
            queue_timestamp="nurse_queue_at",
            threshold_seconds=settings.QUEUE_SLA_NURSE_MINUTES * 60,
        )),
        waiting_for_doctor=QueueStageSummary(**queue_stage_summary(
            [visit for visit in visits if visit.status == VisitStatus.WAITING_FOR_DOCTOR.value],
            queue_timestamp="doctor_queue_at",
            threshold_seconds=settings.QUEUE_SLA_DOCTOR_MINUTES * 60,
        )),
    )


@router.patch("/{token_id}", response_model=QueueTokenRead)
async def edit_token(
    token_id: uuid.UUID,
    payload: QueueTokenUpdate,
    session: AsyncSession = Depends(get_session),
    current_user: dict = Depends(require_role("receptionist", "hospital_admin")),
):
    """Edit department, doctor, or priority on a checked_in token.

    HMS-R011: another doctor or department moves the visit, its appointment and the fee as well (``token_desk.move``).
    """
    token, visit = await token_desk.locked_token(session, token_id, verb="edited")
    new_doctor = payload.doctor_id if payload.doctor_id != token.doctor_id else None
    new_department = payload.department_id if payload.department_id != token.department_id else None
    desk = token_desk.DeskResult()
    if new_doctor or new_department:
        # A new department keeps the current doctor only when the caller names that doctor again.
        try:
            desk = await token_desk.move(
                session, token, visit, doctor_id=payload.doctor_id, department_id=payload.department_id,
                override_reason=payload.walkin_override_reason, current_user=current_user)
        except WalkInRefused as exc:
            await session.rollback()
            raise _session_full(exc) from exc
        except WalkInError as exc:
            await session.rollback()
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    if payload.priority is not None:
        previous_priority = token.priority
        token.priority = payload.priority
        token.priority_reason = payload.priority_reason
        token.priority_assigned_by = _user_uuid(current_user.get("sub"))
        token.priority_assigned_at = datetime.now(timezone.utc)
        if previous_priority != payload.priority or payload.priority_reason:
            record_audit(
                session,
                current_user=current_user,
                action="UPDATE",
                resource_type="queue_priority",
                resource_id=token.id,
                patient_id=token.patient_id,
                old_value={"priority": previous_priority},
                new_value={"priority": payload.priority, "reason": payload.priority_reason},
            )

    await session.commit()
    await session.refresh(token)

    tenant = current_user.get("tenant_schema", "public")
    await ws_manager.broadcast(tenant, "queue:update", {
        "event": "token_updated",
        "token_id": str(token.id),
        "token_no": token.token_no,
        "status": token.status,
    })

    if new_doctor or new_department:
        await _announce_desk_change(tenant, token, "visit_moved")

    result = await _read(session, token)
    result.refund_due = desk.refund_due
    return result


@router.post("/{token_id}/cancel", response_model=QueueTokenRead)
async def cancel_token(
    token_id: uuid.UUID,
    payload: CancelTokenRequest,
    session: AsyncSession = Depends(get_session),
    current_user: dict = Depends(require_role("receptionist", "hospital_admin")),
):
    """Cancel a checked_in token with its visit, appointment and unpaid bill (HMS-R011). Notes are mandatory."""
    if not payload.notes.strip():
        raise HTTPException(status_code=422, detail="Cancellation notes are required")
    token, desk = await token_desk.cancel(session, token_id, payload.notes.strip(), current_user)

    await session.commit()
    await session.refresh(token)

    tenant = current_user.get("tenant_schema", "public")
    await ws_manager.broadcast(tenant, "queue:update", {
        "event": "token_cancelled",
        "token_id": str(token.id),
        "token_no": token.token_no,
    })

    await _announce_desk_change(tenant, token, "visit_cancelled")

    result = await _read(session, token)
    result.refund_due, result.open_charges = desk.refund_due, desk.open_charges
    return result


@router.patch("/{token_id}/status", response_model=QueueTokenRead)
async def update_token_status(
    token_id: uuid.UUID,
    payload: QueueTokenStatusUpdate,
    session: AsyncSession = Depends(get_session),
    current_user: dict = Depends(require_role("receptionist", "nurse", "doctor", "hospital_admin")),
):
    """Internal status transitions used by nurse/doctor flows to mark completed."""
    token = await session.get(QueueToken, token_id)
    if not token:
        raise HTTPException(status_code=404, detail="Token not found")

    token.status = payload.status
    if payload.status == "completed":
        token.completed_at = datetime.now(timezone.utc)

    await session.commit()
    await session.refresh(token)

    patient = await session.get(Patient, token.patient_id)
    dept = await session.get(Department, token.department_id) if token.department_id else None
    doctor = await session.get(Doctor, token.doctor_id) if token.doctor_id else None

    tenant = current_user.get("tenant_schema", "public")
    await ws_manager.broadcast(tenant, "queue:update", {
        "event": "token_updated",
        "token_id": str(token.id),
        "token_no": token.token_no,
        "queue_type": token.queue_type,
        "status": token.status,
    })

    result = QueueTokenRead.model_validate(token)
    if patient:
        result.patient_name = f"{patient.first_name} {patient.last_name}".strip()
        patient_labels.add_identity(result, patient, await tariff.tenant_today(session))
        result.patient_phone = patient.phone
    result.department_name = dept.name if dept else None
    result.doctor_name = doctor.full_name if doctor else None
    return result
