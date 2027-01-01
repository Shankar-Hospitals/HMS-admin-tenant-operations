"""A-16: cashier shifts, shift closing and the day-end report.

* Money taken at a counter (billing counter, nurse desk, pharmacy cash) needs the collector's OPEN shift; the
  payment is stamped with ``shift_id`` and ``collected_by``. Without an open shift the payment is refused (409).
  Gateway payments (Razorpay webhook, sync, verify) are not counter collections and carry no shift.
* Concurrency: a payment takes a shared lock on the shift row and closing takes an exclusive one, so every payment
  is either in the shift's totals or refused because the shift is closed.
* Refunds (A-50): money handed back at a counter is a refund stamped with the refunder's open shift (shared lock,
  like a payment). Gateway refunds carry no shift.
* Closing: the cashier counts per payment mode; the system total per mode is the shift's payments minus the
  shift's refunds, plus the opening float for cash. Variance = counted − system. A remark is required when any variance is not zero.
* Reopening a closed shift needs a hospital admin and a reason; the earlier close is kept in ``close_history``.
* Day-end report per facility and day (tenant timezone): every shift opened that day with its totals, totals by
  user and by mode, and payments that day at the facility that were not in a shift (online / older payments).
"""
from __future__ import annotations

import uuid
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import roles as user_roles
from app.db.engine import tenant_schema_var
from app.models.tenant.cashier_shift import CashierShift
from app.models.tenant.invoice import Invoice, Payment, Refund
from app.models.tenant.visit import Visit
from app.services import billing_worklist, prepayments
from app.services.doctor_availability_service import tenant_timezone
from app.services.invoice_lines import ZERO, d, q

REOPEN_ROLES = ("hospital_admin",)


class ShiftError(ValueError):
    status_code = 409


class ShiftForbidden(ShiftError):
    status_code = 403


def _uid(current_user: dict) -> uuid.UUID:
    return uuid.UUID(str(current_user["sub"]))


def _facility(current_user: dict) -> uuid.UUID | None:
    try:
        return uuid.UUID(str(current_user["facility_id"])) if current_user.get("facility_id") else None
    except ValueError:
        return None


def money_map(values: dict[str, Decimal]) -> dict[str, str]:
    return {k: str(q(v)) for k, v in sorted(values.items())}


async def open_shift(session: AsyncSession, current_user: dict, opening_float=0) -> CashierShift:
    user_id = _uid(current_user)
    existing = await session.scalar(select(CashierShift).where(CashierShift.user_id == user_id,
                                                               CashierShift.status == "OPEN"))
    if existing is not None:
        raise ShiftError("You already have an open shift")
    opening_float = q(d(opening_float))
    if opening_float < 0:
        raise ShiftError("Opening float cannot be negative")
    shift = CashierShift(id=uuid.uuid4(), user_id=user_id, user_role=str(current_user.get("role")),
                         facility_id=_facility(current_user), status="OPEN", opened_at=datetime.now(timezone.utc),
                         opening_float=opening_float)
    session.add(shift)
    await session.flush()
    return shift


async def current_shift(session: AsyncSession, user_id: uuid.UUID) -> CashierShift | None:
    return await session.scalar(select(CashierShift).where(CashierShift.user_id == user_id,
                                                           CashierShift.status == "OPEN"))


async def require_open_shift(session: AsyncSession, current_user: dict | None) -> CashierShift:
    """The collector's open shift, share-locked so it cannot close while the payment is recorded."""
    if not current_user or not current_user.get("sub"):
        raise ShiftError("Open a cash shift before collecting payments")
    shift = await session.scalar(select(CashierShift).where(
        CashierShift.user_id == _uid(current_user), CashierShift.status == "OPEN",
    ).with_for_update(read=True))
    if shift is None:
        raise ShiftError("Open a cash shift before collecting payments")
    return shift


async def system_totals(session: AsyncSession, shift_id: uuid.UUID) -> dict[str, Decimal]:
    rows = (await session.execute(select(Payment.payment_method, func.sum(Payment.amount)).where(
        Payment.shift_id == shift_id).group_by(Payment.payment_method))).all()
    return {method: d(total) for method, total in rows}


async def refund_totals(session: AsyncSession, shift_id: uuid.UUID) -> dict[str, Decimal]:
    """A-50: money handed back during the shift, per mode."""
    rows = (await session.execute(select(Refund.payment_method, func.sum(Refund.amount)).where(
        Refund.shift_id == shift_id).group_by(Refund.payment_method))).all()
    return {method or "cash": d(total) for method, total in rows}


