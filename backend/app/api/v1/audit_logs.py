"""HMS-R046 (BD-18): the hospital admin and an auditor search who changed what. Read only, and each look is recorded too.

An auditor checks money, stock, settings and staff, and is no clinician. For everything else, clinical records above all,
an auditor sees who, when and which fields, but not the contents; so a new kind of record is closed to them until it is
added to ``OPEN_TO_AUDITOR``.
"""
from __future__ import annotations

import uuid
from datetime import date, datetime, timedelta
from typing import Any, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.dependencies import require_role
from app.core.roles import confined_to
from app.db.engine import get_session
from app.models.public.user import User
from app.models.tenant.audit_log import AuditLog
from app.models.tenant.patient import Patient
from app.models.tenant.visit import Visit
from app.services import mis_reports, tariff, worklist
from app.services.audit_service import record_audit, sanitize_audit_value
from app.services.doctor_availability_service import tenant_timezone

router = APIRouter()
READERS = ("hospital_admin", "auditor")
DEFAULT_DAYS = 7
PLATFORM = "Platform support"

OPEN_TO_AUDITOR = frozenset({
    # money
    "invoice", "refund", "payment", "cashier_shift", "service", "service_price", "rate_plan", "rate_plan_assignment",
    "discount_limit", "billing_rules",
    # staff and settings
    "user", "doctor", "department", "facility", "doctor_schedule", "doctor_schedule_exception", "schedule_disruption",
    "nurse_roster", "hospital_setting", "tenant_branding", "notification_template", "display_translation", "kiosk_device",
    "certificate_template", "privacy_notice", "icd10_codes", "lab_test_master", "lab_critical_limits", "vital_requirements",
    "vital_flag_ranges", "vitals_skip_rule", "online_booking", "audit_log",
    # stock and purchasing
    "supplier", "manufacturer", "route", "dosage_form", "generic_medicine", "medicine_product", "hospital_formulary",
    "purchase_order", "goods_receipt", "goods_receipt_item", "stock_count", "count_detail", "count_recount_detail",
    "stock_quarantine", "SupplierReturn", "pharmacy_report", "pharmacy_alert", "pharmacy_alert_configuration",
    "pharmacy_retail_configuration", "pharmacist_location_authorization",
    # where a patient stood in the queue, nothing about their health
    "visit_state", "queue_priority",
})


class AuditChange(BaseModel):
    field: str
    before: Any = None
    after: Any = None


class AuditEntry(BaseModel):
    id: uuid.UUID
    at: datetime
    user_id: Optional[uuid.UUID] = None
    user_name: Optional[str] = None      # None: done by HMS itself
    role: Optional[str] = None
    action: str
    resource_type: str
    resource_id: Optional[str] = None
    patient_uhid: Optional[str] = None
    visit_id: Optional[uuid.UUID] = None
    reason: Optional[str] = None
    changes: List[AuditChange] = []
    contents_hidden: bool = False        # the reader may know that it happened, not what was written
    source_ip: Optional[str] = None
    request_id: Optional[str] = None


class AuditPerson(BaseModel):
    id: uuid.UUID
    name: str
    role: str


class AuditOptions(BaseModel):
    people: List[AuditPerson]
    actions: List[str]
    resource_types: List[str]


def changes(old: Any, new: Any) -> list[dict[str, Any]]:
    """The fields that differ. A record without the earlier values (a new one) shows what was written."""
    old = old if isinstance(old, dict) else {} if old is None else {"value": old}
    new = new if isinstance(new, dict) else {} if new is None else {"value": new}
    return [{"field": f, "before": old.get(f), "after": new.get(f)} for f in dict.fromkeys((*old, *new)) if old.get(f) != new.get(f)]


async def _patients(session: AsyncSession, uhid: str) -> list[uuid.UUID]:
    """The patient and any duplicates merged into them: the log keeps the patient that each action was taken on."""
    patient = await session.scalar(select(Patient).where(Patient.uhid == uhid))
    if patient is None:
        raise HTTPException(status_code=404, detail="No patient has this UHID.")
    while patient.merged_into_id:      # the UHID of a duplicate finds the patient who was kept
        patient = await session.get(Patient, patient.merged_into_id)
    ids, found = [patient.id], [patient.id]
    while found:
        found = [i for i in await session.scalars(select(Patient.id).where(Patient.merged_into_id.in_(found))) if i not in ids]
        ids += found
    return ids


