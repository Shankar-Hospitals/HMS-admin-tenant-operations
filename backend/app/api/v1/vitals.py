"""
Vitals API — nurse records patient vitals for a visit.
"""
import logging
import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.dependencies import require_role, require_feature
from app.core.roles import user_holds_sql
from app.db.engine import get_session
from app.models.public.user import User
from app.models.tenant.patient import Patient
from app.models.tenant.visit import Visit, VisitStatus
from app.models.tenant.vitals import Vitals
from app.schemas.vitals import (VitalFlagRanges, VitalLevels, VitalRules, VitalsCreate, VitalsRead, VitalsSkip, VitalsSkipAllowed,
                                VitalsSkipRule)
from app.services import hospital_settings, vital_flags, vital_requirements, vitals_skip
from app.services.outbox import EventType, emit_event
from app.services.audit_service import get_audit_request_context, record_audit
from app.services.visit_workflow import VisitTransitionSource, VisitWorkflowService
from app.websocket.manager import ws_manager

logger = logging.getLogger(__name__)


def _request_id() -> str | None:
    return get_audit_request_context()[0]

router = APIRouter(dependencies=[Depends(require_feature("vitals"))])

# Fields copied verbatim from the payload onto the Vitals row (excludes
# visit_id/status/bmi/audit & timestamp columns, which are set separately).
_VITALS_FIELDS = (
    "temperature", "pulse", "respiratory_rate", "bp_systolic", "bp_diastolic",
    "spo2", "pain_score", "height", "weight", "blood_glucose", "chief_complaint",
    "allergies", "known_no_allergies", "general_condition", "level_of_consciousness",
    "nurse_notes",
)


@router.get("/flag-ranges", response_model=VitalFlagRanges)
async def get_flag_ranges(session: AsyncSession = Depends(get_session),
                          _: dict = Depends(require_role("nurse", "doctor", "hospital_admin"))):
    """A-49: the hospital's abnormal-vitals ranges (defaults with its overrides applied)."""
    return {"ranges": await vital_flags.get_ranges(session)}


@router.put("/flag-ranges", response_model=VitalFlagRanges)
async def set_flag_ranges(payload: VitalFlagRanges, session: AsyncSession = Depends(get_session),
                          current_user: dict = Depends(require_role("hospital_admin"))):
    """A-49: replace the hospital's overrides; a vital left out goes back to the default, null turns a bound off."""
    try:
        overrides = vital_flags.validate_overrides(
            {field: bounds.model_dump(exclude_unset=True) for field, bounds in payload.ranges.items()})
    except vital_flags.RangeError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    old = await hospital_settings.get_setting(session, vital_flags.SETTING_KEY)
    await hospital_settings.set_setting(session, vital_flags.SETTING_KEY, overrides,
                                        updated_by=uuid.UUID(current_user["sub"]))
    record_audit(session, current_user=current_user, action="UPDATE", resource_type="vital_flag_ranges",
                 resource_id=vital_flags.SETTING_KEY, old_value=old, new_value=overrides)
    await session.commit()
    return {"ranges": vital_flags.merge(overrides)}


@router.get("/requirements", response_model=VitalRules)
async def get_requirements(session: AsyncSession = Depends(get_session),
                           _: dict = Depends(require_role("hospital_admin"))):
    """HMS-R037: the hospital's rules; none means that every vital is required."""
    return {"rules": await vital_requirements.get_rules(session)}


@router.put("/requirements", response_model=VitalRules)
async def set_requirements(payload: VitalRules, session: AsyncSession = Depends(get_session),
                           current_user: dict = Depends(require_role("hospital_admin"))):
    """HMS-R037: replace the hospital's rules."""
    rules = payload.model_dump(mode="json")["rules"]
    try:
        await vital_requirements.validate(session, rules)
    except vital_requirements.RuleError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    old = await vital_requirements.get_rules(session)
    await hospital_settings.set_setting(session, vital_requirements.SETTING_KEY, rules,
                                        updated_by=uuid.UUID(current_user["sub"]))
    record_audit(session, current_user=current_user, action="UPDATE", resource_type="vital_requirements",
                 resource_id=vital_requirements.SETTING_KEY, old_value={"rules": old}, new_value={"rules": rules})
    await session.commit()
    return {"rules": rules}


@router.get("/requirements/{visit_id}", response_model=VitalLevels)
async def get_visit_requirements(visit_id: uuid.UUID, session: AsyncSession = Depends(get_session),
                                 _: dict = Depends(require_role("nurse", "doctor", "hospital_admin"))):
    """HMS-R037: what the form of this visit asks for, by its department and the patient's age."""
    visit = await session.get(Visit, visit_id)
    if not visit:
        raise HTTPException(status_code=404, detail="Visit not found")
    return {"levels": await vital_requirements.levels_for_visit(session, visit, await session.get(Patient, visit.patient_id))}


