import uuid
from datetime import timedelta
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy import case, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import roles as user_roles
from app.core.dependencies import require_role
from app.api.dependencies import get_facility_id
from app.db.engine import get_session
from app.models.tenant.patient_route import PatientRoute, PatientRouteStep
from app.models.tenant.doctor import Doctor
from app.models.tenant.lab_order import LabOrder
from app.models.tenant.patient import Patient
from app.models.tenant.queue_token import QueueToken
from app.models.tenant.visit import Visit
from app.schemas.patient_route import PatientRouteRead, PatientRouteStepRead, PatientRouteWorkItem, RouteOutcomeRequest, RoutePresentationRequest, WaitingTimes
from app.services import lab_payment, patient_routing, patient_search, worklist
from app.services.patient_routing import (
    DESTINATION_ROLES, allowed_actions, expire_steps, present_step, record_outcome, transition_service_step,
)

router = APIRouter()
_READ_ROLES = ("doctor", "receptionist", "nurse", "pharmacist", "lab_technician", "billing_officer", "hospital_admin")
_PRESENT_ROLES = ("receptionist", "nurse", "hospital_admin", "pharmacist", "lab_technician", "billing_officer")


async def _load_route(session: AsyncSession, route_id: uuid.UUID) -> PatientRoute:
    route = (await session.execute(select(PatientRoute).where(PatientRoute.id == route_id))).scalar_one_or_none()
    if not route:
        raise HTTPException(status_code=404, detail="Route not found")
    return route


async def _read(route: PatientRoute, session: AsyncSession) -> PatientRouteRead:
    steps = (await session.execute(select(PatientRouteStep).where(PatientRouteStep.route_id == route.id).order_by(PatientRouteStep.created_at))).scalars().all()
    result = PatientRouteRead.model_validate(route)
    result.steps = [PatientRouteStepRead.model_validate(step) for step in steps]
    return result


@router.get("/visits/{visit_id}/routing", response_model=PatientRouteRead)
async def visit_routing(visit_id: uuid.UUID, session: AsyncSession = Depends(get_session), current_user: dict = Depends(require_role("operations_manager", *_READ_ROLES)), facility_id: uuid.UUID = Depends(get_facility_id)):
    route = (await session.execute(select(PatientRoute).where(PatientRoute.visit_id == visit_id, PatientRoute.facility_id == facility_id))).scalar_one_or_none()
    if not route:
        raise HTTPException(status_code=404, detail="Routing journey not found")
    if current_user.get("role") == "doctor":
        doctor = await session.scalar(select(Doctor).where(Doctor.user_id == uuid.UUID(str(current_user["sub"]))))
        visit = await session.get(Visit, visit_id)
        if not doctor or not visit or visit.doctor_id != doctor.id:
            raise HTTPException(status_code=404, detail="Routing journey not found")
    return await _read(route, session)


TABS = {"waiting": ("AWAITING_PATIENT",), "arrived": ("PRESENTED", "PRESENTED_LATE", "IN_SERVICE"), "not_arrived": ("NOT_PRESENTED",)}
SEARCH_DAYS = 30


