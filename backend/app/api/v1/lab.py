"""
Lab Orders API — manage lab tests ordered by doctors and enter results.
"""
import re
import uuid
from datetime import date, datetime, timedelta, timezone
from typing import Annotated, List, Optional

from fastapi import APIRouter, Depends, File, HTTPException, Query, Response, UploadFile, status
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import roles as user_roles
from app.api.dependencies import get_facility_id
from app.core.dependencies import require_role, require_feature
from app.db.engine import get_session
from app.models.tenant.doctor import Doctor
from app.models.tenant.lab_critical_alert import LabCriticalAlert
from app.models.tenant.lab_order import LabOrder, LabResult, LAB_STATUS_TRANSITIONS, can_transition_lab_order
from app.models.tenant.lab_result_correction import LabResultCorrection
from app.models.tenant.lab_sample import LabSample
from app.models.tenant.patient import Patient
from app.models.tenant.patient_route import PatientRouteStep
from app.models.tenant.visit import Visit
from app.schemas.lab_critical import CriticalAlertSummary, LabVerify
from app.schemas.lab import (
    LabCorrectionCreate, LabCorrectionRead, LabDecline, LabOrderBilled, LabOrderCreate, LabOrderRead, LabOrderToBill, LabPatientArrival, LabReject, LabReportVersion, LabResultCreate, LabResultRead, LabSampleRead,
    NurseLabOrderRead, ReceptionLabOrderRead,
)
from app.core.lab_report_pdf_service import build_sample_label_pdf
from app.services import lab_corrections, lab_critical, lab_payment, lab_report_document, lab_reports, lab_samples, patient_labels, tariff, worklist
from app.services.audit_service import record_audit
from app.services.clinical_visit_access import authorized_clinical_visit
from app.services.patient_routing import follow_lab
from app.services.lab_order_service import reject_duplicate_test_ids, snapshot_lab_test
from app.websocket.manager import ws_manager

router = APIRouter(dependencies=[Depends(require_feature("lab"))])

def validate_lab_transition(current_status: str, new_status: str) -> None:
    if new_status not in LAB_STATUS_TRANSITIONS:
        raise HTTPException(status_code=400, detail="Invalid lab order status")
    if not can_transition_lab_order(current_status, new_status):
        raise HTTPException(
            status_code=400,
            detail=f"Invalid lab order transition: {current_status} -> {new_status}",
        )


async def _doctor_id(session: AsyncSession, current_user: dict) -> uuid.UUID:
    doctor_id = await session.scalar(select(Doctor.id).where(
        Doctor.user_id == uuid.UUID(current_user["sub"]),
        Doctor.is_active.is_(True),
    ))
    if doctor_id is None:
        raise HTTPException(status_code=403, detail="Doctor account is not linked to an active Doctor record")
    return doctor_id


async def _scoped_order(
    session: AsyncSession,
    *,
    order_id: uuid.UUID,
    facility_id: uuid.UUID,
    current_user: dict,
    for_update: bool = False,
) -> LabOrder:
    stmt = select(LabOrder).where(
        LabOrder.id == order_id,
        LabOrder.facility_id == facility_id,
    )
    if current_user.get("role") == "doctor":
        stmt = stmt.join(Visit, Visit.id == LabOrder.visit_id).where(
            Visit.doctor_id == await _doctor_id(session, current_user),
        )
    if for_update:
        stmt = stmt.with_for_update()
    order = await session.scalar(stmt)
    if order is None:
        raise HTTPException(status_code=404, detail="Lab order not found")
    return order


@router.post("", response_model=LabOrderRead, status_code=status.HTTP_201_CREATED)
async def create_lab_order(
    payload: LabOrderCreate,
    session: AsyncSession = Depends(get_session),
    current_user: dict = Depends(require_role("doctor", "hospital_admin")),
    facility_id: uuid.UUID = Depends(get_facility_id),
):
    """Doctor creates a lab order for a visit."""
    visit = await authorized_clinical_visit(
        session, visit_id=payload.visit_id, current_user=current_user, facility_id=facility_id,
    )

    patient = await session.get(Patient, visit.patient_id)

    # Every test must reference an active Lab Test Master entry — the server
    # snapshots code/name/category/sample_type/unit/reference_range/price;
    # client-supplied values for those fields are never authoritative.
    reject_duplicate_test_ids([item.test_id for item in payload.tests])
    enriched_tests = [
        await snapshot_lab_test(session, item.test_id, notes=item.notes,
                                    rate_plan_id=visit.rate_plan_id, facility_id=visit.facility_id)
        for item in payload.tests
    ]

    order = LabOrder(
        id=uuid.uuid4(),
        visit_id=payload.visit_id,
        facility_id=visit.facility_id,
        uhid=patient.uhid if patient else None,
        tests=enriched_tests,
        status="ordered",
    )
    session.add(order)
    record_audit(
        session,
        current_user=current_user,
        action="CREATE",
        resource_type="lab_order",
        resource_id=order.id,
        patient_id=visit.patient_id,
        visit_id=order.visit_id,
        new_value={"status": order.status, "tests": order.tests},
    )
    await session.commit()
    await session.refresh(order)

    tenant = current_user.get("tenant_schema", "public")
    await ws_manager.broadcast(tenant, "lab:update", {
        "event": "lab_order_created",
        "order_id": str(order.id),
        "visit_id": str(order.visit_id),
    })

    return await _enrich_order(order, session, current_user)