@router.get("/skip-rule", response_model=VitalsSkipRule)
async def get_skip_rule(session: AsyncSession = Depends(get_session), _: dict = Depends(require_role("hospital_admin"))):
    """HMS-R045: is skipping pre-vitals on, and which nurses are senior."""
    return await vitals_skip.get_rule(session)


@router.put("/skip-rule", response_model=VitalsSkipRule)
async def set_skip_rule(payload: VitalsSkipRule, session: AsyncSession = Depends(get_session),
                        current_user: dict = Depends(require_role("hospital_admin"))):
    rule = payload.model_dump(mode="json")
    rule["nurse_ids"] = list(dict.fromkeys(rule["nurse_ids"]))
    nurses = set(await session.scalars(select(User.id).where(
        User.id.in_(payload.nurse_ids), User.tenant_name == current_user.get("tenant_schema"), user_holds_sql(User, "nurse")))) if rule["nurse_ids"] else set()
    if len(nurses) != len(rule["nurse_ids"]):
        raise HTTPException(status_code=422, detail="Choose nurses of this hospital.")
    old = await vitals_skip.get_rule(session)
    await hospital_settings.set_setting(session, vitals_skip.SETTING_KEY, rule, updated_by=uuid.UUID(current_user["sub"]))
    record_audit(session, current_user=current_user, action="UPDATE", resource_type="vitals_skip_rule",
                 resource_id=vitals_skip.SETTING_KEY, old_value=old, new_value=rule)
    await session.commit()
    return rule


@router.get("/skip-allowed", response_model=VitalsSkipAllowed)
async def get_skip_allowed(session: AsyncSession = Depends(get_session),
                           current_user: dict = Depends(require_role("nurse", "doctor", "hospital_admin"))):
    """HMS-R045: whether this user's screen offers to send a patient on without pre-vitals."""
    return {"allowed": await vitals_skip.why_not(session, current_user) is None}


@router.post("/{visit_id}/skip", status_code=status.HTTP_204_NO_CONTENT)
async def skip_vitals(visit_id: uuid.UUID, payload: VitalsSkip, session: AsyncSession = Depends(get_session),
                      current_user: dict = Depends(require_role("nurse", "doctor"))):
    """HMS-R045: the patient's doctor, or a senior nurse, sends the patient to the doctor without pre-vitals."""
    visit = await vitals_skip.skip(session, visit_id=visit_id, reason=payload.reason, note=payload.note, current_user=current_user)
    await session.commit()
    await ws_manager.broadcast(current_user.get("tenant_schema", "public"), "visit:update", {
        "event": "vitals_skipped", "visit_id": str(visit.id), "status": visit.status})


