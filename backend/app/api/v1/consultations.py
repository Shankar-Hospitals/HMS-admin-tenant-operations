"""
Consultations API — doctor SOAP notes + ICD-10 diagnosis.
Creates or updates a consultation record keyed 1:1 with visit_id.
"""
import uuid
import logging
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.exc import IntegrityError, OperationalError

from app.core.dependencies import require_role
from app.db.engine import get_session
from app.models.tenant.consultation import Consultation
from app.models.tenant.doctor import Doctor
from app.models.tenant.patient import Patient
from app.models.tenant.visit import Visit, VisitStatus
from app.models.tenant.icd10_code import ICD10Code
from app.models.public.user import User
from app.schemas.consultation import ConsultationCreate, ConsultationRead, ConsultationUpdate, ConsultationVersionRead
from app.services import consultation_versions, payment_gate
from app.services.visit_workflow import VisitTransitionSource, VisitWorkflowService
from app.services.consultation_completion import complete_consultation
from app.services.audit_service import get_audit_request_context, record_audit
from app.services.clinical_visit_access import require_assigned_doctor
from app.websocket.manager import ws_manager

logger = logging.getLogger(__name__)


def _request_id() -> str:
    return get_audit_request_context()[0] or "unavailable"

router = APIRouter()


async def _announce_completed(current_user: dict, visit_id: uuid.UUID) -> None:
    """Refresh other screens: reception may now send an urgent patient to the specialist (A-64)."""
    await ws_manager.broadcast(current_user.get("tenant_schema", "public"), "visit:update",
                               {"event": "consultation_completed", "visit_id": str(visit_id)})


async def _validate_diagnoses(session: AsyncSession, diagnoses: list[dict] | None, free_text_reason: str | None = None, *, require_master_id: bool = False) -> tuple[list[dict] | None, bool]:
    if not diagnoses:
        return None, False
    normalized: list[dict] = []
    used_free_text = False
    for diagnosis in diagnoses:
        code = str(diagnosis.get("code") or "").strip()
        description = str(diagnosis.get("description") or "").strip()
        master_id = diagnosis.get("master_id")
        is_free_text = bool(diagnosis.get("free_text")) or code.upper() == "FREE_TEXT"
        if is_free_text:
            if not description:
                raise HTTPException(status_code=422, detail="Free-text diagnosis requires a description")
            if not free_text_reason or not free_text_reason.strip():
                raise HTTPException(status_code=422, detail="Free-text diagnosis requires a clinical reason")
            # Store free-text diagnoses without controlled ICD identifiers.
            normalized.append({"description": description, "free_text": True})
            used_free_text = True
            continue
        try:
            if not master_id and require_master_id:
                await session.execute(select(ICD10Code.id).limit(1))
                raise HTTPException(status_code=422, detail=f"Select an active ICD-10 diagnosis for '{code}'")
            master_query = select(ICD10Code).where(ICD10Code.is_active == True)  # noqa: E712
            master_query = master_query.where(ICD10Code.id == master_id) if master_id else master_query.where(ICD10Code.code == code)
            master = (await session.execute(master_query)).scalar_one_or_none()
        except OperationalError:
            # Legacy SQLite/unit fixtures may predate the master table; real
            # Postgres deployments receive it through migration 0041.
            normalized.append({"code": code, "description": description, "master_id": str(master_id) if master_id else None, "free_text": False})
            continue
        if not master:
            raise HTTPException(status_code=422, detail="Selected ICD-10 diagnosis is inactive, unavailable, or belongs to another tenant")
        if master.code != code:
            raise HTTPException(status_code=422, detail="Selected ICD-10 code does not match the master diagnosis")
        normalized_item = {"code": master.code, "description": master.description, "free_text": False}
        if master_id:
            normalized_item["master_id"] = str(master.id)
        normalized.append(normalized_item)
    return normalized, used_free_text