@router.get("")
async def list_lab_orders(
    status_filter: Optional[str] = Query(None, alias="status"),
    visit_id: Optional[uuid.UUID] = Query(None),
    date_from: worklist.DateFrom = None,
    date_to: worklist.DateTo = None,
    search: Annotated[Optional[str], Query(max_length=40, description="A sample number (S-000123) or a UHID, whole")] = None,
    page: worklist.Page = 1,
    page_size: worklist.PageSize = worklist.DEFAULT_PAGE_SIZE,
    response: Response = None,
    session: AsyncSession = Depends(get_session),
    current_user: dict = Depends(require_role("nurse", "doctor", "lab_technician", "receptionist", "hospital_admin")),
    facility_id: uuid.UUID = Depends(get_facility_id),
):
    """One page of lab orders (HMS-R004): ordered or completed today, or older and not finished; all for one visit, and
    all that match a search (HMS-R050)."""
    search = (search or "").strip()
    start = await worklist.today_start(session)
    stmt = select(LabOrder).where(LabOrder.facility_id == facility_id, *await worklist.scope(
        session, LabOrder.ordered_at, start=start, date_from=date_from, date_to=date_to, everything=visit_id is not None or bool(search),
        still_open=LabOrder.status.not_in(("completed", "cancelled")),
        also_today=LabOrder.completed_at >= start))
    if status_filter:
        stmt = stmt.where(LabOrder.status == status_filter)
    if visit_id:
        stmt = stmt.where(LabOrder.visit_id == visit_id)

    if search:
        sample = re.fullmatch(r"[Ss]-?(\d{1,15})", search)
        stmt = stmt.where(LabOrder.id.in_(select(LabSample.lab_order_id).where(LabSample.number == int(sample[1]))) if sample
                          else func.upper(LabOrder.uhid) == search.upper())

    # Doctors may only ever see lab orders for visits assigned to them —
    # never every tenant lab order regardless of the visit_id filter above.
    if current_user.get("role") == "doctor":
        stmt = stmt.join(Visit, Visit.id == LabOrder.visit_id).where(
            Visit.doctor_id == await _doctor_id(session, current_user),
        )

    # Lab technicians act on everything except fully completed/rejected orders
    # — result_ready and verified must remain visible so they can verify and
    # complete them; hiding result_ready here was a bug (orders disappeared
    # right before verification).
    if user_roles.confined_to(current_user, "lab_technician") and not search:
        stmt = stmt.where(LabOrder.status.notin_(["completed", "cancelled"]))

    rows = await worklist.fetch(session, stmt, order_by=worklist.today_first(LabOrder.ordered_at, start),
                                key=LabOrder.id, page=page, page_size=page_size, response=response)
    contexts = await _contexts(rows, session, current_user)
    # HMS-R069: the smaller lists are for those whose roles all have one; the nurse's has more than reception's.
    project = _enrich
    if user_roles.confined_to(current_user, "nurse", "receptionist"):
        project = _nurse_projection if user_roles.holds(current_user, "nurse") else _reception_projection
    return [project(order, *contexts[order.id]) for order in rows]


DESK_ROLES = ("receptionist", "billing_officer", "hospital_admin")
TO_BILL_DAYS = 30


