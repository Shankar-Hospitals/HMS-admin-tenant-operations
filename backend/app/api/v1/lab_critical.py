"""Critical lab results: limits, settings and alerts (HMS-R017)."""
import uuid
from typing import List

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.dependencies import get_facility_id
from app.core.dependencies import require_feature, require_role
from app.db.engine import get_session
from app.models.tenant.lab_test_master import LabTestMaster
from app.schemas.lab import LabVerificationSettings
from app.schemas.lab_critical import (
    CriticalAcknowledge, CriticalAlertRead, CriticalAlertSettings, CriticalAlertSummary, CriticalInform, CriticalLimits,
)
from app.services import hospital_settings, lab_critical, lab_samples
from app.services.audit_service import record_audit
from app.websocket.manager import ws_manager

router = APIRouter(dependencies=[Depends(require_feature("lab"))])


async def _announce(current_user: dict) -> None:
    await ws_manager.broadcast(current_user.get("tenant_schema", "public"), "lab:update", {"event": "lab_critical_alert"})


@router.get("/critical-alerts", response_model=List[CriticalAlertRead])
async def list_critical_alerts(
    session: AsyncSession = Depends(get_session),
    current_user: dict = Depends(require_role("doctor", "lab_technician", "hospital_admin")),
    facility_id: uuid.UUID = Depends(get_facility_id),
):
    """Alerts no doctor has acknowledged: a doctor's own and escalated ones of the department; for a hospital admin the
    escalated ones; for the lab all of them."""
    return await lab_critical.open_alerts(session, current_user, facility_id)


@router.post("/critical-alerts/{alert_id}/acknowledge", response_model=CriticalAlertSummary)
async def acknowledge_critical_alert(
    alert_id: uuid.UUID,
    payload: CriticalAcknowledge,
    session: AsyncSession = Depends(get_session),
    current_user: dict = Depends(require_role("doctor", "hospital_admin")),
    facility_id: uuid.UUID = Depends(get_facility_id),
):
    alert = await lab_critical.acknowledge(session, alert_id, note=payload.note, current_user=current_user,
                                           facility_id=facility_id)
    await session.commit()
    await _announce(current_user)
    return alert


@router.post("/critical-alerts/{alert_id}/inform", response_model=CriticalAlertSummary)
async def record_critical_alert_informed(
    alert_id: uuid.UUID,
    payload: CriticalInform,
    session: AsyncSession = Depends(get_session),
    current_user: dict = Depends(require_role("lab_technician", "hospital_admin")),
    facility_id: uuid.UUID = Depends(get_facility_id),
):
    """Record who the lab told by phone, and when."""
    alert = await lab_critical.record_informed(session, alert_id, name=payload.name, current_user=current_user,
                                               facility_id=facility_id)
    await session.commit()
    await _announce(current_user)
    return alert


@router.get("/critical-settings", response_model=CriticalAlertSettings)
async def get_critical_settings(
    session: AsyncSession = Depends(get_session),
    _: dict = Depends(require_role("lab_technician", "hospital_admin")),
):
    return await lab_critical.get_settings(session)


@router.put("/critical-settings", response_model=CriticalAlertSettings)
async def put_critical_settings(
    payload: CriticalAlertSettings,
    session: AsyncSession = Depends(get_session),
    current_user: dict = Depends(require_role("hospital_admin")),
):
    old, new = await lab_critical.get_settings(session), payload.model_dump()
    await hospital_settings.set_setting(session, lab_critical.SETTINGS_KEY, new, updated_by=uuid.UUID(current_user["sub"]))
    record_audit(session, current_user=current_user, action="UPDATE", resource_type="hospital_setting",
                 resource_id=lab_critical.SETTINGS_KEY, old_value=old, new_value=new)
    await session.commit()
    return new


@router.get("/verification-settings", response_model=LabVerificationSettings)
async def get_verification_settings(
    session: AsyncSession = Depends(get_session),
    _: dict = Depends(require_role("lab_technician", "hospital_admin")),
):
    """Whether a second person must verify lab results (HMS-R018)."""
    return await lab_samples.get_settings(session)


@router.put("/verification-settings", response_model=LabVerificationSettings)
async def put_verification_settings(
    payload: LabVerificationSettings,
    session: AsyncSession = Depends(get_session),
    current_user: dict = Depends(require_role("hospital_admin")),
):
    old, new = await lab_samples.get_settings(session), payload.model_dump()
    await hospital_settings.set_setting(session, lab_samples.SETTINGS_KEY, new, updated_by=uuid.UUID(current_user["sub"]))
    record_audit(session, current_user=current_user, action="UPDATE", resource_type="hospital_setting",
                 resource_id=lab_samples.SETTINGS_KEY, old_value=old, new_value=new)
    await session.commit()
    return new


@router.put("/tests/{test_id}/critical-limits", response_model=CriticalLimits)
async def put_critical_limits(
    test_id: uuid.UUID,
    payload: CriticalLimits,
    session: AsyncSession = Depends(get_session),
    current_user: dict = Depends(require_role("hospital_admin")),
):
    """Replace a test's critical limits; an empty list removes them. Results already verified do not change."""
    test = await session.get(LabTestMaster, test_id, with_for_update=True)
    if test is None:
        raise HTTPException(status_code=404, detail="Lab test not found")
    old, test.critical_limits = test.critical_limits, [limit.model_dump() for limit in payload.limits] or None
    record_audit(session, current_user=current_user, action="UPDATE", resource_type="lab_critical_limits",
                 resource_id=test.id, old_value={"code": test.code, "limits": old},
                 new_value={"code": test.code, "limits": test.critical_limits})
    await session.commit()
    return payload