def expected_totals(collected: dict[str, Decimal], refunded: dict[str, Decimal],
                    opening_float: Decimal) -> dict[str, Decimal]:
    """Expected in the drawer per mode: collections − refunds, plus the opening float for cash."""
    expected = dict(collected)
    for mode, amount in refunded.items():
        expected[mode] = expected.get(mode, ZERO) - amount
    expected["cash"] = expected.get("cash", ZERO) + d(opening_float)
    return expected


async def close_shift(session: AsyncSession, shift_id: uuid.UUID, current_user: dict, *,
                      counted: dict[str, Any], remarks: str | None) -> CashierShift:
    shift = await session.scalar(select(CashierShift).where(CashierShift.id == shift_id).with_for_update())
    if shift is None:
        raise ShiftError("Shift not found")
    if shift.status != "OPEN":
        raise ShiftError("Shift is already closed")
    if shift.user_id != _uid(current_user) and not user_roles.acts_as(current_user, *REOPEN_ROLES):
        raise ShiftForbidden("Only the cashier or a hospital admin can close this shift")
    collected = await system_totals(session, shift.id)
    refunded = await refund_totals(session, shift.id)
    expected = expected_totals(collected, refunded, d(shift.opening_float))
    counted_d = {str(k): q(d(v)) for k, v in (counted or {}).items()}
    if any(v < 0 for v in counted_d.values()):
        raise ShiftError("Counted amounts cannot be negative")
    modes = set(expected) | set(counted_d)
    variance = {m: counted_d.get(m, ZERO) - expected.get(m, ZERO) for m in modes}
    if any(v != 0 for v in variance.values()) and not (remarks or "").strip():
        raise ShiftError("Counted totals differ from the system: remarks are required")
    shift.status = "CLOSED"
    shift.closed_at = datetime.now(timezone.utc)
    shift.closed_by = _uid(current_user)
    shift.counted = money_map(counted_d)
    shift.system_totals = money_map(expected)
    shift.variance = money_map(variance)
    shift.total_counted = sum(counted_d.values(), ZERO)
    shift.total_system = sum(expected.values(), ZERO)
    shift.total_variance = shift.total_counted - shift.total_system
    shift.remarks = (remarks or "").strip() or None
    await session.flush()
    return shift


async def reopen_shift(session: AsyncSession, shift_id: uuid.UUID, current_user: dict, reason: str) -> CashierShift:
    if not user_roles.acts_as(current_user, *REOPEN_ROLES):
        raise ShiftForbidden("Only a hospital admin can reopen a shift")
    if not (reason or "").strip():
        raise ShiftError("A reason is required")
    shift = await session.scalar(select(CashierShift).where(CashierShift.id == shift_id).with_for_update())
    if shift is None:
        raise ShiftError("Shift not found")
    if shift.status != "CLOSED":
        raise ShiftError("Shift is not closed")
    if await current_shift(session, shift.user_id) is not None:
        raise ShiftError("The cashier has another open shift; close it first")
    history = list(shift.close_history or [])
    history.append({"closed_at": shift.closed_at.isoformat() if shift.closed_at else None,
                    "closed_by": str(shift.closed_by) if shift.closed_by else None, "counted": shift.counted,
                    "system_totals": shift.system_totals, "variance": shift.variance, "remarks": shift.remarks})
    shift.close_history = history
    shift.status = "OPEN"
    shift.reopened_at = datetime.now(timezone.utc)
    shift.reopened_by = _uid(current_user)
    shift.reopen_reason = reason.strip()
    for attr in ("closed_at", "closed_by", "counted", "system_totals", "variance", "total_counted", "total_system",
                 "total_variance", "remarks"):
        setattr(shift, attr, None)
    await session.flush()
    return shift


async def _day_bounds(session: AsyncSession, day: date) -> tuple[datetime, datetime]:
    _, tz = await tenant_timezone(session, tenant_schema_var.get())
    start = datetime.combine(day, time.min, tzinfo=tz)
    return start.astimezone(timezone.utc), (start + timedelta(days=1)).astimezone(timezone.utc)