@router.get("/to-bill", response_model=List[LabOrderToBill])
async def lab_orders_to_bill(
    visit_id: Optional[uuid.UUID] = Query(None),
    session: AsyncSession = Depends(get_session),
    current_user: dict = Depends(require_role(*DESK_ROLES)),
    facility_id: uuid.UUID = Depends(get_facility_id),
):
    """HMS-R070, the billing desk: orders of the last 30 days that are not on a bill, oldest first, then those declined
    today. With ``visit_id`` all of that visit's."""
    start = await worklist.today_start(session)
    stmt = select(LabOrder).join(Visit, Visit.id == LabOrder.visit_id).where(
        LabOrder.facility_id == facility_id, Visit.status != "CANCELLED", LabOrder.status.not_in(lab_payment.DONE),
        or_(LabOrder.status != "cancelled", LabOrder.cancelled_at >= start)).order_by(LabOrder.ordered_at)
    stmt = (stmt.where(LabOrder.visit_id == visit_id) if visit_id
            else stmt.where(LabOrder.ordered_at >= start - timedelta(days=TO_BILL_DAYS)))
    orders = [o for o in (await session.scalars(stmt)).all() if o.tests]
    billed = await lab_payment.payments(session, orders)
    orders = [o for o in orders if o.id not in billed]
    states = await lab_payment.states(session, orders, current_user)
    visits = await worklist.load(session, Visit, (o.visit_id for o in orders))
    patients = await worklist.load(session, Patient, (v.patient_id for v in visits.values()))
    doctors = await worklist.load(session, Doctor, (v.doctor_id for v in visits.values()))
    items = []
    for order in sorted(orders, key=lambda o: o.status == "cancelled"):
        visit, prices = visits[order.visit_id], [t.get("price") for t in order.tests]
        patient, doctor = patients[visit.patient_id], doctors.get(visit.doctor_id)
        items.append(LabOrderToBill(
            id=order.id, visit_id=visit.id, patient_name=f"{patient.first_name} {patient.last_name}".strip(), uhid=patient.uhid,
            doctor_name=doctor.full_name if doctor else None, ordered_at=order.ordered_at,
            tests=[t.get("test_name") or t.get("test") or "Lab test" for t in order.tests],
            amount=None if None in prices else sum((tariff.money(p) for p in prices), tariff.money(0)),
            holds_lab=states[order.id] == "waiting", declined=order.status == "cancelled", decline_reason=order.cancel_reason))
    return items


async def _tell(current_user: dict, order: LabOrder, event: str) -> None:
    """The desks listen to visit:update, the lab to both."""
    await ws_manager.broadcast(current_user.get("tenant_schema", "public"), "visit:update", {
        "event": event, "order_id": str(order.id), "visit_id": str(order.visit_id)})


@router.post("/{order_id}/bill", response_model=LabOrderBilled)
async def bill_lab_order(
    order_id: uuid.UUID,
    session: AsyncSession = Depends(get_session),
    current_user: dict = Depends(require_role(*DESK_ROLES)),
    facility_id: uuid.UUID = Depends(get_facility_id),
):
    """HMS-R070, the billing desk: put the tests on the visit's lab bill. Calling it again returns the same bill."""
    order, invoice = await lab_payment.bill(session, order_id, facility_id, current_user)
    result = LabOrderBilled(id=order.id, visit_id=order.visit_id, invoice_id=invoice.id)
    await session.commit()
    await _tell(current_user, order, "lab_order_billed")
    return result


@router.post("/{order_id}/decline", response_model=LabOrderToBill)
async def decline_lab_order(
    order_id: uuid.UUID,
    payload: LabDecline,
    session: AsyncSession = Depends(get_session),
    current_user: dict = Depends(require_role(*DESK_ROLES)),
    facility_id: uuid.UUID = Depends(get_facility_id),
):
    """HMS-R070, the billing desk: the patient does not want the tests. Nothing is billed."""
    order = await lab_payment.decline(session, order_id, facility_id, payload.reason, current_user)
    await follow_lab(session, order, current_user)
    await session.commit()
    await _tell(current_user, order, "lab_order_declined")
    return next(item for item in await lab_orders_to_bill(visit_id=order.visit_id, session=session, current_user=current_user,
                                                          facility_id=facility_id) if item.id == order.id)


