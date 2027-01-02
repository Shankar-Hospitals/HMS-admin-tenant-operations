"""HMS-R047 (A-24): paying while booking online.

An online booking has no visit, so no bill. The payment waits in ``appointment_prepayments`` and goes on the visit's bill when
the patient checks in. What no bill takes goes back: the appointment was cancelled, the money came after the time was given
to others, or the fee was lower at check-in. With the setting ``online_refunds`` on ``automatic`` the worker sends it back through
Razorpay; with ``manual`` (the default) it waits on the billing page until billing returns it. A missed appointment is never
returned by itself: billing decides.

Whether a payment was made is only ever believed from Razorpay: its signed webhook, or its answer when HMS asks. Two rows
are always locked in the same order, the appointment first.
"""
from __future__ import annotations

import asyncio
import logging
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Iterable, Optional

from fastapi import HTTPException
from sqlalchemy import and_, func, or_, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import settings
from app.core.dependencies import ensure_feature_enabled
from app.core.razorpay_service import RefundRefused, create_razorpay_order, fetch_order_payments, send_refund
from app.db.engine import tenant_schema_var
from app.models.public.user import Tenant
from app.models.tenant.appointment import Appointment
from app.models.tenant.doctor import Doctor
from app.models.tenant.invoice import VISIT_BILL_SOURCE, Invoice
from app.models.tenant.patient import Patient
from app.models.tenant.prepayment import AppointmentPrepayment as Prepayment
from app.models.tenant.visit import Visit
from app.services import covers, follow_up, tariff
from app.services.audit_service import record_audit
from app.services.doctor_availability_service import tenant_timezone
from app.services.invoice_lines import ZERO, compute_line, consultation_line, d, q
from app.services.invoice_payments import apply_payment
from app.services.outbox import EventType, emit_event
from app.services.payment_refunds import GATEWAY, NO_ANSWER, NOT_CONNECTED, is_automatic
from app.services.razorpay_keys import HOSPITAL, tenant_razorpay_keys
from app.worker.outbox_consumer import HandlerRegistry, OutboxMessage, quoted_schema

logger = logging.getLogger(__name__)

HOLD = timedelta(minutes=15)            # how long the time is kept once the payment window is opened
CHECK_INTERVAL_SECONDS = 180
CHECK_AFTER, CHECK_UNTIL = timedelta(minutes=2), timedelta(hours=3)
LATE, CANCELLED, LESS = "paid after the time was released", "the appointment was cancelled", "the fee was lower at check-in"
BOOKED = ("scheduled", "confirmed")


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _patient(schema: str) -> dict:
    return {"role": "patient", "tenant_schema": schema}


def left(row: Prepayment) -> Decimal:
    """What is not on a bill."""
    return d(row.amount) - d(row.used_amount)


async def possible(session: AsyncSession, schema: str) -> bool:
    """The hospital can take money online: both features and a working Razorpay account."""
    tenant_id = await session.scalar(select(Tenant.id).where(Tenant.schema_name == schema))
    try:
        for feature in ("billing", "razorpay"):
            await ensure_feature_enabled(feature, {**_patient(schema), "tenant_id": str(tenant_id or "")}, session)
    except HTTPException:
        return False
    return await tenant_razorpay_keys(session, schema) is not None


async def fee_to_pay(session: AsyncSession, schema: str, appt: Appointment) -> Decimal:
    """What check-in will bill for this appointment: the fee of that day in the patient's plan, nothing for a free
    follow-up, and less or nothing with a check-up package or a health card (HMS-R053)."""
    doctor, patient = await session.get(Doctor, appt.doctor_id), await session.get(Patient, appt.patient_id)
    _, tz = await tenant_timezone(session, schema)
    day = appt.slot_time.astimezone(tz).date()
    fee = await tariff.consultation_fee(session, doctor, rate_plan_id=await tariff.visit_plan_id(session, patient.rate_plan_id),
                                        facility_id=appt.facility_id, on=day)
    if fee <= 0 or (await follow_up.evaluate(session, patient.id, doctor, now=appt.slot_time)).eligible:
        return ZERO
    return q(compute_line(await consultation_line(
        session, doctor, fee, cover=await covers.preview(session, patient.id, doctor, fee, day))).total)


