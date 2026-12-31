"""HMS-R044: money that was paid online goes back through the account that took it.

A credit note says how much is returned. ``plan_refunds`` splits it over the online payments of the bill. With the hospital
setting ``online_refunds`` on ``automatic`` each part is sent to Razorpay by the worker, after the credit note is saved;
with ``manual`` (the default) HMS only records it and billing returns the money in Razorpay, as before.

A part is ``pending`` until Razorpay takes it, then ``completed``. When Razorpay refuses, it is ``failed`` with the reason, and
the bill is on the billing home under "To return" until somebody sends it again or records that it was returned by hand.
"""
from __future__ import annotations

import asyncio
import logging
import uuid
from datetime import datetime, timezone
from decimal import Decimal

from fastapi import HTTPException
from sqlalchemy import func, or_, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import settings
from app.core.razorpay_service import RefundRefused, send_refund
from app.models.tenant.invoice import Invoice, Payment, Refund
from app.services import hospital_settings
from app.services.audit_service import record_audit
from app.services.invoice_lines import ZERO, d
from app.services.outbox import EventType, emit_event
from app.services.razorpay_keys import HOSPITAL, tenant_razorpay_keys
from app.worker.outbox_consumer import HandlerRegistry, OutboxMessage, quoted_schema

logger = logging.getLogger(__name__)
GATEWAY = "razorpay"
NOT_CONNECTED = "The payment account that took this money is not connected any more"
NO_ANSWER = "Razorpay did not answer. Look in Razorpay whether the money was returned before you send it again"


async def plan_refunds(session: AsyncSession, invoice: Invoice, amount: Decimal) -> list[tuple[Payment | None, Decimal]]:
    """The online payments ``amount`` goes back to; one that covers it all comes before a split. ``None``: no known payment."""
    payments = list(await session.scalars(select(Payment).where(
        Payment.invoice_id == invoice.id, Payment.gateway == GATEWAY, Payment.transaction_reference.is_not(None),
    ).order_by(Payment.paid_at.desc(), Payment.id)))
    if not payments:
        return [(None, amount)]
    given = dict((await session.execute(select(Refund.payment_id, func.sum(Refund.amount)).where(
        Refund.invoice_id == invoice.id, Refund.payment_method == GATEWAY).group_by(Refund.payment_id))).all())
    unknown = d(given.pop(None, None) or 0)     # returned before HMS kept which payment it was
    left = {}
    for payment in payments:
        rest = max(d(payment.amount) - d(given.get(payment.id) or 0), ZERO)
        taken = min(rest, unknown)
        left[payment.id], unknown = rest - taken, unknown - taken
    whole = next((p for p in payments if left[p.id] >= amount), None)
    if whole is not None:
        return [(whole, amount)]
    parts: list[tuple[Payment | None, Decimal]] = []
    for payment in payments:
        part = min(left[payment.id], amount)
        if part > 0:
            parts.append((payment, part))
            amount -= part
    return parts + ([(None, amount)] if amount > 0 else [])     # e.g. a part that was paid in cash


async def is_automatic(session: AsyncSession) -> bool:
    return await hospital_settings.get_setting(session, hospital_settings.ONLINE_REFUNDS) == "automatic"


def send(session: AsyncSession, refund: Refund) -> None:
    """Hand the refund to the worker. A new ``round`` each time lets Razorpay look at it afresh after a refusal."""
    refund.status, refund.failure = "pending", None
    emit_event(session, EventType.REFUND_REQUESTED, refund, {"round": uuid.uuid4().hex[:7]})


async def _failed(session: AsyncSession, refund_id: uuid.UUID) -> tuple[Refund, Invoice]:
    refund = await session.scalar(select(Refund).where(Refund.id == refund_id).with_for_update())
    if refund is None:
        raise HTTPException(status_code=404, detail="Refund not found")
    if refund.status != "failed":
        raise HTTPException(status_code=409, detail=f"This refund is {refund.status}")
    return refund, await session.get(Invoice, refund.invoice_id)