@router.patch("/{order_id}/status", response_model=LabOrderRead)
async def update_lab_order_status(
    order_id: uuid.UUID,
    new_status: str,
    session: AsyncSession = Depends(get_session),
    current_user: dict = Depends(require_role("lab_technician", "hospital_admin")),
    facility_id: uuid.UUID = Depends(get_facility_id),
):
    """Advance a lab order through its independent lifecycle."""
    order = await _scoped_order(session, order_id=order_id, facility_id=facility_id, current_user=current_user, for_update=True)
    if new_status in ("result_ready", "verified"):
        raise HTTPException(status_code=400, detail="Use the result-entry or verification endpoint for this transition")
    validate_lab_transition(order.status, new_status)
    if new_status in ("sample_pending", "sample_collected"):
        await lab_payment.require_paid(session, order, current_user)   # HMS-R070
    old_status = order.status
    now = datetime.now(timezone.utc)
    order.status = new_status
    sample = None
    if new_status == "sample_collected":
        sample = await lab_samples.collect(session, order, by=uuid.UUID(current_user["sub"]), now=now)   # HMS-R018
    elif new_status == "processing":
        order.processing_started_at = order.processing_started_at or now
    elif new_status == "completed":
        order.completed_at = order.completed_at or now
    await follow_lab(session, order, current_user)   # HMS-R007
    record_audit(
        session,
        current_user=current_user,
        action="UPDATE",
        resource_type="lab_order",
        resource_id=order.id,
        patient_id=(await session.get(Visit, order.visit_id)).patient_id,
        visit_id=order.visit_id,
        old_value={"status": old_status},
        new_value={"status": new_status, **({"sample": sample.label, "attempt": sample.attempt} if sample else {})},
    )
    await session.commit()
    await session.refresh(order)

    tenant = current_user.get("tenant_schema", "public")
    await ws_manager.broadcast(tenant, "lab:update", {
        "event": "lab_order_status",
        "order_id": str(order.id),
        "status": order.status,
    })
    return await _enrich_order(order, session, current_user)


@router.post("/{order_id}/reject", response_model=LabOrderRead)
async def reject_lab_order(
    order_id: uuid.UUID,
    payload: LabReject,
    session: AsyncSession = Depends(get_session),
    current_user: dict = Depends(require_role("lab_technician", "hospital_admin")),
    facility_id: uuid.UUID = Depends(get_facility_id),
):
    """Reject the sample, with the reason (HMS-R018). Moving the order to ``sample_pending`` asks for a new one."""
    order = await _scoped_order(session, order_id=order_id, facility_id=facility_id, current_user=current_user, for_update=True)
    if order.status not in ("sample_collected", "processing"):
        raise HTTPException(status_code=400, detail="Can only reject after sample collection")
    old_status = order.status
    order.status = "rejected"
    sample = await lab_samples.reject(session, order, reason=payload.reason, by=uuid.UUID(current_user["sub"]),
                                      now=datetime.now(timezone.utc))
    await follow_lab(session, order, current_user)   # HMS-R007
    record_audit(
        session,
        current_user=current_user,
        action="UPDATE",
        resource_type="lab_order",
        resource_id=order.id,
        visit_id=order.visit_id,
        old_value={"status": old_status},
        new_value={"status": "rejected", "sample": sample.label},
        reason=payload.reason,
    )
    await session.commit()
    await session.refresh(order)

    tenant = current_user.get("tenant_schema", "public")
    await ws_manager.broadcast(tenant, "lab:update", {
        "event": "lab_order_rejected",
        "order_id": str(order.id),
        "visit_id": str(order.visit_id),
    })
    return await _enrich_order(order, session, current_user)


@router.post("/{order_id}/results", response_model=LabResultRead, status_code=status.HTTP_201_CREATED)
async def enter_lab_results(
    order_id: uuid.UUID,
    payload: LabResultCreate,
    session: AsyncSession = Depends(get_session),
    current_user: dict = Depends(require_role("lab_technician", "hospital_admin")),
    facility_id: uuid.UUID = Depends(get_facility_id),
):
    """Enter results for a processing lab order and mark it result-ready."""
    order = await _scoped_order(session, order_id=order_id, facility_id=facility_id, current_user=current_user, for_update=True)
    if order.status != "processing":
        raise HTTPException(status_code=400, detail="Results can only be entered while processing")

    visit = await session.get(Visit, order.visit_id)
    patient = await session.get(Patient, visit.patient_id) if visit else None
    result = LabResult(
        id=uuid.uuid4(),
        lab_order_id=order_id,
        uhid=patient.uhid if patient else None,
        results=payload.results,
        notes=payload.notes,
        reported_by_user_id=uuid.UUID(current_user["sub"]),
    )
    lab_critical.store_flags(result, await lab_critical.assess(   # HMS-R017
        session, order, payload.results, payload.critical_flags, patient))
    session.add(result)
    order.status = "result_ready"
    order.result_ready_at = order.result_ready_at or datetime.now(timezone.utc)
    await follow_lab(session, order, current_user)   # HMS-R007
    record_audit(
        session,
        current_user=current_user,
        action="CREATE",
        resource_type="lab_result",
        resource_id=result.id,
        visit_id=order.visit_id,
        new_value={"results": payload.results, "notes": payload.notes, "status": order.status, "flags": result.flags},
    )
    await session.commit()
    await session.refresh(result)

    tenant = current_user.get("tenant_schema", "public")
    await ws_manager.broadcast(tenant, "lab:update", {
        "event": "lab_results_entered",
        "order_id": str(order_id),
        "visit_id": str(order.visit_id),
    })
    await ws_manager.broadcast(tenant, "visit:update", {
        "event": "lab_results_ready",
        "visit_id": str(order.visit_id),
    })
    return result