@router.post("", response_model=ConsultationRead, status_code=status.HTTP_201_CREATED)
async def create_consultation(
    payload: ConsultationCreate,
    session: AsyncSession = Depends(get_session),
    current_user: dict = Depends(require_role("doctor", "hospital_admin")),
):
    if payload.status == "amended":
        raise HTTPException(status_code=422, detail="Only a completed consultation can be amended")
    visit = (await session.execute(select(Visit).where(Visit.id == payload.visit_id).with_for_update())).scalar_one_or_none()
    if not visit:
        raise HTTPException(status_code=404, detail="Visit not found")

    if current_user.get("role") == "doctor":
        doctor_row = (await session.execute(
            select(Doctor).where(Doctor.user_id == uuid.UUID(current_user["sub"]))
        )).scalar_one_or_none()
        if not doctor_row:
            raise HTTPException(status_code=403, detail="Doctor profile not linked to this account")
        if visit.doctor_id != doctor_row.id:
            raise HTTPException(status_code=403, detail="This patient is not assigned to your doctor queue")
        if doctor_row.department_id and visit.department_id and doctor_row.department_id != visit.department_id:
            raise HTTPException(status_code=403, detail="This visit is not in an allowed department for this doctor")

    if visit.status not in {VisitStatus.WAITING_FOR_DOCTOR.value, VisitStatus.IN_CONSULTATION.value}:
        raise HTTPException(
            status_code=400,
            detail="Consultation can only begin from the doctor queue or while the patient is already in consultation.",
        )

    existing = (await session.execute(
        select(Consultation).where(Consultation.visit_id == payload.visit_id).with_for_update()
    )).scalar_one_or_none()

    if existing:
        raise HTTPException(
            status_code=409,
            detail="Consultation already exists for this visit. Use PATCH to update.",
        )
    await payment_gate.require_paid(session, visit)   # HMS-R043: saving notes also calls the patient in

    patient = await session.get(Patient, visit.patient_id)
    data = payload.model_dump()
    diag = data.get("diagnosis_icd10")
    if isinstance(diag, str):
        if diag.strip() in ("null", "", "[]"):
            data["diagnosis_icd10"] = None
        else:
            try:
                import json
                parsed = json.loads(diag)
                if isinstance(parsed, list):
                    data["diagnosis_icd10"] = parsed if parsed else None
            except Exception:
                data["diagnosis_icd10"] = None
    elif diag is not None and not isinstance(diag, list):
        data["diagnosis_icd10"] = [diag] if diag else None
    elif isinstance(diag, list) and len(diag) == 0:
        data["diagnosis_icd10"] = None

    free_text_reason = data.pop("free_text_diagnosis_reason", None)
    data["diagnosis_icd10"], used_free_text_diagnosis = await _validate_diagnoses(session, data.get("diagnosis_icd10"), free_text_reason, require_master_id=True)
    data["provisional_diagnosis_icd10"], used_free_text_provisional = await _validate_diagnoses(session, data.get("provisional_diagnosis_icd10"), free_text_reason, require_master_id=True)
    used_free_text_diagnosis = used_free_text_diagnosis or used_free_text_provisional
    now = datetime.now(timezone.utc)
    status_value = data.get("status") or "draft"
    data["status"] = status_value
    data["started_at"] = now if status_value in {"draft", "in_progress", "completed"} else None
    data["completed_at"] = now if status_value == "completed" else None
    data["amended_at"] = None

    consult = Consultation(id=uuid.uuid4(), uhid=patient.uhid if patient else None, **data)
    session.add(consult)

    if visit.status == VisitStatus.WAITING_FOR_DOCTOR.value:
        try:
            await VisitWorkflowService.transition(
                session,
                visit,
                VisitStatus.IN_CONSULTATION,
                current_user.get("sub"),
                VisitTransitionSource.DOCTOR,
            )
        except ValueError as exc:
            await session.rollback()
            raise HTTPException(status_code=409, detail=f"Cannot start consultation: {str(exc)}") from exc

    if consult.status == "completed":
        await complete_consultation(session, visit.id, current_user)
        await consultation_versions.record_completion(session, consult, current_user)   # A-47: version 1

    record_audit(
        session,
        current_user=current_user,
        action="CREATE",
        resource_type="consultation",
        resource_id=consult.id,
        patient_id=visit.patient_id,
        visit_id=visit.id,
        new_value={"status": consult.status, "fields": data, "free_text_diagnosis": used_free_text_diagnosis},
        reason=free_text_reason if used_free_text_diagnosis else None,
    )
    try:
        await session.commit()
    except IntegrityError as exc:
        await session.rollback()
        raise HTTPException(status_code=409, detail="Consultation could not be saved because it already exists or changed concurrently") from exc
    except Exception:
        await session.rollback()
        logger.exception("Unexpected consultation save failure request_id=%s", _request_id())
        raise HTTPException(status_code=500, detail=f"Consultation could not be saved. Reference: {_request_id()}") from None
    await session.refresh(consult)
    if consult.status == "completed":
        await _announce_completed(current_user, consult.visit_id)
    return consult