@router.get("/routing/steps", response_model=list[PatientRouteWorkItem])
async def list_route_steps(
    destination: str | None = Query(None),
    status: str | None = Query(None),
    tab: Literal["waiting", "arrived", "not_arrived"] | None = Query(None, description="Today's steps of one tab of the routing screen"),
    q: str | None = Query(None, min_length=1, max_length=100, description=f"Name, phone, UHID or today's token; looks back {SEARCH_DAYS} days"),
    page: worklist.Page = 1,
    page_size: worklist.PageSize = worklist.DEFAULT_PAGE_SIZE,
    response: Response = None,
    session: AsyncSession = Depends(get_session),
    current_user: dict = Depends(require_role("operations_manager", *_READ_ROLES)),
    facility_id: uuid.UUID = Depends(get_facility_id),
):
    """With ``tab`` or ``q`` (HMS-R008): the routing screen, with the patient, token and doctor. Each department sees its
    own steps, also of patients still on their way; a doctor sees their own patients."""
    role = current_user.get("role")
    q = (q or "").strip()
    # Only department roles: their own steps. With reception, nurse or manager among the roles: everything.
    owned = ([d for d, r in DESTINATION_ROLES.items() if user_roles.holds(current_user, r)]
             if user_roles.confined_to(current_user, *DESTINATION_ROLES.values()) else [])
    stmt = select(PatientRouteStep).join(PatientRoute, PatientRoute.id == PatientRouteStep.route_id).where(PatientRoute.facility_id == facility_id)
    if owned:
        stmt = stmt.where(PatientRouteStep.destination.in_(owned))
    if destination:
        stmt = stmt.where(PatientRouteStep.destination == destination.upper())
    if status:
        stmt = stmt.where(PatientRouteStep.status == status.upper())

    if tab is None and not q:
        if role == "doctor":
            raise HTTPException(status_code=403, detail="Doctors must request an authorized Visit routing summary")
        if owned:
            stmt = stmt.where(PatientRouteStep.status.in_(["PRESENTED", "PRESENTED_LATE", "IN_SERVICE", "COMPLETED"]))
        elif status is None:
            stmt = stmt.where(PatientRouteStep.status == "AWAITING_PATIENT")
        return (await session.execute(stmt.order_by(PatientRouteStep.presentation_deadline_at).limit(100))).scalars().all()

    if role == "doctor":
        stmt = stmt.join(Visit, Visit.id == PatientRoute.visit_id).join(Doctor, Doctor.id == Visit.doctor_id).where(
            Doctor.user_id == uuid.UUID(str(current_user["sub"])))
    start = await worklist.today_start(session)
    if tab:
        stmt = stmt.where(PatientRouteStep.status.in_(TABS[tab]))
    if q:
        stmt = stmt.join(Patient, Patient.id == PatientRoute.patient_id).where(
            PatientRouteStep.created_at >= start - timedelta(days=SEARCH_DAYS),
            patient_search.matches(q, PatientRoute.visit_id, today_start=start))
        order = (case((PatientRouteStep.status.in_([s for names in TABS.values() for s in names]), 0), else_=1), PatientRouteStep.created_at.desc())
    else:
        stmt = stmt.where(PatientRouteStep.created_at >= start)
        order = (PatientRouteStep.presentation_deadline_at,)
    steps = await worklist.fetch(session, stmt, order_by=order, key=PatientRouteStep.id, page=page, page_size=page_size, response=response)
    return await _work_items(session, steps, current_user)


async def _work_items(session: AsyncSession, steps: list[PatientRouteStep], current_user: dict) -> list[PatientRouteWorkItem]:
    routes = await worklist.load(session, PatientRoute, (s.route_id for s in steps))
    patients = await worklist.load(session, Patient, (r.patient_id for r in routes.values()))
    visits = await worklist.load(session, Visit, (s.visit_id for s in steps))
    doctors = await worklist.load(session, Doctor, (v.doctor_id for v in visits.values()))
    tokens = dict((await session.execute(select(QueueToken.visit_id, QueueToken.token_no).where(
        QueueToken.visit_id.in_(visits)).order_by(QueueToken.issued_at))).all()) if visits else {}
    items, roles = [], user_roles.held(current_user)
    at_lab = {step.visit_id for step in steps if step.destination == "LAB"}
    orders = (await session.scalars(select(LabOrder).where(LabOrder.visit_id.in_(at_lab)))).all() if at_lab else []
    states = await lab_payment.states(session, orders, current_user)
    unpaid = {o.visit_id for o in orders if states[o.id] == "waiting"}
    for step in steps:
        item = PatientRouteWorkItem.model_validate(step)
        route, visit = routes[step.route_id], visits[step.visit_id]
        patient, doctor = patients[route.patient_id], doctors.get(visit.doctor_id)
        item.patient_name = f"{patient.first_name} {patient.last_name}".strip()
        item.uhid = patient.uhid
        item.token_no = tokens.get(step.visit_id)
        item.doctor_name = doctor.full_name if doctor else None
        item.pay_first = step.destination == "LAB" and step.visit_id in unpaid
        item.actions = allowed_actions(roles, step.destination, step.status)
        items.append(item)
    return items