async def of(session: AsyncSession, appointment_ids: Iterable[uuid.UUID]) -> dict[uuid.UUID, Prepayment]:
    ids = list(appointment_ids)
    return {p.appointment_id: p for p in await session.scalars(select(Prepayment).where(Prepayment.appointment_id.in_(ids)))} if ids else {}


async def _lock(session: AsyncSession, appointment_id: uuid.UUID) -> tuple[Appointment | None, Prepayment | None]:
    fresh = {"populate_existing": True}
    appt = await session.scalar(select(Appointment).where(Appointment.id == appointment_id).with_for_update().execution_options(**fresh))
    return appt, await session.scalar(select(Prepayment).where(
        Prepayment.appointment_id == appointment_id).with_for_update().execution_options(**fresh))


# ── paying ───────────────────────────────────────────────────────────────────

@dataclass
class Order:
    key_id: str
    order_id: str
    amount: Decimal
    held_until: datetime


def _held(appt: Appointment | None) -> bool:
    return appt is not None and appt.status == "held" and appt.hold_expires_at is not None and appt.hold_expires_at > _now()


async def start(session: AsyncSession, schema: str, appointment_id: uuid.UUID) -> Order:
    """The Razorpay order for a held time. Asking again gives the same order, so nobody can pay twice."""
    released = HTTPException(status_code=409, detail="This time is no longer held. Please choose a time again.")
    keys = await tenant_razorpay_keys(session, schema)
    if keys is None:
        raise HTTPException(status_code=409, detail="Paying online is not possible now. Please pay at the hospital.")
    appt, row = await _lock(session, appointment_id)
    if not _held(appt):
        raise released
    if row is None:
        amount = await fee_to_pay(session, schema, appt)
        if amount <= 0:
            raise HTTPException(status_code=409, detail="There is nothing to pay for this appointment.")
        await session.commit()          # no lock is kept while Razorpay is asked
        made = await asyncio.to_thread(
            create_razorpay_order, amount_rupees=float(amount), receipt=str(appointment_id), key_id=keys.key_id,
            key_secret=keys.key_secret, notes={"tenant_schema": schema, "appointment_id": str(appointment_id)})
        if not made:
            raise HTTPException(status_code=502, detail="The payment could not be started. Please try again.")
        appt, row = await _lock(session, appointment_id)
        from app.api.v1.appointments import _lock_session_schedule
        if appt is not None:            # as when a hold is confirmed: a booking may be counting this hold as run out just now
            await _lock_session_schedule(session, appt, schema)
        if not _held(appt):
            raise released
        if row is None:                 # else a second press was faster; its order counts, ours is never paid
            row = Prepayment(id=uuid.uuid4(), appointment_id=appt.id, amount=amount, order_id=str(made["id"]), account=HOSPITAL,
                             status="created")
            session.add(row)
            appt.hold_expires_at = max(appt.hold_expires_at, _now() + HOLD)
            await session.commit()
    if row.status != "created":
        raise HTTPException(status_code=409, detail="This appointment is paid already.")
    return Order(keys.key_id, row.order_id, d(row.amount), appt.hold_expires_at)