@router.get("/options", response_model=AuditOptions)
async def audit_options(session: AsyncSession = Depends(get_session), current_user: dict = Depends(require_role(*READERS))):
    """What the search can be narrowed to. People who have left are included."""
    people = (await session.execute(select(User.id, User.full_name, User.role).where(
        User.tenant_name == current_user["tenant_schema"]).order_by(User.full_name))).all()
    return {"people": [{"id": i, "name": n, "role": r} for i, n, r in people],
            "actions": sorted(await session.scalars(select(AuditLog.action).distinct())),
            "resource_types": sorted(await session.scalars(select(AuditLog.resource_type).distinct()))}


@router.get("", response_model=List[AuditEntry])
async def search_audit_log(
    response: Response,
    date_from: Optional[date] = Query(None, description="First day, in the hospital's time zone; a week before date_to"),
    date_to: Optional[date] = Query(None, description="Last day; today"),
    user_id: Optional[uuid.UUID] = None,
    uhid: Optional[str] = Query(None, max_length=20),
    action: Optional[str] = Query(None, max_length=64),
    resource_type: Optional[str] = Query(None, max_length=100),
    page: worklist.Page = 1,
    page_size: worklist.PageSize = worklist.DEFAULT_PAGE_SIZE,
    session: AsyncSession = Depends(get_session),
    current_user: dict = Depends(require_role(*READERS)),
):
    """Newest first. The number of matching entries is in ``X-Total-Count``."""
    schema = current_user["tenant_schema"]
    date_to = date_to or await tariff.tenant_today(session)
    date_from = date_from or date_to - timedelta(days=DEFAULT_DAYS - 1)
    if date_to < date_from or (date_to - date_from).days >= mis_reports.MAX_RANGE_DAYS:
        raise HTTPException(status_code=422, detail="Choose 1 to 366 days, with the first day on or before the last")
    start, end = mis_reports.day_window((await tenant_timezone(session, schema))[1], date_from, date_to)

    stmt = select(AuditLog).where(AuditLog.timestamp >= start, AuditLog.timestamp < end)
    uhid, patient_ids = (uhid or "").strip() or None, []
    if uhid:
        patient_ids = await _patients(session, uhid)
        stmt = stmt.where(or_(AuditLog.patient_id.in_(patient_ids),
                              AuditLog.visit_id.in_(select(Visit.id).where(Visit.patient_id.in_(patient_ids)))))
    for column, value in ((AuditLog.user_id, user_id), (AuditLog.action, action or None), (AuditLog.resource_type, resource_type or None)):
        if value is not None:
            stmt = stmt.where(column == value)
    rows = await worklist.fetch(session, stmt, order_by=(AuditLog.timestamp.desc(),), key=AuditLog.id,
                                page=page, page_size=page_size, response=response)

    people = await worklist.load(session, User, (r.user_id for r in rows))
    visits = await worklist.load(session, Visit, (r.visit_id for r in rows if r.patient_id is None))
    patient_of = {r.id: r.patient_id or (visits[r.visit_id].patient_id if r.visit_id in visits else None) for r in rows}
    patients = await worklist.load(session, Patient, patient_of.values())
    limited = confined_to(current_user, "auditor")

    entries = []
    for row in rows:
        person, patient = people.get(row.user_id), patients.get(patient_of[row.id])
        hidden = limited and row.resource_type not in OPEN_TO_AUDITOR
        # Cleaned again: entries from before the cleaning at writing are still there.
        changed = changes(sanitize_audit_value(row.old_value), sanitize_audit_value(row.new_value))
        entries.append(AuditEntry(
            id=row.id, at=row.timestamp, user_id=row.user_id, role=row.role, action=row.action, resource_type=row.resource_type,
            user_name=None if row.user_id is None else "Unknown user" if person is None
            else person.full_name if person.tenant_name == schema else PLATFORM,
            resource_id=row.resource_id, patient_uhid=patient.uhid if patient else None, visit_id=row.visit_id,
            reason=None if hidden else row.reason, contents_hidden=hidden,
            changes=[{"field": c["field"]} for c in changed] if hidden else changed,
            source_ip=row.source_ip or row.ip_address, request_id=row.request_id))

    record_audit(session, current_user=current_user, action="READ", resource_type="audit_log",
                 patient_id=patient_ids[0] if patient_ids else None,
                 new_value={k: v for k, v in {"from": date_from, "to": date_to, "user_id": user_id, "uhid": uhid, "action": action,
                                              "resource_type": resource_type, "page": page}.items() if v})
    await session.commit()
    return entries
