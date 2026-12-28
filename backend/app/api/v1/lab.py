"""
Lab Orders API — manage lab tests ordered by doctors and enter results.
"""
import asyncio
import uuid
from datetime import datetime, timezone
from typing import List, Optional

from fastapi import APIRouter, Depends, File, HTTPException, Query, Response, UploadFile, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.dependencies import get_facility_id
from app.core.dependencies import require_role, require_feature
from app.db.engine import get_session
from app.models.tenant.doctor import Doctor
from app.models.tenant.lab_critical_alert import LabCriticalAlert
from app.models.tenant.lab_order import LabOrder, LabResult, LAB_STATUS_TRANSITIONS, can_transition_lab_order
from app.models.tenant.patient import Patient
from app.models.tenant.visit import Visit
from app.schemas.lab_critical import CriticalAlertSummary, LabVerify
from app.schemas.lab import LabOrderCreate, LabOrderRead, LabResultCreate, LabResultRead, NurseLabOrderRead, ReceptionLabOrderRead
from app.services import lab_critical, worklist
from app.services.audit_service import record_audit
from app.services.clinical_visit_access import authorized_clinical_visit
from app.services.patient_routing import follow_lab
from app.services.lab_order_service import reject_duplicate_test_ids, snapshot_lab_test
from app.websocket.manager import ws_manager

router = APIRouter(dependencies=[Depends(require_feature("lab"))])

ALLOWED_MIME = {"application/pdf", "image/jpeg", "image/png", "image/jpg"}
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

    return await _enrich_order(order, session)


@router.get("")
async def list_lab_orders(
    status_filter: Optional[str] = Query(None, alias="status"),
    visit_id: Optional[uuid.UUID] = Query(None),
    date_from: worklist.DateFrom = None,
    date_to: worklist.DateTo = None,
    page: worklist.Page = 1,
    page_size: worklist.PageSize = worklist.DEFAULT_PAGE_SIZE,
    response: Response = None,
    session: AsyncSession = Depends(get_session),
    current_user: dict = Depends(require_role("nurse", "doctor", "lab_technician", "receptionist", "hospital_admin")),
    facility_id: uuid.UUID = Depends(get_facility_id),
):
    """One page of lab orders (HMS-R004): ordered or completed today, or older and not finished; all for one visit."""
    start = await worklist.today_start(session)
    stmt = select(LabOrder).where(LabOrder.facility_id == facility_id, *await worklist.scope(
        session, LabOrder.ordered_at, start=start, date_from=date_from, date_to=date_to, everything=visit_id is not None,
        still_open=LabOrder.status.not_in(("completed", "rejected", "cancelled")),
        also_today=LabOrder.completed_at >= start))
    if status_filter:
        stmt = stmt.where(LabOrder.status == status_filter)
    if visit_id:
        stmt = stmt.where(LabOrder.visit_id == visit_id)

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
    if current_user.get("role") == "lab_technician":
        stmt = stmt.where(LabOrder.status.notin_(["completed"]))

    rows = await worklist.fetch(session, stmt, order_by=worklist.today_first(LabOrder.ordered_at, start),
                                key=LabOrder.id, page=page, page_size=page_size, response=response)
    contexts = await _contexts(rows, session)
    project = {"nurse": _nurse_projection, "receptionist": _reception_projection}.get(current_user.get("role"), _enrich)
    return [project(order, *contexts[order.id]) for order in rows]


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
    old_status = order.status
    now = datetime.now(timezone.utc)
    order.status = new_status
    if new_status == "sample_collected":
        order.sample_collected_at = order.sample_collected_at or now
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
        new_value={"status": new_status},
    )
    await session.commit()
    await session.refresh(order)

    tenant = current_user.get("tenant_schema", "public")
    await ws_manager.broadcast(tenant, "lab:update", {
        "event": "lab_order_status",
        "order_id": str(order.id),
        "status": order.status,
    })
    return await _enrich_order(order, session)


@router.post("/{order_id}/reject", response_model=LabOrderRead)
async def reject_lab_order(
    order_id: uuid.UUID,
    session: AsyncSession = Depends(get_session),
    current_user: dict = Depends(require_role("lab_technician", "hospital_admin")),
    facility_id: uuid.UUID = Depends(get_facility_id),
):
    """Reject a sample (contaminated/insufficient) — resets order to 'ordered' for recollection."""
    order = await _scoped_order(session, order_id=order_id, facility_id=facility_id, current_user=current_user, for_update=True)
    if order.status not in ("sample_pending", "sample_collected", "processing"):
        raise HTTPException(status_code=400, detail="Can only reject after sample collection")
    old_status = order.status
    order.status = "rejected"
    await follow_lab(session, order, current_user)   # HMS-R007
    record_audit(
        session,
        current_user=current_user,
        action="UPDATE",
        resource_type="lab_order",
        resource_id=order.id,
        visit_id=order.visit_id,
        old_value={"status": old_status},
        new_value={"status": "rejected"},
        reason="Sample rejected",
    )
    await session.commit()
    await session.refresh(order)

    tenant = current_user.get("tenant_schema", "public")
    await ws_manager.broadcast(tenant, "lab:update", {
        "event": "lab_order_rejected",
        "order_id": str(order.id),
        "visit_id": str(order.visit_id),
    })
    return await _enrich_order(order, session)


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
        logging.getLogger(__name__).error(
            f"Failed to create lab invoice for order {order_id}: {exc}", exc_info=True
        )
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
    return await _enrich_order(order, session)