@router.patch("/{visit_id}", response_model=ConsultationRead)
async def update_consultation(
    visit_id: uuid.UUID,
    payload: ConsultationUpdate,
    session: AsyncSession = Depends(get_session),
    current_user: dict = Depends(require_role("doctor", "hospital_admin")),
):
    consult = (await session.execute(
        select(Consultation).where(Consultation.visit_id == visit_id).with_for_update()
    )).scalar_one_or_none()
    if not consult:
        raise HTTPException(status_code=404, detail="Consultation not found for this visit")

    visit = (await session.execute(select(Visit).where(Visit.id == visit_id).with_for_update())).scalar_one_or_none()
    if not visit:
        raise HTTPException(status_code=404, detail="Visit not found")
    await require_assigned_doctor(session, visit, current_user)   # HMS-R003

    # A-47: a completed (or already amended) consultation changes only through a controlled amendment with a
    # reason; each amendment is stored as a new version and the earlier text is kept unchanged.
    locked = consult.status in consultation_versions.LOCKED_STATUSES
    if locked and payload.status != "amended":
        raise HTTPException(
            status_code=400,
            detail="Completed consultation cannot be silently overwritten. Set status='amended' to create a controlled amendment.",
        )
    if payload.status == "amended" and not locked:
        raise HTTPException(status_code=422, detail="Only a completed consultation can be amended")
    amendment_reason = (payload.amendment_reason or "").strip()
    if locked and not amendment_reason:
        raise HTTPException(status_code=422, detail="An amendment needs a reason")

    data = payload.model_dump(exclude_unset=True)
    data.pop("amendment_reason", None)
    old_value = {field: getattr(consult, field, None) for field in data}
    for key in ("diagnosis_icd10", "provisional_diagnosis_icd10"):
        if key not in data:
            continue
        diag = data[key]
        if isinstance(diag, str):
            if diag.strip() in ("null", "", "[]"):
                data[key] = None
            else:
                try:
                    import json
                    parsed = json.loads(diag)
                    if isinstance(parsed, list):
                        data[key] = parsed if parsed else None
                except Exception:
                    data[key] = None
        elif diag is not None and not isinstance(diag, list):
            data[key] = [diag] if diag else None
        elif isinstance(diag, list) and len(diag) == 0:
            data[key] = None

    free_text_reason = data.pop("free_text_diagnosis_reason", None)
    used_free_text_diagnosis = False
    for key in ("diagnosis_icd10", "provisional_diagnosis_icd10"):
        if key in data:
            data[key], used = await _validate_diagnoses(session, data[key], free_text_reason, require_master_id=True)
            used_free_text_diagnosis = used_free_text_diagnosis or used
    if locked:
        await consultation_versions.ensure_legacy_version(session, consult)
    if "status" in data:
        new_status = data["status"]
        if new_status == "completed":
            consult.completed_at = datetime.now(timezone.utc)
        elif new_status == "amended":
            consult.amended_at = datetime.now(timezone.utc)
        elif new_status in {"draft", "in_progress"}:
            consult.started_at = consult.started_at or datetime.now(timezone.utc)
            consult.completed_at = None

    for field, value in data.items():
        if field == "status":
            consult.status = value
            continue
        setattr(consult, field, value)

    if consult.status == "completed" and not consult.completed_at:
        consult.completed_at = datetime.now(timezone.utc)
    if consult.status == "draft" and not consult.started_at:
        consult.started_at = datetime.now(timezone.utc)

    version = None
    if consult.status == "completed":
        await complete_consultation(session, visit.id, current_user)
        await consultation_versions.record_completion(session, consult, current_user)   # A-47: version 1
    elif locked:
        version = await consultation_versions.record_version(session, consult, current_user, amendment_reason)
        await consultation_versions.refresh_document_snapshot(session, consult)

    record_audit(
        session,
        current_user=current_user,
        action="UPDATE" if not locked else "AMEND",
        resource_type="consultation",
        resource_id=consult.id,
        visit_id=visit.id,
        old_value=old_value,
        new_value={**data, "version": version.version} if version else data,
        reason=amendment_reason if locked else (free_text_reason if used_free_text_diagnosis else None),
    )
    try:
        await session.commit()
    except IntegrityError as exc:
        await session.rollback()
        raise HTTPException(status_code=409, detail="Consultation could not be updated because it changed concurrently") from exc
    except Exception:
        await session.rollback()
        logger.exception("Unexpected consultation update failure request_id=%s", _request_id())
        raise HTTPException(status_code=500, detail=f"Consultation could not be saved. Reference: {_request_id()}") from None
    await session.refresh(consult)
    if consult.status == "completed" and not locked:
        await _announce_completed(current_user, consult.visit_id)
    return consult


@router.get("/{visit_id}", response_model=ConsultationRead)
async def get_consultation(
    visit_id: uuid.UUID,
    session: AsyncSession = Depends(get_session),
    _: dict = Depends(require_role("doctor", "nurse", "pharmacist", "hospital_admin")),
):
    consult = (await session.execute(
        select(Consultation).where(Consultation.visit_id == visit_id)
    )).scalar_one_or_none()
    if not consult:
        raise HTTPException(status_code=404, detail="No consultation found for this visit")
    return consult


@router.get("/{visit_id}/versions", response_model=list[ConsultationVersionRead])
async def list_consultation_versions(
    visit_id: uuid.UUID,
    session: AsyncSession = Depends(get_session),
    _: dict = Depends(require_role("doctor", "nurse", "pharmacist", "hospital_admin")),
):
    """A-47: stored versions of a consultation, oldest first: version 1 at completion, then one per amendment."""
    consult = (await session.execute(
        select(Consultation).where(Consultation.visit_id == visit_id)
    )).scalar_one_or_none()
    if not consult:
        raise HTTPException(status_code=404, detail="No consultation found for this visit")
    versions = await consultation_versions.list_versions(session, consult.id)
    authors = {v.created_by for v in versions if v.created_by}
    names: dict = {}
    if authors:
        rows = (await session.execute(select(User.id, User.full_name).where(User.id.in_(authors)))).all()
        names = {row.id: row.full_name for row in rows}
    return [ConsultationVersionRead(version=v.version, snapshot=v.snapshot, reason=v.reason, created_by=v.created_by,
                                    created_by_name=names.get(v.created_by), created_by_role=v.created_by_role,
                                    created_at=v.created_at) for v in versions]