@router.post("/{order_id}/verify", response_model=LabOrderRead)
async def verify_lab_results(
    order_id: uuid.UUID,
    payload: Optional[LabVerify] = None,
    session: AsyncSession = Depends(get_session),
    current_user: dict = Depends(require_role("lab_technician", "hospital_admin")),
    facility_id: uuid.UUID = Depends(get_facility_id),
):
    from app.services.lab_billing_service import create_lab_invoice_if_needed
    
    order = await _scoped_order(session, order_id=order_id, facility_id=facility_id, current_user=current_user, for_update=True)
    validate_lab_transition(order.status, "verified")
    result = (await session.execute(
        select(LabResult).where(LabResult.lab_order_id == order_id)
    )).scalar_one_or_none()
    if not result:
        raise HTTPException(status_code=400, detail="No results available for verification")
    await lab_samples.require_second_person(session, result, current_user)   # HMS-R018
    visit = await session.get(Visit, order.visit_id)
    patient = await session.get(Patient, visit.patient_id) if visit else None
    alerted = await lab_critical.confirm_before_verification(   # HMS-R017
        session, order, result, patient, confirmed=bool(payload and payload.critical_confirmed), current_user=current_user)
    result.verified_by_user_id = uuid.UUID(current_user["sub"])
    result.verified_at = datetime.now(timezone.utc)
    order.verified_at = result.verified_at
    order.status = "verified"
    record_audit(
        session,
        current_user=current_user,
        action="UPDATE",
        resource_type="lab_result",
        resource_id=result.id,
        visit_id=order.visit_id,
        old_value={"status": "result_ready"},
        new_value={"status": "verified", "verified_by_user_id": current_user.get("sub")},
    )
    
    # Create billing invoice for lab charges — transactional with verification:
    # if invoice creation fails, the whole verification (status change, result
    # verification fields, audit entry) must roll back rather than leave a
    # verified order with no required invoice. A retry after a rollback finds
    # the order still "result_ready" and can safely re-attempt both steps;
    # create_lab_invoice_if_needed's own unique-constraint idempotency check
    # guarantees only one invoice is ever created even under concurrent retries.
    try:
        await create_lab_invoice_if_needed(
            session,
            lab_order_id=order_id,
            visit_id=order.visit_id,
            tests=order.tests or [],
            patient_id=visit.patient_id if visit else None,
            current_user=current_user,
        )
    except Exception as exc:
        import logging
        logging.getLogger(__name__).exception("Failed to create lab invoice for order %s", order_id)
        await session.rollback()
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Lab verification requires a billing invoice, which could not be created. No changes were saved — please retry.",
        ) from exc
    # HMS-R007: after the bill, which is locked before the route everywhere
    await follow_lab(session, order, current_user)

    await session.commit()
    await session.refresh(order)
    # A-61: the doctor's "Waiting for test" list marks the patient back once results are verified
    await ws_manager.broadcast(current_user.get("tenant_schema", "public"), "visit:update", {
        "event": "lab_results_verified",
        "visit_id": str(order.visit_id),
    })
    if alerted:
        await ws_manager.broadcast(current_user.get("tenant_schema", "public"), "lab:update", {
            "event": "lab_critical_alert", "order_id": str(order.id), "visit_id": str(order.visit_id)})
    return await _enrich_order(order, session, current_user)


@router.post("/{order_id}/results/upload", response_model=LabResultRead)
async def upload_lab_report(
    order_id: uuid.UUID,
    file: UploadFile = File(...),
    session: AsyncSession = Depends(get_session),
    current_user: dict = Depends(require_role("lab_technician", "hospital_admin")),
    facility_id: uuid.UUID = Depends(get_facility_id),
):
    """Add or replace the order's report file (PDF, JPEG or PNG, up to 10 MB) before verification (HMS-R016)."""
    data = await file.read(lab_reports.MAX_BYTES + 1)
    order = await _scoped_order(session, order_id=order_id, facility_id=facility_id, current_user=current_user, for_update=True)
    result = (await session.execute(
        select(LabResult).where(LabResult.lab_order_id == order_id)
    )).scalar_one_or_none()
    if not result:
        raise HTTPException(status_code=404, detail="No result record yet — enter results first")
    row, replaced = await lab_reports.attach(session, order, result, data, by=uuid.UUID(current_user["sub"]))
    record_audit(
        session,
        current_user=current_user,
        action="UPDATE" if replaced else "CREATE",
        resource_type="lab_report_file",
        resource_id=row.id,
        visit_id=order.visit_id,
        old_value={"sha256": replaced.sha256} if replaced else None,
        new_value={"lab_order_id": str(order.id), "sha256": row.sha256, "content_type": row.content_type, "size_bytes": row.size_bytes},
    )
    await session.commit()
    await session.refresh(result)
    return result