@router.post("/{order_id}/results/upload", response_model=LabResultRead)
async def upload_lab_report(
    order_id: uuid.UUID,
    file: UploadFile = File(...),
    session: AsyncSession = Depends(get_session),
    current_user: dict = Depends(require_role("lab_technician", "hospital_admin")),
    facility_id: uuid.UUID = Depends(get_facility_id),
):
    """Upload a PDF/image report file and attach it to the existing LabResult."""
    if file.content_type not in ALLOWED_MIME:
        raise HTTPException(status_code=400, detail="Only PDF, JPEG, and PNG files are allowed")

    order = await _scoped_order(session, order_id=order_id, facility_id=facility_id, current_user=current_user, for_update=True)
    result = (await session.execute(
        select(LabResult).where(LabResult.lab_order_id == order_id)
    )).scalar_one_or_none()
    if not result:
        raise HTTPException(status_code=404, detail="No result record yet — enter results first")

    # Build meaningful public_id: lab-reports/{UHID}_{PatientName}_{Tests}_{Date}
    visit = await session.get(Visit, order.visit_id) if order else None
    patient = await session.get(Patient, visit.patient_id) if visit else None

    def _safe(s: str) -> str:
        return s.replace(" ", "_").replace("/", "-")

    uhid = _safe(patient.uhid) if patient else "UNKNOWN"
    patient_name = _safe(f"{patient.first_name}_{patient.last_name}") if patient else "Patient"
    test_names = "-".join(
        _safe(t.get("test", t.get("test_name", "Test")))
        for t in (order.tests or [])
    ) or "Lab"
    date_str = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")

    # Determine resource type and preserve original file extension
    _MIME_TO_EXT = {
        "application/pdf": ".pdf",
        "image/jpeg": ".jpg",
        "image/jpg": ".jpg",
        "image/png": ".png",
    }
    _MIME_TO_FMT = {
        "image/jpeg": "jpg",
        "image/jpg": "jpg",
        "image/png": "png",
    }
    resource_type = "raw" if file.content_type == "application/pdf" else "image"
    file_ext = _MIME_TO_EXT.get(file.content_type or "", "")

    # For raw (PDF) the extension must be part of public_id so Cloudinary preserves it in the URL.
    # For images the extension is managed via the 'format' upload param instead.
    if resource_type == "raw":
        public_id = f"lab-reports/{uhid}_{patient_name}_{test_names}_{date_str}{file_ext}"
    else:
        public_id = f"lab-reports/{uhid}_{patient_name}_{test_names}_{date_str}"

    content = await file.read()

    # Upload to Cloudinary
    from app.core.config import settings
    import cloudinary
    import cloudinary.uploader
    import io

    if not (settings.CLOUDINARY_CLOUD_NAME and settings.CLOUDINARY_API_KEY and settings.CLOUDINARY_API_SECRET):
        raise HTTPException(status_code=503, detail="File storage not configured (Cloudinary credentials missing)")

    cloudinary.config(
        cloud_name=settings.CLOUDINARY_CLOUD_NAME,
        api_key=settings.CLOUDINARY_API_KEY,
        api_secret=settings.CLOUDINARY_API_SECRET,
        secure=True,
    )

    # Delete old Cloudinary file if present (best-effort)
    if result.report_url and result.report_url.startswith("https://res.cloudinary.com"):
        try:
            old_public_id = result.report_url.split("/upload/")[-1]
            # Strip version prefix (v1234567890/) if present
            if old_public_id.startswith("v") and "/" in old_public_id:
                old_public_id = old_public_id.split("/", 1)[1]
            # For images (Cloudinary appends extension to URL), strip it for the API call
            if resource_type == "image" and "." in old_public_id.split("/")[-1]:
                old_public_id = old_public_id.rsplit(".", 1)[0]
            await asyncio.to_thread(cloudinary.uploader.destroy, old_public_id, resource_type=resource_type)
        except Exception:
            pass  # non-critical

    upload_kwargs: dict = dict(
        public_id=public_id,
        resource_type=resource_type,
        overwrite=False,
        type="upload",
    )
    # Force the original image format so Cloudinary doesn't auto-convert to webp/avif
    if resource_type == "image" and file.content_type in _MIME_TO_FMT:
        upload_kwargs["format"] = _MIME_TO_FMT[file.content_type]

    upload_result = await asyncio.to_thread(cloudinary.uploader.upload, io.BytesIO(content), **upload_kwargs)

    result.report_url = upload_result["secure_url"]
    await session.commit()
    await session.refresh(result)
    return result