async def received(session: AsyncSession, schema: str, appointment_id: uuid.UUID, payment: dict) -> bool:
    """Razorpay took the money: book the held time. False when it was known already. Commits.

    ``payment`` is Razorpay's own record. Raises 400 when it does not fit the order.
    """
    appt, row = await _lock(session, appointment_id)
    if row is None or row.status != "created":
        return False
    if (payment.get("status") != "captured" or payment.get("currency") != "INR" or payment.get("order_id") != row.order_id
            or not payment.get("id") or payment.get("amount") != int(d(row.amount) * 100)):
        raise HTTPException(status_code=400, detail="The payment does not match the order")
    row.status, row.payment_id, row.paid_at = "paid", str(payment["id"]), _now()
    row.payment_method = str(payment.get("method") or GATEWAY)[:20]
    record_audit(session, current_user=_patient(schema), action="PAID_ONLINE", resource_type="appointment_prepayment", resource_id=row.id,
                 patient_id=appt.patient_id, new_value={"amount": str(row.amount), "appointment_id": str(appt.id)})
    if _held(appt):
        from app.api.v1.appointments import confirm_hold
        record_audit(session, current_user=_patient(schema), action="BOOKED_ONLINE", resource_type="appointment", resource_id=appt.id,
                     patient_id=appt.patient_id, new_value={"slot_time": appt.slot_time.isoformat(), "channel": appt.channel})
        await session.flush()
        await confirm_hold(appt.id, session, _patient(schema))       # commits both
        return True
    if appt.status not in BOOKED:
        visit = await session.scalar(select(Visit).where(Visit.appointment_id == appt.id, Visit.status != "CANCELLED")
                                     .order_by(Visit.created_at.desc()).limit(1))
        if visit is not None:           # checked in meanwhile
            await _use(session, row, await session.scalar(select(Invoice).where(
                Invoice.visit_id == visit.id, Invoice.source == VISIT_BILL_SOURCE,
                Invoice.status.not_in(("cancelled", "refunded"))).with_for_update()), visit)
        else:
            await _give_back(session, row, LATE)
    await session.commit()
    return True


async def ask_razorpay(session: AsyncSession, schema: str, row: Prepayment) -> bool:
    """Ask whether an order was paid, in case the webhook is late or was lost."""
    if row.status != "created":
        return False
    appointment_id, order_id = row.appointment_id, row.order_id
    keys = await tenant_razorpay_keys(session, schema, row.account)
    await session.commit()              # no lock is kept while Razorpay is asked
    if keys is None:
        return False
    payment = await asyncio.to_thread(fetch_order_payments, order_id=order_id, key_id=keys.key_id, key_secret=keys.key_secret)
    if not payment or payment.get("status") != "captured":
        return False
    return await received(session, schema, appointment_id, {**payment, "order_id": payment.get("order_id") or order_id})


async def from_webhook(session: AsyncSession, schema: str, account: str, order_id: str, payment: dict) -> str | None:
    """None: not an order of ours."""
    row = await session.scalar(select(Prepayment).where(Prepayment.order_id == order_id, Prepayment.account == account))
    if row is None:
        return None
    if payment.get("status") == "authorized":
        return "ignored"                # Razorpay captures it by itself and then tells us
    return "processed" if await received(session, schema, row.appointment_id, payment) else "idempotent"


# ── on the bill ──────────────────────────────────────────────────────────────

async def _use(session: AsyncSession, row: Prepayment, bill: Invoice | None, visit: Visit) -> None:
    amount = min(d(row.amount), bill.balance) if bill is not None and bill.status != "paid" else ZERO
    if amount > 0:
        await apply_payment(session, bill, amount=amount, payment_method=row.payment_method or GATEWAY, transaction_reference=row.payment_id,
                            gateway=GATEWAY, paid_at=row.paid_at, account=row.account)
        bill.razorpay_payment_id = row.payment_id
        row.used_amount, row.invoice_id = amount, bill.id
        if bill.status == "paid":
            visit.billing_completed_at = _now()
    if left(row) > 0:
        await _give_back(session, row, LESS)
    else:
        row.status = "used"


async def use_for_visit(session: AsyncSession, visit: Visit, bill: Invoice | None) -> None:
    """At check-in, in its transaction: what was paid online goes on the new bill."""
    if visit.appointment_id is None or not (await of(session, [visit.appointment_id])):
        return
    _, row = await _lock(session, visit.appointment_id)
    if row.status == "paid":
        await _use(session, row, bill, visit)


# ── giving it back ───────────────────────────────────────────────────────────

def _send(session: AsyncSession, row: Prepayment) -> None:
    row.status, row.failure = "returning", None
    emit_event(session, EventType.PREPAYMENT_RETURN_REQUESTED, row, {"round": uuid.uuid4().hex[:7]})


