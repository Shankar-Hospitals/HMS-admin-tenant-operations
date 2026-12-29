"""A-16: cashier shifts and the day-end cash report (``/api/v1/cash-shifts``)."""
import uuid
from datetime import date, datetime, timezone
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import roles as user_roles
from app.core.dependencies import require_role
from app.db.engine import get_session, tenant_schema_var
from app.models.tenant.cashier_shift import CashierShift
from app.schemas.cash_shift import CashierShiftRead, DayEndReport, ShiftClose, ShiftOpen, ShiftReopen
from app.services import cash_shifts
from app.services.audit_service import record_audit
from app.services.doctor_availability_service import tenant_timezone

router = APIRouter()

# Everyone who takes money at a counter: billing desk, nurse desk ("admit"), pharmacy cash.
CASHIER_ROLES = ("receptionist", "billing_officer", "nurse", "pharmacist", "hospital_admin")
REPORT_ROLES = ("billing_officer", "hospital_admin")  # no operations_manager: it sees no billing


def _err(exc: cash_shifts.ShiftError) -> HTTPException:
    return HTTPException(status_code=exc.status_code, detail=str(exc))


async def _read(session: AsyncSession, shift: CashierShift) -> dict:
    collected = await cash_shifts.system_totals(session, shift.id)
    refunded = await cash_shifts.refund_totals(session, shift.id)
    return {**CashierShiftRead.model_validate(shift).model_dump(
                exclude={"collections", "collected_total", "refunds", "refunded_total"}),
            "collections": cash_shifts.money_map(collected),
            "collected_total": sum(collected.values(), cash_shifts.ZERO),
            "refunds": cash_shifts.money_map(refunded),
            "refunded_total": sum(refunded.values(), cash_shifts.ZERO)}


@router.post("/open", response_model=CashierShiftRead, status_code=status.HTTP_201_CREATED)
async def open_shift(payload: ShiftOpen, session: AsyncSession = Depends(get_session),
                     current_user: dict = Depends(require_role(*CASHIER_ROLES))):
    try:
        shift = await cash_shifts.open_shift(session, current_user, payload.opening_float)
    except cash_shifts.ShiftError as exc:
        raise _err(exc) from exc
    record_audit(session, current_user=current_user, action="OPEN", resource_type="cashier_shift", resource_id=shift.id,
                 new_value={"opening_float": str(shift.opening_float), "facility_id": str(shift.facility_id)})
    await session.commit()
    return await _read(session, shift)


@router.get("/current", response_model=Optional[CashierShiftRead])
async def my_current_shift(session: AsyncSession = Depends(get_session),
                           current_user: dict = Depends(require_role(*CASHIER_ROLES))):
    shift = await cash_shifts.current_shift(session, uuid.UUID(str(current_user["sub"])))
    return await _read(session, shift) if shift else None


@router.get("", response_model=List[CashierShiftRead])
async def list_shifts(day: Optional[date] = None, facility_id: Optional[uuid.UUID] = None,
                      status_filter: Optional[str] = None,
                      session: AsyncSession = Depends(get_session),
                      current_user: dict = Depends(require_role(*CASHIER_ROLES))):
    """Shifts opened on ``day`` (tenant timezone, default today). Cashiers see their own; report roles see all."""
    if day is None:
        _, tz = await tenant_timezone(session, tenant_schema_var.get())
        day = datetime.now(timezone.utc).astimezone(tz).date()
    start, end = await cash_shifts._day_bounds(session, day)
    stmt = select(CashierShift).where(CashierShift.opened_at >= start, CashierShift.opened_at < end)
    if not user_roles.acts_as(current_user, *REPORT_ROLES):
        stmt = stmt.where(CashierShift.user_id == uuid.UUID(str(current_user["sub"])))
    if facility_id:
        stmt = stmt.where(CashierShift.facility_id == facility_id)
    if status_filter:
        stmt = stmt.where(CashierShift.status == status_filter.upper())
    return [await _read(session, s) for s in (await session.execute(stmt.order_by(CashierShift.opened_at))).scalars()]


@router.post("/{shift_id}/close", response_model=CashierShiftRead)
async def close_shift(shift_id: uuid.UUID, payload: ShiftClose, session: AsyncSession = Depends(get_session),
                      current_user: dict = Depends(require_role(*CASHIER_ROLES))):
    try:
        shift = await cash_shifts.close_shift(session, shift_id, current_user, counted=payload.counted,
                                              remarks=payload.remarks)
    except cash_shifts.ShiftError as exc:
        raise _err(exc) from exc
    record_audit(session, current_user=current_user, action="CLOSE", resource_type="cashier_shift", resource_id=shift.id,
                 new_value={"counted": shift.counted, "system_totals": shift.system_totals, "variance": shift.variance,
                            "total_variance": str(shift.total_variance)}, reason=shift.remarks)
    await session.commit()
    return await _read(session, shift)


@router.post("/{shift_id}/reopen", response_model=CashierShiftRead)
async def reopen_shift(shift_id: uuid.UUID, payload: ShiftReopen, session: AsyncSession = Depends(get_session),
                       current_user: dict = Depends(require_role("hospital_admin"))):
    try:
        shift = await cash_shifts.reopen_shift(session, shift_id, current_user, payload.reason)
    except cash_shifts.ShiftError as exc:
        raise _err(exc) from exc
    record_audit(session, current_user=current_user, action="REOPEN", resource_type="cashier_shift",
                 resource_id=shift.id, new_value={"status": "OPEN"}, reason=payload.reason)
    await session.commit()
    return await _read(session, shift)


@router.get("/reports/day-end", response_model=DayEndReport)
async def day_end(day: Optional[date] = None, facility_id: Optional[uuid.UUID] = None,
                  session: AsyncSession = Depends(get_session),
                  current_user: dict = Depends(require_role(*REPORT_ROLES))):
    """Day-end cash report for a facility (default: the caller's facility) and day (default: today)."""
    if day is None:
        _, tz = await tenant_timezone(session, tenant_schema_var.get())
        day = datetime.now(timezone.utc).astimezone(tz).date()
    facility_id = facility_id or cash_shifts._facility(current_user)
    return await cash_shifts.day_end_report(session, facility_id, day)
