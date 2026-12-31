"""
Visits API — create and manage OPD visits (visit lifecycle state machine).
"""
import uuid
from datetime import datetime, timezone
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy import and_, case, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import roles as user_roles
from app.api.dependencies import get_facility_id
from app.core.dependencies import require_role
from app.db.engine import get_session
from app.models.tenant.department import Department
from app.models.tenant.doctor import Doctor
from app.models.tenant.invoice import Invoice
from app.models.tenant.lab_order import LabOrder
from app.models.tenant.patient import Patient
from app.models.tenant.pharmacy_queue import PharmacyQueue
from app.models.tenant.patient_route import PatientRoute, PatientRouteStep
from app.models.tenant.prescription import Prescription
from app.models.tenant.nurse_department import NurseDepartment
from app.models.tenant.queue_token import QueueToken
from app.models.tenant.visit import Visit, VisitStatus
from app.schemas.visit import (
    SendForTest, VisitCoverRead, VisitCreate, VisitDispatch, VisitHandOver, VisitRead, VisitStatusUpdate, VisitTestWaitRead,
    VitalsSkipRead,
)
from app.schemas.tat import VisitTATRead
from app.services import (patient_allergies, patient_labels, patient_merge, payment_gate, tariff, visit_handover, visit_test_wait,
                          vital_flags, vitals_skip, worklist)
from app.services.audit_service import record_audit
from app.services.clinical_visit_access import authorized_clinical_visit, linked_doctor, require_assigned_doctor
from app.schemas.patient_allergy import AllergyRead
from app.services.queue_sla import PRIORITY_ORDER
from app.services.tat import build_visit_tat
from app.services.visit_workflow import VisitTransitionSource, VisitWorkflowService
from app.services.patient_routing import present_step
from app.websocket.manager import ws_manager

router = APIRouter()

ALLOWED_ROLES = ("receptionist", "nurse", "doctor", "billing_officer", "hospital_admin")


async def _complete_queue_token(visit: Visit, session: AsyncSession) -> None:
    """Mark this visit's checked-in queue token as completed."""
    token = (await session.execute(
        select(QueueToken)
        .where(
            and_(
                QueueToken.visit_id == visit.id,
                QueueToken.status == "checked_in",
            )
        )
        .order_by(QueueToken.issued_at.desc())
        .limit(1)
    )).scalars().first()
    if not token:
        # Legacy fallback for tokens issued before visit_id linkage existed.
        today_start = await worklist.today_start(session)
        token = (await session.execute(
            select(QueueToken)
            .where(
                and_(
                    QueueToken.visit_id.is_(None),
                    QueueToken.patient_id == visit.patient_id,
                    QueueToken.status == "checked_in",
                    QueueToken.issued_at >= today_start,
                )
            )
            .order_by(QueueToken.issued_at.desc())
            .limit(1)
        )).scalars().first()
    if token:
        token.status = "completed"
        token.completed_at = datetime.now(timezone.utc)


async def _prefill_fee(session: AsyncSession, visit: Visit, doctor: Doctor | None) -> float | None:
    """Consultation fee shown on the billing page: the tariff price for this visit's plan and facility (A-13)."""
    if doctor is None:
        return None
    fee = await tariff.consultation_fee(session, doctor, rate_plan_id=visit.rate_plan_id,
                                        facility_id=visit.facility_id, on=await tariff.tenant_today(session))
    return float(fee)


@router.post("", response_model=VisitRead, status_code=status.HTTP_201_CREATED)
async def create_visit(
    payload: VisitCreate,
    session: AsyncSession = Depends(get_session),
    current_user: dict = Depends(require_role(*ALLOWED_ROLES)),
    facility_id: uuid.UUID = Depends(get_facility_id),
):
    now = datetime.now(timezone.utc)
    try:   # A-52: never book onto a merged record
        await patient_merge.refuse_if_merged(session, payload.patient_id)
    except patient_merge.MergeError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    registering = await session.get(Patient, payload.patient_id)
    if registering is None:
        raise HTTPException(status_code=404, detail="Patient not found")
    visit = Visit(
        id=uuid.uuid4(),
        facility_id=facility_id,
        rate_plan_id=await tariff.visit_plan_id(session, registering.rate_plan_id),
        patient_id=payload.patient_id,
        uhid=registering.uhid,
        doctor_id=payload.doctor_id,
        appointment_id=payload.appointment_id,
        department_id=payload.department_id,
        status=VisitStatus.REGISTERED.value,
        arrived_at=now,
        registered_at=now,
    )
    session.add(visit)
    await session.commit()
    await session.refresh(visit)

    patient = await session.get(Patient, visit.patient_id)
    doctor = await session.get(Doctor, visit.doctor_id) if visit.doctor_id else None
    dept = await session.get(Department, visit.department_id) if visit.department_id else None

    result = VisitRead.model_validate(visit)
    result.patient_name = f"{patient.first_name} {patient.last_name}".strip() if patient else None
    patient_labels.add_identity(result, patient, await tariff.tenant_today(session))
    result.doctor_name = doctor.full_name if doctor else None
    result.department_name = dept.name if dept else None
    result.doctor_consultation_fee = await _prefill_fee(session, visit, doctor)
    return result