async def _give_back(session: AsyncSession, row: Prepayment, reason: str) -> None:
    row.status, row.return_reason = "to_return", reason
    if await is_automatic(session):
        _send(session, row)


def _waiting():
    return or_(Prepayment.status == "to_return", and_(Prepayment.status == "paid", Appointment.status == "no_show"))


async def to_return(session: AsyncSession, limit: int = 200) -> list[tuple[Prepayment, Appointment, Patient, Doctor]]:
    """For billing: money to return, and money of patients who did not come."""
    return list((await session.execute(
        select(Prepayment, Appointment, Patient, Doctor).join(Appointment, Appointment.id == Prepayment.appointment_id)
        .join(Patient, Patient.id == Appointment.patient_id).join(Doctor, Doctor.id == Appointment.doctor_id)
        .where(_waiting()).order_by(Prepayment.paid_at).limit(limit))).all())


async def give_back(session: AsyncSession, prepayment_id: uuid.UUID, current_user: dict, *, by_hand: bool, note: str | None) -> None:
    """Billing returns it, through Razorpay or by hand. Commits."""
    known = await session.get(Prepayment, prepayment_id)
    if known is None:
        raise HTTPException(status_code=404, detail="Payment not found")
    appt, row = await _lock(session, known.appointment_id)
    if not (row.status == "to_return" or (row.status == "paid" and appt.status == "no_show")):
        raise HTTPException(status_code=409, detail="This payment does not have to be returned, or is being returned already")
    if by_hand and not (note or "").strip():
        raise HTTPException(status_code=422, detail="Say how the money was returned")
    record_audit(session, current_user=current_user, action="REFUND_BY_HAND" if by_hand else "REFUND", resource_type="appointment_prepayment",
                 resource_id=row.id, patient_id=appt.patient_id, old_value={"status": row.status, "failure": row.failure},
                 new_value={"amount": str(left(row))}, reason=note)
    row.return_reason = row.return_reason or "the patient did not come"
    row.returned_by = uuid.UUID(str(current_user["sub"]))
    if by_hand:
        row.status, row.failure, row.returned_at = "returned", None, _now()
    else:
        _send(session, row)
    await session.commit()


async def return_failed_later(session: AsyncSession, account: str, entity: dict) -> bool:
    """Razorpay's webhook ``refund.failed``, after it had accepted the refund."""
    gateway_id = str(entity.get("id") or "")
    try:
        ours = [Prepayment.id == uuid.UUID(hex=str(entity.get("receipt") or "")[:32])]
    except ValueError:
        ours = []
    match = ours + ([Prepayment.gateway_refund_id == gateway_id] if gateway_id else [])
    row = await session.scalar(select(Prepayment).where(or_(*match), Prepayment.account == account).with_for_update()) if match else None
    if row is None or row.status not in ("returning", "returned") or row.gateway_refund_id not in (None, gateway_id):
        return False
    row.status, row.failure, row.gateway_refund_id, row.returned_at = "to_return", "Razorpay could not return the money", None, None
    return True


# ── reports ──────────────────────────────────────────────────────────────────

async def taken_and_returned(session: AsyncSession, start: datetime, end: datetime,
                             facility_id: uuid.UUID | None = None) -> tuple[list[tuple[str, str, Decimal, int]], list[tuple[str, Decimal]]]:
    """Money of these days that is on no bill: [(account, mode, amount, count)] paid and [(account, amount)] returned.

    What a bill took is a payment of that bill, with the day it was paid; so a day's total stays the same after check-in.
    """
    rest = Prepayment.amount - Prepayment.used_amount
    paid = select(Prepayment.account, Prepayment.payment_method, func.sum(rest), func.count()).where(
        Prepayment.paid_at >= start, Prepayment.paid_at < end, rest > 0).group_by(Prepayment.account, Prepayment.payment_method)
    back = select(Prepayment.account, func.sum(rest)).where(
        Prepayment.status == "returned", Prepayment.returned_at >= start, Prepayment.returned_at < end).group_by(Prepayment.account)
    if facility_id is not None:
        paid, back = (s.join(Appointment, Appointment.id == Prepayment.appointment_id).where(Appointment.facility_id == facility_id)
                      for s in (paid, back))
    return ([(a, m or GATEWAY, d(t), n) for a, m, t, n in (await session.execute(paid)).all()],
            [(a, d(t)) for a, t in (await session.execute(back)).all()])