@router.post("", response_model=VitalsRead, status_code=status.HTTP_201_CREATED)
async def record_vitals(
    payload: VitalsCreate,
    session: AsyncSession = Depends(get_session),
    current_user: dict = Depends(require_role("nurse", "doctor", "hospital_admin")),
):
    visit = (await session.execute(
        select(Visit).where(Visit.id == payload.visit_id).with_for_update()
    )).scalar_one_or_none()
    if not visit:
        raise HTTPException(status_code=404, detail="Visit not found")

    late = vitals_skip.may_follow(visit)   # HMS-R045: the patient is already in the doctor's queue or with the doctor
    if visit.status not in vitals_skip.WITH_NURSE and not late:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Pre-vitals can only be recorded while the patient is waiting for nurse assessment or already in pre-vitals.",
        )

    # A single Vitals row per visit — reload the existing draft (if any) instead
    # of inserting a new row every time the nurse saves.
    existing = (
        await session.execute(
            select(Vitals).where(Vitals.visit_id == payload.visit_id).with_for_update().limit(1)
        )
    ).scalar_one_or_none()

    if existing and existing.status == "completed":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Pre-vitals have already been completed for this visit and cannot be re-submitted.",
        )

    patient = await session.get(Patient, visit.patient_id)
    if payload.status == "completed":
        still = vital_requirements.missing(payload, await vital_requirements.levels_for_visit(session, visit, patient))
        if still:
            raise HTTPException(status_code=422, detail=f"Still needed{'' if late else ' before the patient goes to the doctor'}: "
                                f"{', '.join(still)}. Enter each one, or say why a measurement was not taken.")
    not_taken = vital_requirements.reasons_to_keep(payload)

    if visit.status == VisitStatus.WAITING_FOR_NURSE.value:
        try:
            await VisitWorkflowService.transition(
                session,
                visit,
                VisitStatus.IN_PRE_VITAL,
                current_user.get("sub"),
                VisitTransitionSource.NURSE,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    bmi_value: float | None = None
    if payload.weight and payload.height and payload.height > 0:
        height_m = payload.height / 100
        bmi_value = round(payload.weight / (height_m ** 2), 1)

    now = datetime.now(timezone.utc)
    was_draft_before = existing is not None
    old_snapshot = (
        {f: getattr(existing, f) for f in _VITALS_FIELDS} | {"status": existing.status, "not_taken": existing.not_taken}
        if existing else None
    )

    if existing is not None:
        vitals = existing
        for field in _VITALS_FIELDS:
            setattr(vitals, field, getattr(payload, field))
        vitals.bmi = bmi_value
        vitals.not_taken = not_taken
        vitals.status = payload.status
        vitals.recorded_by_user_id = uuid.UUID(current_user["sub"])
        if vitals.started_at is None:
            vitals.started_at = now
        if payload.status == "completed":
            vitals.completed_at = now
    else:
        vitals = Vitals(
            visit_id=payload.visit_id,
            uhid=patient.uhid if patient else None,
            **{f: getattr(payload, f) for f in _VITALS_FIELDS},
            bmi=bmi_value,
            not_taken=not_taken,
            status=payload.status,
            recorded_by_user_id=uuid.UUID(current_user["sub"]),
            started_at=now,
            completed_at=now if payload.status == "completed" else None,
        )
        session.add(vitals)

    if payload.status == "completed" and not late:
        try:
            await VisitWorkflowService.transition(
                session,
                visit,
                VisitStatus.WAITING_FOR_DOCTOR,
                current_user.get("sub"),
                VisitTransitionSource.NURSE,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    # A-49: advisory flags; completing vitals with any flag tells the doctor's side (outbox + real-time below).
    flags = vital_flags.compute_flags(payload, await vital_flags.get_ranges(session))
    if payload.status == "completed" and flags:
        emit_event(session, EventType.VITALS_CRITICAL, ("visit", visit.id), {
            "visit_id": str(visit.id), "doctor_id": str(visit.doctor_id) if visit.doctor_id else None,
            "department_id": str(visit.department_id) if visit.department_id else None,
            "flags": [{k: f[k] for k in ("field", "value", "direction", "limit")} for f in flags],
        })

    try:
        await session.flush()  # populate vitals.id for new rows before audit/commit
        record_audit(
            session,
            current_user=current_user,
            action="vitals.completed" if payload.status == "completed" else "vitals.draft_saved",
            resource_type="vitals",
            resource_id=vitals.id,
            patient_id=visit.patient_id,
            visit_id=visit.id,
            old_value=old_snapshot,
            new_value={f: getattr(vitals, f) for f in _VITALS_FIELDS} | {
                "status": vitals.status, "bmi": vitals.bmi, "not_taken": vitals.not_taken},
            reason="draft updated" if was_draft_before else "vitals created",
        )
        await session.commit()
    except IntegrityError as exc:
        await session.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Vitals could not be saved because the record changed concurrently. Please reload and try again.",
        ) from exc
    except Exception:
        await session.rollback()
        logger.exception("Unexpected vitals save failure request_id=%s", _request_id())
        request_id = _request_id() or "unavailable"
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Server error while saving vitals. Reference: {request_id}",
        ) from None
    await session.refresh(vitals)

    tenant = current_user.get("tenant_schema", "public")
    await ws_manager.broadcast(tenant, "visit:update", {
        "event": "vitals_recorded",
        "visit_id": str(visit.id),
        "patient_id": str(visit.patient_id),
        "status": visit.status,
        "vitals_status": vitals.status,
        "vital_flags": flags,
    })
    if payload.status == "completed" and flags:
        await ws_manager.broadcast(tenant, "visit:update", {
            "event": "critical_vitals",
            "visit_id": str(visit.id),
            "doctor_id": str(visit.doctor_id) if visit.doctor_id else None,
            "department_id": str(visit.department_id) if visit.department_id else None,
            "vital_flags": flags,
        })

    return VitalsRead.model_validate(vitals).model_copy(update={"flags": flags})


@router.get("/{visit_id}", response_model=VitalsRead)
async def get_vitals(
    visit_id: uuid.UUID,
    session: AsyncSession = Depends(get_session),
    _: dict = Depends(require_role("nurse", "doctor", "hospital_admin", "super_admin")),
):
    result = await session.execute(
        select(Vitals).where(Vitals.visit_id == visit_id).order_by(Vitals.recorded_at.desc()).limit(1)
    )
    vitals = result.scalar_one_or_none()
    if not vitals:
        raise HTTPException(status_code=404, detail="Vitals not found for this visit")
    flags = vital_flags.compute_flags(vitals, await vital_flags.get_ranges(session))
    return VitalsRead.model_validate(vitals).model_copy(update={"flags": flags})