@router.get("", response_model=List[VisitRead])
async def list_visits(
    patient_id: Optional[uuid.UUID] = Query(None),
    status_filter: Optional[str] = Query(None, alias="status", description="One status, or several separated by commas"),
    department_id: Optional[uuid.UUID] = Query(None),
    open_only: bool = Query(False),
    vitals_owed: bool = False,
    date_from: worklist.DateFrom = None,
    date_to: worklist.DateTo = None,
    page: worklist.Page = 1,
    page_size: worklist.PageSize = worklist.DEFAULT_PAGE_SIZE,
    response: Response = None,
    session: AsyncSession = Depends(get_session),
    current_user: dict = Depends(require_role("operations_manager", *ALLOWED_ROLES)),
):
    """One page (HMS-R004): today's visits plus older ones still open; all of them for one patient or a date range.

    ``vitals_owed`` (HMS-R045), next to ``status``: also the patients who went to the doctor without vitals, which can
    still be taken."""
    # Normalize so case/legacy-alias differences between frontend and backend
    # (e.g. "registered" vs "REGISTERED") never silently return an empty list.
    statuses: set[str] = set()
    for name in status_filter.split(",") if status_filter else ():
        try:
            statuses.add(VisitStatus.normalize(name.strip()).value)
        except ValueError:
            raise HTTPException(status_code=422, detail=f"Unknown visit status '{name}'.")

    stmt = select(Visit)
    if patient_id:
        stmt = stmt.where(Visit.patient_id == patient_id)
    if statuses:
        wanted = Visit.status.in_(statuses)
        stmt = stmt.where(or_(wanted, vitals_skip.owed()) if vitals_owed else wanted)   # HMS-R045
    if open_only:
        stmt = stmt.where(Visit.closed_at == None)  # noqa: E711

    # Nurses are restricted to only their assigned departments — enforced server-side
    if user_roles.confined_to(current_user, "nurse"):
        nurse_id = uuid.UUID(current_user["sub"])
        nd_rows = (await session.execute(
            select(NurseDepartment.department_id).where(NurseDepartment.user_id == nurse_id)
        )).scalars().all()
        assigned_dept_ids = list(nd_rows)
        if not assigned_dept_ids:
            return []  # Nurse has no departments assigned — show nothing
        # If caller also passed a specific department_id, honour it only if it's in the nurse's list
        if department_id:
            if department_id not in assigned_dept_ids:
                return []  # Requested dept not assigned to this nurse
            stmt = stmt.where(Visit.department_id == department_id)
        else:
            stmt = stmt.where(Visit.department_id.in_(assigned_dept_ids))
    # Doctors are restricted to their own patients and only the doctor-ready queue
    elif current_user.get("role") == "doctor":
        doctor_row = (await session.execute(
            select(Doctor).where(Doctor.user_id == uuid.UUID(current_user["sub"]))
        )).scalar_one_or_none()
        if not doctor_row:
            return []  # Doctor account not linked to a Doctor record
        stmt = stmt.where(Visit.doctor_id == doctor_row.id)
        if not statuses:
            stmt = stmt.where(Visit.status == VisitStatus.WAITING_FOR_DOCTOR.value)
        if department_id:
            stmt = stmt.where(Visit.department_id == department_id)
    elif department_id:
        stmt = stmt.where(Visit.department_id == department_id)

    start = await worklist.today_start(session)
    for condition in await worklist.scope(
        session, Visit.created_at, start=start, date_from=date_from, date_to=date_to, everything=patient_id is not None,
        still_open=Visit.status.not_in((VisitStatus.CLOSED.value, VisitStatus.CANCELLED.value)),
    ):
        stmt = stmt.where(condition)
    # An emergency patient is on the first page however many are waiting.
    priority = (select(case(PRIORITY_ORDER, value=QueueToken.priority, else_=PRIORITY_ORDER["normal"])).where(QueueToken.visit_id == Visit.id)
                .order_by(QueueToken.issued_at.desc()).limit(1).correlate(Visit).scalar_subquery())
    rows = await worklist.fetch(
        session, stmt, order_by=worklist.today_first(Visit.created_at, start, func.coalesce(priority, PRIORITY_ORDER["normal"])),
        key=Visit.id, page=page, page_size=page_size, response=response)

    # Batch-fetch today's queue tokens to enrich visits with priority & token_no.
    # Keyed by visit_id first since a patient may have multiple same-day visits.
    token_by_visit: dict[uuid.UUID, QueueToken] = {}
    token_by_patient: dict[uuid.UUID, QueueToken] = {}
    if rows:
        visit_ids = [v.id for v in rows]
        patient_ids = [v.patient_id for v in rows]
        token_rows = (await session.execute(
            select(QueueToken)
            .where(
                or_(
                    QueueToken.visit_id.in_(visit_ids),
                    and_(QueueToken.visit_id.is_(None), QueueToken.patient_id.in_(patient_ids), QueueToken.issued_at >= start),
                )
            )
            .order_by(QueueToken.issued_at.asc())   # earliest first → latest overwrites in dict
        )).scalars().all()
        for t in token_rows:
            if t.visit_id:
                token_by_visit[t.visit_id] = t
            else:
                token_by_patient[t.patient_id] = t

    # Batch-fetch lab order visit_ids so we can populate has_lab_order flag
    lab_visit_ids: set[uuid.UUID] = set()
    if rows:
        dispatch_visit_ids = [v.id for v in rows]
        lab_rows = (await session.execute(
            select(LabOrder.visit_id).where(LabOrder.visit_id.in_(dispatch_visit_ids))
        )).scalars().all()
        lab_visit_ids = set(lab_rows)

    flags_by_visit = await vital_flags.flags_for_visits(session, [v.id for v in rows])   # A-49
    waits = await visit_test_wait.waits_for_visits(session, rows)   # A-61
    unpaid = await payment_gate.notices(session, rows)   # HMS-R043
    skipped = await vitals_skip.for_visits(session, rows)   # HMS-R045

    patients = await worklist.load(session, Patient, (v.patient_id for v in rows))
    doctors = await worklist.load(session, Doctor, (v.doctor_id for v in rows))
    departments = await worklist.load(session, Department, (v.department_id for v in rows))
    today = await tariff.tenant_today(session)
    fees: dict[tuple, float | None] = {}   # the same for every visit of a doctor on one rate plan

    items = []
    for v in rows:
        item = VisitRead.model_validate(v)
        item.payment_notice = unpaid.get(v.id)
        item.vitals_skip = VitalsSkipRead(**skipped[v.id]) if v.id in skipped else None
        item.vital_flags = flags_by_visit.get(v.id, [])
        item.test_wait = VisitTestWaitRead(**waits[v.id]) if v.id in waits else None
        patient, doctor, dept = patients.get(v.patient_id), doctors.get(v.doctor_id), departments.get(v.department_id)
        item.patient_name = f"{patient.first_name} {patient.last_name}".strip() if patient else None
        patient_labels.add_identity(item, patient, today)
        item.doctor_name = doctor.full_name if doctor else None
        item.department_name = dept.name if dept else None
        item.has_lab_order = v.id in lab_visit_ids
        fee_key = (v.doctor_id, v.rate_plan_id, v.facility_id)
        if fee_key not in fees:
            fees[fee_key] = await _prefill_fee(session, v, doctor)
        item.doctor_consultation_fee = fees[fee_key]
        qt = token_by_visit.get(v.id) or token_by_patient.get(v.patient_id)
        item.priority = qt.priority if qt else "normal"
        item.token_no = qt.token_no if qt else None
        items.append(item)

    # Today's visits first, then by priority (emergency, then urgent, first; same order as the queue) and token number. Tokens restart every day.
    is_older = {v.id: worklist.as_utc(v.created_at) < start for v in rows}
    items.sort(key=lambda x: (is_older[x.id], PRIORITY_ORDER.get(x.priority or "normal", PRIORITY_ORDER["normal"]), x.token_no or 999999))

    return items