@router.get("/{order_id}/results/report")
async def download_lab_report(
    order_id: uuid.UUID,
    session: AsyncSession = Depends(get_session),
    current_user: dict = Depends(require_role("doctor", "lab_technician", "hospital_admin")),
    facility_id: uuid.UUID = Depends(get_facility_id),
):
    """The report file itself (HMS-R016)."""
    await _scoped_order(session, order_id=order_id, facility_id=facility_id, current_user=current_user)
    return await lab_reports.respond(session, order_id)


# ── HMS-R050: the hospital's own report, its corrections, and the sample label ────────────────────────────────

def _schema(current_user: dict) -> str:
    return current_user.get("tenant_schema", "public")


def _inline_pdf(data: bytes, name: str) -> Response:
    return Response(content=data, media_type="application/pdf", headers={
        "Content-Disposition": f'inline; filename="{name}.pdf"', "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"})


@router.get("/{order_id}/report.pdf")
async def print_lab_report(
    order_id: uuid.UUID,
    version: Annotated[Optional[int], Query(ge=1, description="An earlier version; the present one when left out")] = None,
    session: AsyncSession = Depends(get_session),
    current_user: dict = Depends(require_role("doctor", "lab_technician", "hospital_admin")),
    facility_id: uuid.UUID = Depends(get_facility_id),
):
    """The report of verified results, made when it is first opened and never changed."""
    order = await _scoped_order(session, order_id=order_id, facility_id=facility_id, current_user=current_user, for_update=version is None)
    if version is None:
        document = await lab_report_document.ensure(session, order, current_user, _schema(current_user))
        await session.commit()
    else:
        document = next((d for d in await lab_report_document.versions(session, order.id) if d.version == version), None)
        if document is None:
            raise HTTPException(status_code=404, detail="There is no such version of the report")
    return _inline_pdf(await lab_report_document.read(document), f"lab-report-v{document.version}")


@router.get("/{order_id}/report/versions", response_model=List[LabReportVersion])
async def lab_report_versions(
    order_id: uuid.UUID,
    session: AsyncSession = Depends(get_session),
    current_user: dict = Depends(require_role("doctor", "lab_technician", "hospital_admin")),
    facility_id: uuid.UUID = Depends(get_facility_id),
):
    """Every version made so far, first to last."""
    await _scoped_order(session, order_id=order_id, facility_id=facility_id, current_user=current_user)
    return await lab_report_document.versions(session, order_id)


@router.post("/{order_id}/report/send", status_code=status.HTTP_202_ACCEPTED)
async def send_lab_report(
    order_id: uuid.UUID,
    session: AsyncSession = Depends(get_session),
    current_user: dict = Depends(require_role("lab_technician", "hospital_admin")),
    facility_id: uuid.UUID = Depends(get_facility_id),
):
    """Send the patient a link to the report, by the hospital's message service."""
    order = await _scoped_order(session, order_id=order_id, facility_id=facility_id, current_user=current_user, for_update=True)
    document = await lab_report_document.send(session, order, current_user, _schema(current_user))
    record_audit(session, current_user=current_user, action="SEND", resource_type="lab_report", resource_id=document.id,
                 visit_id=order.visit_id, new_value={"lab_order_id": str(order.id), "version": document.version})
    await session.commit()
    return {"status": "queued", "version": document.version}


@router.get("/{order_id}/label.pdf")
async def print_sample_label(
    order_id: uuid.UUID,
    copies: Annotated[int, Query(ge=1, le=10)] = 1,
    session: AsyncSession = Depends(get_session),
    current_user: dict = Depends(require_role("lab_technician", "hospital_admin")),
    facility_id: uuid.UUID = Depends(get_facility_id),
):
    """Labels for the tube (50 by 25 mm) with the sample number as a barcode (Code 128)."""
    order = await _scoped_order(session, order_id=order_id, facility_id=facility_id, current_user=current_user)
    label = await lab_report_document.label(session, order, _schema(current_user))
    return _inline_pdf(build_sample_label_pdf(label, copies), label["sample"])