# ── the worker's side ────────────────────────────────────────────────────────

class Prepayments:
    def __init__(self, session_factory: Optional[async_sessionmaker] = None, max_attempts: int = settings.OUTBOX_MAX_ATTEMPTS) -> None:
        if session_factory is None:
            from app.db.engine import AsyncSessionLocal
            session_factory = AsyncSessionLocal
        self.session_factory, self.max_attempts = session_factory, max_attempts

    def register(self, registry: HandlerRegistry) -> None:
        registry.register(EventType.PREPAYMENT_RETURN_REQUESTED)(self.send_back)
        registry.also(EventType.APPOINTMENT_CANCELLED)(self.cancelled)       # the booking page's cache listens too

    async def _open(self, s: AsyncSession, schema: str) -> None:
        await s.execute(text(f"SET search_path TO {quoted_schema(schema)}, public"))

    async def cancelled(self, message: OutboxMessage) -> None:
        """However it was cancelled: online, at the desk, or because the doctor is away."""
        async with self.session_factory() as s:
            await self._open(s, message.tenant_schema)
            appt, row = await _lock(s, message.aggregate_id)
            if row is not None and row.status == "paid" and appt.status == "cancelled":
                await _give_back(s, row, CANCELLED)
                await s.commit()

    async def check_orders(self, schema: str, now: Optional[datetime] = None) -> int:
        """Orders that were paid although no webhook said so."""
        now, found = now or _now(), 0
        token = tenant_schema_var.set(schema)
        try:
            async with self.session_factory() as s:
                await self._open(s, schema)
                ids = list(await s.scalars(select(Prepayment.id).where(
                    Prepayment.status == "created", Prepayment.created_at <= now - CHECK_AFTER, Prepayment.created_at > now - CHECK_UNTIL)))
            for row_id in ids:
                async with self.session_factory() as s:
                    await self._open(s, schema)
                    try:
                        found += await ask_razorpay(s, schema, await s.get(Prepayment, row_id))
                    except HTTPException as exc:
                        logger.warning("online payment %s was not accepted: %s", row_id, exc.detail)
        finally:
            tenant_schema_var.reset(token)
        return found

    async def _finish(self, schema: str, row_id: uuid.UUID, *, gateway_id: str | None = None, failure: str | None = None) -> None:
        async with self.session_factory() as s:
            await self._open(s, schema)
            row = await s.get(Prepayment, row_id, with_for_update=True)
            if row is None or row.status != "returning":
                return
            if failure is None:
                row.status, row.gateway_refund_id, row.returned_at = "returned", gateway_id, _now()
            else:
                row.status, row.failure = "to_return", failure[:300]
            await s.commit()

    async def send_back(self, message: OutboxMessage) -> None:
        schema, row_id = message.tenant_schema, message.aggregate_id
        async with self.session_factory() as s:
            await self._open(s, schema)
            row = await s.get(Prepayment, row_id)
            if row is None or row.status != "returning":
                return
            keys = await tenant_razorpay_keys(s, schema, row.account)
            paise, payment_id = int(left(row) * 100), row.payment_id
        if keys is None:
            return await self._finish(schema, row_id, failure=NOT_CONNECTED)
        try:
            gateway_id = await asyncio.to_thread(
                send_refund, payment_id=payment_id, amount_paise=paise, refund_ref=row_id.hex,
                attempt=message.payload.get("round", "0"), key_id=keys.key_id, key_secret=keys.key_secret)
        except RefundRefused as exc:
            logger.warning("Razorpay refused to return prepayment %s", row_id)
            return await self._finish(schema, row_id, failure=f"Razorpay: {exc}")
        except Exception:
            if message.attempts >= self.max_attempts:
                await self._finish(schema, row_id, failure=NO_ANSWER)
            raise
        await self._finish(schema, row_id, gateway_id=gateway_id)