@router.get("/cover", response_model=List[VisitCoverRead])
async def list_visits_to_cover(
    session: AsyncSession = Depends(get_session),
    current_user: dict = Depends(require_role("doctor")),
    facility_id: uuid.UUID = Depends(get_facility_id),
):
    """HMS-R003: colleagues' patients in the doctor's department who are waiting or in consultation."""
    doctor = await linked_doctor(session, current_user)
    return [VisitCoverRead(**row) for row in
            await visit_handover.visits_to_cover(session, doctor, facility_id)]


@router.post("/{visit_id}/hand-over", response_model=VisitRead)
async def hand_over_visit(
    visit_id: uuid.UUID,
    payload: VisitHandOver,
    session: AsyncSession = Depends(get_session),
    current_user: dict = Depends(require_role("doctor", "hospital_admin")),
    facility_id: uuid.UUID = Depends(get_facility_id),
):
    """HMS-R003: the assigned doctor is on leave or unavailable for long, so another doctor of the department takes
    the patient. A doctor takes over personally; a hospital admin may assign any doctor of the department."""
    visit = await visit_handover.hand_over(
        session, visit_id=visit_id, to_doctor_id=payload.doctor_id, reason=payload.reason,
        note=payload.note, current_user=current_user, facility_id=facility_id)
    await session.commit()
    tenant = current_user.get("tenant_schema", "public")
    await ws_manager.broadcast(tenant, "visit:update", {"event": "visit_handed_over", "visit_id": str(visit_id)})
    await ws_manager.broadcast(tenant, "queue:update", {"event": "token_updated", "visit_id": str(visit_id)})
    return await get_visit(visit_id, session, current_user)