async def send_again(session: AsyncSession, refund_id: uuid.UUID, current_user: dict) -> Refund:
    refund, invoice = await _failed(session, refund_id)
    record_audit(session, current_user=current_user, action="REFUND_RETRY", resource_type="refund", resource_id=refund.id,
                 visit_id=invoice.visit_id, old_value={"failure": refund.failure}, new_value={"amount": str(refund.amount)})
    send(session, refund)
    await session.commit()
    return refund


async def returned_by_hand(session: AsyncSession, refund_id: uuid.UUID, current_user: dict, note: str) -> Refund:
    refund, invoice = await _failed(session, refund_id)
    record_audit(session, current_user=current_user, action="REFUND_BY_HAND", resource_type="refund", resource_id=refund.id,
                 visit_id=invoice.visit_id, old_value={"failure": refund.failure}, new_value={"amount": str(refund.amount)}, reason=note)
    refund.status, refund.failure, refund.refunded_at = "completed", None, datetime.now(timezone.utc)
    await session.commit()
    return refund


async def refund_failed_later(session: AsyncSession, account: str, entity: dict) -> bool:
    """Razorpay's webhook ``refund.failed``: it took the refund, but the money could not be returned."""
    gateway_id, ours = str(entity.get("id") or ""), str(entity.get("receipt") or "")[:32]
    match = [Refund.gateway_refund_id == gateway_id] if gateway_id else []
    try:
        match.append(Refund.id == uuid.UUID(hex=ours))
    except ValueError:
        pass
    refund = await session.scalar(select(Refund).where(
        or_(*match), func.coalesce(Refund.account, HOSPITAL) == account, Refund.payment_id.is_not(None),
    ).with_for_update()) if match else None
    # A late message about an earlier attempt must not touch one that was sent again since.
    if refund is None or refund.status == "failed" or (refund.gateway_refund_id not in (None, gateway_id)):
        return False
    refund.status, refund.failure, refund.gateway_refund_id = "failed", "Razorpay could not return the money", None
    return True


class OnlineRefunds:
    """The worker's side."""

    def __init__(self, session_factory: async_sessionmaker, max_attempts: int = settings.OUTBOX_MAX_ATTEMPTS) -> None:
        self.session_factory = session_factory
        self.max_attempts = max_attempts

    def register(self, registry: HandlerRegistry) -> None:
        registry.register(EventType.REFUND_REQUESTED)(self.handle)

    async def _finish(self, schema: str, refund_id: uuid.UUID, *, gateway_id: str | None = None, failure: str | None = None) -> None:
        async with self.session_factory() as s:
            await s.execute(text(f"SET search_path TO {quoted_schema(schema)}, public"))
            refund = await s.get(Refund, refund_id, with_for_update=True)
            if refund is None or refund.status != "pending":
                return
            if failure is None:
                refund.status, refund.gateway_refund_id, refund.refunded_at = "completed", gateway_id, datetime.now(timezone.utc)
            else:
                refund.status, refund.failure = "failed", failure[:300]
            await s.commit()

    async def handle(self, message: OutboxMessage) -> None:
        schema, refund_id = message.tenant_schema, message.aggregate_id
        async with self.session_factory() as s:
            await s.execute(text(f"SET search_path TO {quoted_schema(schema)}, public"))
            refund = await s.get(Refund, refund_id)
            if refund is None or refund.status != "pending" or refund.payment_id is None:
                return
            payment = await s.get(Payment, refund.payment_id)
            keys = await tenant_razorpay_keys(s, schema, payment.account or HOSPITAL)
            paise, reference = int(d(refund.amount) * 100), payment.transaction_reference
        if keys is None:
            return await self._finish(schema, refund_id, failure=NOT_CONNECTED)
        try:
            gateway_id = await asyncio.to_thread(
                send_refund, payment_id=reference, amount_paise=paise, refund_ref=refund_id.hex,
                attempt=message.payload.get("round", "0"), key_id=keys.key_id, key_secret=keys.key_secret)
        except RefundRefused as exc:
            logger.warning("Razorpay refused refund %s", refund_id)
            return await self._finish(schema, refund_id, failure=f"Razorpay: {exc}")
        except Exception:
            if message.attempts >= self.max_attempts:
                await self._finish(schema, refund_id, failure=NO_ANSWER)
            raise
        await self._finish(schema, refund_id, gateway_id=gateway_id)