def signed_report_url(report_url: str) -> str:
    """A signed Cloudinary delivery URL for a stored lab report."""
    import cloudinary.utils
    from app.core.config import settings

    # Extract clean public_id from stored URL
    # Handles: s--sig--/v123/lab-reports/file.pdf  |  v123/lab-reports/file.pdf  |  lab-reports/file.pdf
    url_path = report_url.split("/upload/")[-1].split("?")[0]
    if url_path.startswith("s--") and "--/" in url_path:
        url_path = url_path.split("--/", 1)[1]
    if url_path.startswith("v") and "/" in url_path and url_path[1:].split("/")[0].isdigit():
        url_path = url_path.split("/", 1)[1]
    public_id = url_path

    resource_type = "raw"

    # Generate a signed delivery URL — bypasses account-level PDF delivery restrictions
    cloudinary.config(
        cloud_name=settings.CLOUDINARY_CLOUD_NAME,
        api_key=settings.CLOUDINARY_API_KEY,
        api_secret=settings.CLOUDINARY_API_SECRET,
        secure=True,
    )
    signed_url, _ = cloudinary.utils.cloudinary_url(
        public_id,
        resource_type=resource_type,
        type="upload",
        sign_url=True,
        secure=True,
    )

    return signed_url


@router.get("/{order_id}/results/report")
async def download_lab_report(
    order_id: uuid.UUID,
    session: AsyncSession = Depends(get_session),
    current_user: dict = Depends(require_role("doctor", "lab_technician", "hospital_admin")),
    facility_id: uuid.UUID = Depends(get_facility_id),
):
    """Return a short-lived signed Cloudinary URL for the lab report."""
    await _scoped_order(session, order_id=order_id, facility_id=facility_id, current_user=current_user)
    result = (await session.execute(
        select(LabResult).where(LabResult.lab_order_id == order_id)
    )).scalar_one_or_none()
    if not result or not result.report_url:
        raise HTTPException(status_code=404, detail="No report available for this order")

    return {"url": signed_report_url(result.report_url)}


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


async def _contexts(orders: list[LabOrder], session: AsyncSession) -> dict[uuid.UUID, tuple]:
    """Visit, patient, doctor, result and critical alert of each order, in one query per table (HMS-R004)."""
    visits = await worklist.load(session, Visit, (o.visit_id for o in orders))
    patients = await worklist.load(session, Patient, (v.patient_id for v in visits.values()))
    doctors = await worklist.load(session, Doctor, (v.doctor_id for v in visits.values()))
    results = {r.lab_order_id: r for r in (await session.scalars(
        select(LabResult).where(LabResult.lab_order_id.in_([o.id for o in orders])))).all()} if orders else {}
    critical = [order_id for order_id, r in results.items() if r.critical_flags]
    alerts = {a.lab_order_id: a for a in (await session.scalars(
        select(LabCriticalAlert).where(LabCriticalAlert.lab_order_id.in_(critical)))).all()} if critical else {}
    contexts = {}
    for order in orders:
        visit = visits.get(order.visit_id)
        contexts[order.id] = (visit, patients.get(visit.patient_id) if visit else None,
                              doctors.get(visit.doctor_id) if visit else None, results.get(order.id), alerts.get(order.id))
    return contexts


def _nurse_projection(order: LabOrder, visit: Visit, patient: Patient, doctor: Doctor | None,
                      result: LabResult | None, _alert: LabCriticalAlert | None) -> NurseLabOrderRead:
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
    )


def _reception_projection(order: LabOrder, visit: Visit, patient: Patient, doctor: Doctor | None,
                          result: LabResult | None, _alert: LabCriticalAlert | None) -> ReceptionLabOrderRead:
    return ReceptionLabOrderRead(
        id=order.id, patient_id=patient.id, patient_name=f"{patient.first_name} {patient.last_name}".strip(),
        visit_id=visit.id, appointment_id=visit.appointment_id,
        test_names=[test.get("test_name") or test.get("test") or "Lab test" for test in (order.tests or [])],
        collection_completed=order.sample_collected_at is not None, status=order.status,
    )


async def _enrich_order(order: LabOrder, session) -> LabOrderRead:
    return _enrich(order, *(await _contexts([order], session))[order.id])


def _enrich(order: LabOrder, visit: Visit | None, patient: Patient | None, doctor: Doctor | None,
            lab_result: LabResult | None, alert: LabCriticalAlert | None) -> LabOrderRead:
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
        item.patient_name = f"{patient.first_name} {patient.last_name}"
    if doctor:
        item.doctor_name = doctor.full_name
    if lab_result:
        item.result = LabResultRead.model_validate(lab_result)
    if alert:
        item.critical_alert = CriticalAlertSummary.model_validate(alert)
    return item