@router.get("/{visit_id}", response_model=VisitRead)
async def get_visit(
    visit_id: uuid.UUID,
    session: AsyncSession = Depends(get_session),
    _: dict = Depends(require_role("operations_manager", *ALLOWED_ROLES)),
):
    visit = await session.get(Visit, visit_id)
    if not visit:
        raise HTTPException(status_code=404, detail="Visit not found")
    patient = await session.get(Patient, visit.patient_id)
    doctor = await session.get(Doctor, visit.doctor_id) if visit.doctor_id else None
    dept = await session.get(Department, visit.department_id) if visit.department_id else None
    result = VisitRead.model_validate(visit)
    result.patient_name = f"{patient.first_name} {patient.last_name}".strip() if patient else None
    patient_labels.add_identity(result, patient, await tariff.tenant_today(session))
    result.doctor_name = doctor.full_name if doctor else None
    result.department_name = dept.name if dept else None
    result.doctor_consultation_fee = await _prefill_fee(session, visit, doctor)
    token = (await session.scalars(select(QueueToken).where(QueueToken.visit_id == visit.id)
                                   .order_by(QueueToken.issued_at.desc()).limit(1))).first()
    if token:
        result.token_no, result.priority = token.token_no, token.priority
    banner = await patient_allergies.banner(session, visit.patient_id, visit)  # A-17
    result.allergies = [AllergyRead.model_validate(a) for a in banner["allergies"]]
    result.known_no_allergies = banner["known_no_allergies"]
    result.vital_flags = (await vital_flags.flags_for_visits(session, [visit.id])).get(visit.id, [])   # A-49
    skipped = await vitals_skip.for_visits(session, [visit])
    result.vitals_skip = VitalsSkipRead(**skipped[visit.id]) if skipped else None   # HMS-R045
    return result


@router.get("/{visit_id}/tat", response_model=VisitTATRead)
async def get_visit_tat(
    visit_id: uuid.UUID,
    session: AsyncSession = Depends(get_session),
    _: dict = Depends(require_role("operations_manager", *ALLOWED_ROLES)),
):
    """Return persisted operational timestamps and calculated TAT values."""
    visit = await session.get(Visit, visit_id)
    if not visit:
        raise HTTPException(status_code=404, detail="Visit not found")
    lab_order = (await session.execute(
        select(LabOrder).where(LabOrder.visit_id == visit_id).order_by(LabOrder.ordered_at.desc())
    )).scalars().first()
    invoice = (await session.execute(
        select(Invoice).where(Invoice.visit_id == visit_id).order_by(Invoice.created_at.desc())
    )).scalars().first()
    pharmacy_queue = None
    prescription = (await session.execute(
        select(Prescription).where(Prescription.visit_id == visit_id).order_by(Prescription.created_at.desc())
    )).scalars().first()
    if prescription:
        pharmacy_queue = (await session.execute(
            select(PharmacyQueue).where(PharmacyQueue.prescription_id == prescription.id)
        )).scalars().first()
    return build_visit_tat(
        visit,
        lab_order=lab_order,
        pharmacy_queue=pharmacy_queue,
        invoice=invoice,
    )