async def _corrected(session: AsyncSession, order: LabOrder, current_user: dict, event: str, *, alerted: bool = False) -> LabOrderRead:
    await session.commit()
    await session.refresh(order)
    ids = {"order_id": str(order.id), "visit_id": str(order.visit_id)}
    await ws_manager.broadcast(_schema(current_user), "lab:update", {"event": event, **ids})
    if event == "lab_results_corrected":
        await ws_manager.broadcast(_schema(current_user), "visit:update", {"event": event, **ids})
    if alerted:
        await ws_manager.broadcast(_schema(current_user), "lab:update", {"event": "lab_critical_alert", **ids})
    return await _enrich_order(order, session, current_user)


@router.post("/{order_id}/correction", response_model=LabOrderRead, status_code=status.HTTP_201_CREATED)
async def enter_lab_correction(
    order_id: uuid.UUID,
    payload: LabCorrectionCreate,
    session: AsyncSession = Depends(get_session),
    current_user: dict = Depends(require_role("lab_technician", "hospital_admin")),
    facility_id: uuid.UUID = Depends(get_facility_id),
):
    """Enter the right values of verified results, with the reason. They count once the correction is verified."""
    order = await _scoped_order(session, order_id=order_id, facility_id=facility_id, current_user=current_user, for_update=True)
    await lab_corrections.enter(session, order, results=payload.results, notes=payload.notes or None, marked=payload.critical_flags,
                                reason=payload.reason, current_user=current_user)
    return await _corrected(session, order, current_user, "lab_correction_entered")


@router.post("/{order_id}/correction/verify", response_model=LabOrderRead)
async def verify_lab_correction(
    order_id: uuid.UUID,
    payload: Optional[LabVerify] = None,
    session: AsyncSession = Depends(get_session),
    current_user: dict = Depends(require_role("lab_technician", "hospital_admin")),
    facility_id: uuid.UUID = Depends(get_facility_id),
):
    """Put the waiting correction in force and make the next version of the report."""
    order = await _scoped_order(session, order_id=order_id, facility_id=facility_id, current_user=current_user, for_update=True)
    alerted = await lab_corrections.verify(session, order, confirmed=bool(payload and payload.critical_confirmed),
                                           current_user=current_user, schema=_schema(current_user))
    return await _corrected(session, order, current_user, "lab_results_corrected", alerted=alerted)


@router.post("/{order_id}/correction/withdraw", response_model=LabOrderRead)
async def withdraw_lab_correction(
    order_id: uuid.UUID,
    session: AsyncSession = Depends(get_session),
    current_user: dict = Depends(require_role("lab_technician", "hospital_admin")),
    facility_id: uuid.UUID = Depends(get_facility_id),
):
    """Drop the waiting correction; the verified results stay as they are."""
    order = await _scoped_order(session, order_id=order_id, facility_id=facility_id, current_user=current_user, for_update=True)
    await lab_corrections.withdraw(session, order, current_user=current_user)
    return await _corrected(session, order, current_user, "lab_correction_withdrawn")


@router.get("/{order_id}/results", response_model=LabResultRead)
async def get_lab_results(
    order_id: uuid.UUID,
    session: AsyncSession = Depends(get_session),
    current_user: dict = Depends(require_role("doctor", "lab_technician", "hospital_admin")),
    facility_id: uuid.UUID = Depends(get_facility_id),
):
    await _scoped_order(session, order_id=order_id, facility_id=facility_id, current_user=current_user)
    result = (await session.execute(
        select(LabResult).where(LabResult.lab_order_id == order_id)
    )).scalar_one_or_none()
    if not result:
        raise HTTPException(status_code=404, detail="No results yet for this lab order")
    return result