async def _by_account(session: AsyncSession, facility_id: uuid.UUID | None, start: datetime, end: datetime) -> list[dict]:
    """HMS-R044: what each payment account took and gave back that day, online and at the counters. A refund that Razorpay
    has not made yet is not in it."""
    rows: dict[str, dict[str, Decimal]] = {}
    for model, at, key in ((Payment, Payment.paid_at, "collected"), (Refund, Refund.refunded_at, "refunded")):
        account = func.coalesce(model.account, "hospital")
        online = model.gateway.is_not(None) if model is Payment else model.payment_method == "razorpay"
        stmt = select(account, online, func.sum(model.amount)).where(at >= start, at < end)
        if model is Refund:
            stmt = stmt.where(Refund.status == "completed")
        if facility_id is not None:
            stmt = stmt.join(Invoice, Invoice.id == model.invoice_id).join(Visit, Visit.id == Invoice.visit_id).where(
                Visit.facility_id == facility_id)
        for name, is_online, amount in (await session.execute(stmt.group_by(account, online))).all():
            row = rows.setdefault(name, {})
            for field in (key, f"{key}_online") if is_online else (key,):
                row[field] = row.get(field, ZERO) + d(amount)
    taken, returned = await prepayments.taken_and_returned(session, start, end, facility_id)       # HMS-R047: on no bill
    for key, parts in (("collected", [(a, t) for a, _, t, _ in taken]), ("refunded", returned)):
        for name, amount in parts:
            row = rows.setdefault(name, {})
            for field in (key, f"{key}_online"):
                row[field] = row.get(field, ZERO) + amount
    return [{"account": name, **{f: row.get(f, ZERO) for f in ("collected", "collected_online", "refunded", "refunded_online")},
             "net": row.get("collected", ZERO) - row.get("refunded", ZERO)} for name, row in sorted(rows.items())]


async def day_end_report(session: AsyncSession, facility_id: uuid.UUID | None, day: date) -> dict[str, Any]:
    start, end = await _day_bounds(session, day)
    stmt = select(CashierShift).where(CashierShift.opened_at >= start, CashierShift.opened_at < end)
    if facility_id is not None:
        stmt = stmt.where(CashierShift.facility_id == facility_id)
    shifts = list((await session.execute(stmt.order_by(CashierShift.opened_at))).scalars().all())
    by_mode: dict[str, Decimal] = {}
    refunds_by_mode: dict[str, Decimal] = {}
    by_user: dict[str, dict[str, Decimal]] = {}
    shift_rows = []
    for shift in shifts:
        collected = await system_totals(session, shift.id)
        for mode, amount in collected.items():
            by_mode[mode] = by_mode.get(mode, ZERO) + amount
            user = by_user.setdefault(str(shift.user_id), {})
            user[mode] = user.get(mode, ZERO) + amount
        refunded = await refund_totals(session, shift.id)
        for mode, amount in refunded.items():
            refunds_by_mode[mode] = refunds_by_mode.get(mode, ZERO) + amount
        shift_rows.append({
            "id": shift.id, "user_id": shift.user_id, "user_role": shift.user_role, "status": shift.status,
            "opened_at": shift.opened_at, "closed_at": shift.closed_at, "opening_float": d(shift.opening_float),
            "collections": money_map(collected), "collected_total": sum(collected.values(), ZERO),
            "refunds": money_map(refunded), "refunded_total": sum(refunded.values(), ZERO),
            "counted": shift.counted, "system_totals": shift.system_totals, "variance": shift.variance,
            "total_variance": shift.total_variance, "remarks": shift.remarks,
        })
    outside = select(Payment.payment_method, func.sum(Payment.amount)).where(
        Payment.shift_id.is_(None), Payment.paid_at >= start, Payment.paid_at < end)
    if facility_id is not None:
        outside = outside.join(Invoice, Invoice.id == Payment.invoice_id).join(Visit, Visit.id == Invoice.visit_id) \
            .where(Visit.facility_id == facility_id)
    not_in_shift = {m: d(t) for m, t in (await session.execute(outside.group_by(Payment.payment_method))).all()}
    for _, mode, amount, _ in (await prepayments.taken_and_returned(session, start, end, facility_id))[0]:
        not_in_shift[mode] = not_in_shift.get(mode, ZERO) + amount
    accounts = await _by_account(session, facility_id, start, end)
    dues_total, dues_count = await billing_worklist.dues(session, facility_id, start=start, end=end)
    return {
        "dues_total": dues_total, "dues_count": dues_count,
        "facility_id": facility_id, "date": day, "shifts": shift_rows,
        "open_shifts": sum(1 for s in shifts if s.status == "OPEN"),
        "collections_by_mode": money_map(by_mode),
        "collections_by_user": {u: money_map(m) for u, m in by_user.items()},
        "collections_total": sum(by_mode.values(), ZERO),
        "refunds_by_mode": money_map(refunds_by_mode),
        "refunds_total": sum(refunds_by_mode.values(), ZERO),
        "net_total": sum(by_mode.values(), ZERO) - sum(refunds_by_mode.values(), ZERO),
        "total_variance": sum((d(s.total_variance) for s in shifts if s.total_variance is not None), ZERO),
        "not_in_shift_by_mode": money_map(not_in_shift),
        "not_in_shift_total": sum(not_in_shift.values(), ZERO),
        "accounts": accounts,
    }


__all__ = ["ShiftError", "ShiftForbidden", "close_shift", "current_shift", "day_end_report", "open_shift",
           "expected_totals", "refund_totals", "reopen_shift", "require_open_shift", "system_totals"]