@router.patch("/{visit_id}/status", response_model=VisitRead)
async def transition_visit_status(
    visit_id: uuid.UUID,
    payload: VisitStatusUpdate,
    session: AsyncSession = Depends(get_session),
    current_user: dict = Depends(require_role("doctor", "hospital_admin")),
):
    """Call a waiting patient in (HMS-R001). This is the only move staff may ask for directly.

    Every other state is set by the action that earns it: check-in and token issue, pre-vitals, completing the
    consultation, cancelling the token.
    """
    if payload.status != VisitStatus.IN_CONSULTATION:
        raise HTTPException(status_code=409, detail=(
            "A visit can only be moved to IN_CONSULTATION here. Pre-vitals, completing the consultation and "
            "cancelling the token set the other states."))
    visit = await session.scalar(select(Visit).where(Visit.id == visit_id).with_for_update())
    if not visit:
        raise HTTPException(status_code=404, detail="Visit not found")
    await require_assigned_doctor(session, visit, current_user)   # HMS-R003
    await payment_gate.require_paid(session, visit)   # HMS-R043

    try:
        visit = await VisitWorkflowService.transition(
            session,
            visit,
            payload.status,
            current_user.get("sub"),
            VisitTransitionSource.DOCTOR if current_user.get("role") == "doctor" else "HOSPITAL_ADMIN",
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    await session.commit()
    await session.refresh(visit)

    tenant = current_user.get("tenant_schema", "public")
    await ws_manager.broadcast(tenant, "visit:update", {
        "event": "visit_status_changed",
        "visit_id": str(visit.id),
        "status": visit.status,
    })

    patient = await session.get(Patient, visit.patient_id)
    doctor = await session.get(Doctor, visit.doctor_id) if visit.doctor_id else None
    dept = await session.get(Department, visit.department_id) if visit.department_id else None
    result = VisitRead.model_validate(visit)
    result.patient_name = f"{patient.first_name} {patient.last_name}".strip() if patient else None
    patient_labels.add_identity(result, patient, await tariff.tenant_today(session))
    result.doctor_name = doctor.full_name if doctor else None
    result.department_name = dept.name if dept else None
    result.doctor_consultation_fee = await _prefill_fee(session, visit, doctor)
    return result


async def _change_test_wait(session: AsyncSession, visit_id: uuid.UUID, current_user: dict, facility_id: uuid.UUID,
                            event: str, change) -> Visit:
    """Apply ``change`` to the locked visit, audit it and refresh the open screens (A-61)."""
    visit = await authorized_clinical_visit(session, visit_id=visit_id, current_user=current_user,
                                            facility_id=facility_id)
    await session.refresh(visit, with_for_update=True)
    old_sent_at = visit.sent_for_test_at
    try:
        change(visit)
    except visit_test_wait.VisitTestWaitError as exc:
        await session.rollback()
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    record_audit(session, current_user=current_user, action="UPDATE", resource_type="visit_test_wait",
                 resource_id=visit.id, patient_id=visit.patient_id, visit_id=visit.id,
                 old_value={"sent_for_test_at": old_sent_at.isoformat() if old_sent_at else None},
                 new_value={"event": event,
                            "sent_for_test_at": visit.sent_for_test_at.isoformat() if visit.sent_for_test_at else None})
    await session.commit()
    await ws_manager.broadcast(current_user.get("tenant_schema", "public"), "visit:update",
                               {"event": event, "visit_id": str(visit.id)})
    return visit


@router.post("/{visit_id}/send-for-test", response_model=VisitTestWaitRead)
async def send_for_test(
    visit_id: uuid.UUID,
    payload: SendForTest,
    session: AsyncSession = Depends(get_session),
    current_user: dict = Depends(require_role("doctor", "hospital_admin")),
    facility_id: uuid.UUID = Depends(get_facility_id),
):
    """A-61: the patient leaves the room for a test; the visit stays IN_CONSULTATION and the next can be called."""
    visit = await _change_test_wait(session, visit_id, current_user, facility_id, "sent_for_test",
                                    lambda v: visit_test_wait.send(v, payload.note))
    return (await visit_test_wait.waits_for_visits(session, [visit]))[visit.id]


@router.post("/{visit_id}/call-back-in", status_code=status.HTTP_204_NO_CONTENT)
async def call_back_from_test(
    visit_id: uuid.UUID,
    session: AsyncSession = Depends(get_session),
    current_user: dict = Depends(require_role("doctor", "hospital_admin")),
    facility_id: uuid.UUID = Depends(get_facility_id),
) -> None:
    """A-61: the patient is with the doctor again. Allowed before every test is finished."""
    await _change_test_wait(session, visit_id, current_user, facility_id, "called_back_from_test",
                            visit_test_wait.call_back)


@router.post("/{visit_id}/dispatch", response_model=VisitRead, deprecated=True)
async def dispatch_visit(
    visit_id: uuid.UUID,
    payload: VisitDispatch,
    session: AsyncSession = Depends(get_session),
    current_user: dict = Depends(require_role("nurse", "receptionist", "hospital_admin")),
    facility_id: uuid.UUID = Depends(get_facility_id),
):
    """
    Nurse dispatch after prescription_done:
      - close    → visit → closed (hand prescription to patient, no extra billing)
      - billing  → visit → billing_pending (additional charges needed)
      - pharmacy → create PharmacyQueue + visit → dispatched_pharmacy
      - lab      → activate LabOrder + visit → dispatched_lab
    pharmacy and lab are independent — both can be dispatched for the same visit.
    """
    visit = await session.get(Visit, visit_id)
    if not visit or visit.facility_id != facility_id:
        raise HTTPException(status_code=404, detail="Visit not found")

    if payload.action == "close":
        if visit.status != VisitStatus.CLOSED.value:
            raise HTTPException(status_code=409, detail="Open consultations must be completed by the assigned doctor")
    else:
        route = (await session.execute(select(PatientRoute).where(PatientRoute.visit_id == visit.id, PatientRoute.facility_id == facility_id))).scalar_one_or_none()
        if not route:
            raise HTTPException(status_code=409, detail="No PF-1 routing journey exists for this visit")
        destination = {"pharmacy": "PHARMACY", "lab": "LAB", "billing": "BILLING"}[payload.action]
        step = (await session.execute(
            select(PatientRouteStep).where(PatientRouteStep.route_id == route.id, PatientRouteStep.destination == destination)
        )).scalar_one_or_none()
        if not step:
            raise HTTPException(status_code=409, detail=f"No {destination.lower()} route exists for this visit")
        await present_step(session, step.id, current_user, channel="LEGACY_DISPATCH")

    await session.commit()
    await session.refresh(visit)

    tenant = current_user.get("tenant_schema", "public")
    await ws_manager.broadcast(tenant, "visit:update", {
        "event": "visit_dispatched",
        "visit_id": str(visit.id),
        "action": payload.action,
        "status": visit.status,
    })
    if payload.action == "close":
        await ws_manager.broadcast(tenant, "queue:update", {"event": "token_completed", "patient_id": str(visit.patient_id)})
    if payload.action in ("pharmacy", "lab"):
        await ws_manager.broadcast(tenant, "queue:update", {"event": "token_completed", "patient_id": str(visit.patient_id)})
    if payload.action == "pharmacy":
        await ws_manager.broadcast(tenant, "pharmacy:update", {
            "event": "pharmacy_queue_created",
            "visit_id": str(visit.id),
        })

    patient = await session.get(Patient, visit.patient_id)
    doctor = await session.get(Doctor, visit.doctor_id) if visit.doctor_id else None
    dept = await session.get(Department, visit.department_id) if visit.department_id else None
    result = VisitRead.model_validate(visit)
    result.patient_name = f"{patient.first_name} {patient.last_name}".strip() if patient else None
    patient_labels.add_identity(result, patient, await tariff.tenant_today(session))
    result.doctor_name = doctor.full_name if doctor else None
    result.department_name = dept.name if dept else None
    result.doctor_consultation_fee = await _prefill_fee(session, visit, doctor)
    return result