async def _contexts(orders: list[LabOrder], session: AsyncSession, current_user: dict) -> dict[uuid.UUID, tuple]:
    """Visit, patient, doctor, result, critical alert, samples, arrival and payment of each order, in one query per table (HMS-R004)."""
    visits = await worklist.load(session, Visit, (o.visit_id for o in orders))
    patients = await worklist.load(session, Patient, (v.patient_id for v in visits.values()))
    doctors = await worklist.load(session, Doctor, (v.doctor_id for v in visits.values()))
    results = {r.lab_order_id: r for r in (await session.scalars(
        select(LabResult).where(LabResult.lab_order_id.in_([o.id for o in orders])))).all()} if orders else {}
    critical = [order_id for order_id, r in results.items() if r.critical_flags or r.revision > 1]
    alerts = {a.lab_order_id: a for a in (await session.scalars(
        select(LabCriticalAlert).where(LabCriticalAlert.lab_order_id.in_(critical)))).all()} if critical else {}
    samples = await lab_samples.of_orders(session, [o.id for o in orders]) if orders else {}
    arrivals = await lab_samples.arrivals(session, orders) if orders else {}
    payment = await lab_payment.states(session, orders, current_user) if orders else {}
    today = await tariff.tenant_today(session)
    verified = [o.id for o in orders if o.status in lab_report_document.REPORTABLE]
    corrections = await lab_corrections.of_orders(session, verified) if verified else {}
    contexts = {}
    for order in orders:
        visit = visits.get(order.visit_id)
        contexts[order.id] = (visit, patients.get(visit.patient_id) if visit else None,
                              doctors.get(visit.doctor_id) if visit else None, results.get(order.id), alerts.get(order.id),
                              samples.get(order.id, []), arrivals.get(order.id), payment.get(order.id), today,
                              corrections.get(order.id, []))
    return contexts


def _nurse_projection(order: LabOrder, visit: Visit, patient: Patient, doctor: Doctor | None,
                      result: LabResult | None, *rest) -> NurseLabOrderRead:
    tests = [{
        "test_code": test.get("test_code"),
        "test_name": test.get("test_name") or test.get("test"),
        "sample_type": test.get("sample_type"),
        "collection_instructions": test.get("notes"),
    } for test in (order.tests or [])]
    critical = bool(
        order.status in {"verified", "completed"}
        and result
        and any(bool(value) for value in (result.critical_flags or {}).values())
    )
    return NurseLabOrderRead(
        id=order.id, patient_id=patient.id, patient_name=f"{patient.first_name} {patient.last_name}".strip(),
        visit_id=visit.id, appointment_id=visit.appointment_id, doctor_name=doctor.full_name if doctor else None,
        tests=tests, ordered_at=order.ordered_at, collection_status="completed" if order.sample_collected_at else "pending",
        sample_collected_at=order.sample_collected_at, status=order.status, critical_result=critical,
        uhid=patient.uhid,
    )


def _reception_projection(order: LabOrder, visit: Visit, patient: Patient, doctor: Doctor | None,
                          result: LabResult | None, *rest) -> ReceptionLabOrderRead:
    return ReceptionLabOrderRead(
        id=order.id, patient_id=patient.id, patient_name=f"{patient.first_name} {patient.last_name}".strip(),
        visit_id=visit.id, appointment_id=visit.appointment_id,
        test_names=[test.get("test_name") or test.get("test") or "Lab test" for test in (order.tests or [])],
        collection_completed=order.sample_collected_at is not None, status=order.status,
        uhid=patient.uhid,
    )


async def _enrich_order(order: LabOrder, session, current_user: dict) -> LabOrderRead:
    return _enrich(order, *(await _contexts([order], session, current_user))[order.id])


def _enrich(order: LabOrder, visit: Visit | None, patient: Patient | None, doctor: Doctor | None,
            lab_result: LabResult | None, alert: LabCriticalAlert | None, samples: list[LabSample],
            arrival: PatientRouteStep | None, payment: str | None, today: date,
            corrections: list[LabResultCorrection]) -> LabOrderRead:
    item = LabOrderRead.model_validate(order)
    # Legacy free-text prescriptions stored {"test_name": ...} with no
    # test_id/test_code — normalise those (read-compat only) to the older
    # {"test": ...} shape. Controlled Lab Test Master snapshots (test_id
    # present) are left untouched so test_code/category/sample_type/unit/
    # reference_range/price all remain visible to the frontend.
    if item.tests:
        normalised = []
        for t in item.tests:
            if isinstance(t, dict) and "test_name" in t and "test" not in t and not t.get("test_id"):
                t = {"test": t["test_name"], "notes": t.get("notes")}
            normalised.append(t)
        item.tests = normalised
    if patient:
        item.patient_name = f"{patient.first_name} {patient.last_name}".strip()
        patient_labels.add_identity(item, patient, today)
    if doctor:
        item.doctor_name = doctor.full_name
    if lab_result:
        item.result = LabResultRead.model_validate(lab_result)
    if alert:
        item.critical_alert = CriticalAlertSummary.model_validate(alert)
    item.samples = [LabSampleRead.model_validate(sample) for sample in samples]
    item.payment = payment
    item.corrections = [LabCorrectionRead.model_validate(row) for row in corrections]
    if arrival:
        item.patient_arrival = LabPatientArrival.model_validate(arrival)
    return item