@router.post("/routing/steps/{step_id}/present", response_model=PatientRouteStepRead)
async def present_route_step(step_id: uuid.UUID, payload: RoutePresentationRequest, session: AsyncSession = Depends(get_session), current_user: dict = Depends(require_role(*_PRESENT_ROLES))):
    step = await present_step(session, step_id, current_user, channel=payload.channel)
    await session.commit()
    return step
@router.post("/routing/steps/{step_id}/start", response_model=PatientRouteStepRead)
async def start_route_step(step_id: uuid.UUID, session: AsyncSession = Depends(get_session), current_user: dict = Depends(require_role(*_PRESENT_ROLES))):
    step = await transition_service_step(session, step_id, "IN_SERVICE", current_user)
    await session.commit()
    return step

@router.post("/routing/steps/{step_id}/complete", response_model=PatientRouteStepRead)
async def complete_route_step(step_id: uuid.UUID, session: AsyncSession = Depends(get_session), current_user: dict = Depends(require_role(*_PRESENT_ROLES))):
    step = await transition_service_step(session, step_id, "COMPLETED", current_user)
    await session.commit()
    return step


@router.post("/routing/steps/{step_id}/decline", response_model=PatientRouteStepRead)
async def decline_route_step(step_id: uuid.UUID, payload: RouteOutcomeRequest, session: AsyncSession = Depends(get_session), current_user: dict = Depends(require_role(*_PRESENT_ROLES))):
    step = await record_outcome(session, step_id, "DECLINED", current_user, reason=payload.reason, channel=payload.channel)
    await session.commit()
    return step


@router.post("/routing/steps/{step_id}/external", response_model=PatientRouteStepRead)
async def external_route_step(step_id: uuid.UUID, payload: RouteOutcomeRequest, session: AsyncSession = Depends(get_session), current_user: dict = Depends(require_role("receptionist", "nurse", "hospital_admin"))):
    step = await _load_step(session, step_id)
    target = "EXTERNAL_PURCHASE_CONFIRMED" if step.destination == "PHARMACY" else "EXTERNAL_LAB_CONFIRMED" if step.destination == "LAB" else "CANCELLED"
    result = await record_outcome(session, step_id, target, current_user, reason=payload.reason, channel=payload.channel)
    await session.commit()
    return result


@router.post("/routing/steps/{step_id}/cancel", response_model=PatientRouteStepRead)
async def cancel_route_step(step_id: uuid.UUID, payload: RouteOutcomeRequest, session: AsyncSession = Depends(get_session), current_user: dict = Depends(require_role("hospital_admin", "receptionist"))):
    result = await record_outcome(session, step_id, "CANCELLED", current_user, reason=payload.reason, channel=payload.channel)
    await session.commit()
    return result


@router.post("/routing/expire", response_model=dict)
async def expire_routing(session: AsyncSession = Depends(get_session), current_user: dict = Depends(require_role("hospital_admin")), facility_id: uuid.UUID = Depends(get_facility_id)):
    count = await expire_steps(session, current_user, facility_id=facility_id)
    await session.commit()
    return {"expired": count}


@router.get("/routing/waiting-times", response_model=WaitingTimes)
async def waiting_times(session: AsyncSession = Depends(get_session), current_user: dict = Depends(require_role("hospital_admin")), facility_id: uuid.UUID = Depends(get_facility_id)):
    return await patient_routing.waiting_times(session, current_user, facility_id)


@router.put("/routing/waiting-times", response_model=WaitingTimes)
async def save_waiting_times(payload: WaitingTimes, session: AsyncSession = Depends(get_session), current_user: dict = Depends(require_role("hospital_admin")), facility_id: uuid.UUID = Depends(get_facility_id)):
    saved = await patient_routing.save_waiting_times(session, current_user, facility_id, payload)
    await session.commit()
    return saved


async def _load_step(session: AsyncSession, step_id: uuid.UUID) -> PatientRouteStep:
    step = (await session.execute(select(PatientRouteStep).where(PatientRouteStep.id == step_id).with_for_update())).scalar_one_or_none()
    if not step:
        raise HTTPException(status_code=404, detail="Route step not found")
    return step
