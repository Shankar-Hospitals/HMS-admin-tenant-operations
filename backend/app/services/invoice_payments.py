"""A-14: one way to record money received against an invoice.

A consolidated visit bill can receive several payments (consultation at registration, lab later, ...), so every
path — the billing counter, the Razorpay webhook, the manual Razorpay sync and the nurse desk — records a
``Payment`` row and adds its amount to ``paid_amount``; the status follows from ``paid_amount`` against ``total``.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.engine import tenant_schema_var
from app.models.tenant.invoice import CLOSED_INVOICE_STATUSES, Invoice, Payment, invoice_status_for_payment
from app.services.invoice_lines import d, q
from app.services.outbox import emit_invoice_paid
from app.services.patient_routing import follow_bill
from app.services.razorpay_keys import HOSPITAL, account_for


class PaymentRejected(ValueError):
    pass


def receipt_number(invoice: Invoice, when: datetime) -> str:
    return f"RCT-{when:%Y%m%d}-{str(invoice.id)[:8].upper()}"


async def apply_payment(
    session: AsyncSession,
    invoice: Invoice,
    *,
    amount,
    payment_method: str,
    transaction_reference: str | None = None,
    gateway: str | None = None,
    paid_at: datetime | None = None,
    shift=None,
    account: str | None = None,
) -> Payment | None:
    """Record ``amount`` against ``invoice``. Returns ``None`` when ``transaction_reference`` was already recorded.

    Raises ``PaymentRejected`` for a closed or settled invoice, or an amount that is not positive or exceeds
    the balance. ``account`` (HMS-R044) is the payment account; by default the one the online order was made with, or
    for money taken at a counter the one of the bill's department. ``shift`` (A-16) is the collector's open cash shift for that money.
    """
    if transaction_reference:
        seen = await session.scalar(select(Payment.id).where(Payment.transaction_reference == transaction_reference))
        if seen is not None:
            return None
    if invoice.status in CLOSED_INVOICE_STATUSES or invoice.status == "paid":
        raise PaymentRejected(f"Invoice already {invoice.status}")
    amount = q(d(amount))
    balance = invoice.balance
    if amount <= 0 or amount > balance:
        raise PaymentRejected("Payment amount must be greater than zero and no more than the balance")
    if account is None:
        account = (invoice.payment_account or HOSPITAL) if gateway else await account_for(session, tenant_schema_var.get(), invoice)
    paid_at = paid_at or datetime.now(timezone.utc)
    payment = Payment(id=uuid.uuid4(), invoice_id=invoice.id, amount=amount, payment_method=payment_method,
                      transaction_reference=transaction_reference, gateway=gateway, paid_at=paid_at, account=account,
                      shift_id=shift.id if shift is not None else None,
                      collected_by=shift.user_id if shift is not None else None)
    session.add(payment)
    invoice.paid_amount = d(invoice.paid_amount) + amount
    invoice.payment_method = payment_method
    invoice.status = invoice_status_for_payment(d(invoice.total), d(invoice.paid_amount))
    if invoice.status == "paid":
        invoice.paid_at = paid_at
        invoice.receipt_number = invoice.receipt_number or receipt_number(invoice, paid_at)
        emit_invoice_paid(session, invoice)
    await follow_bill(session, invoice, {"sub": str(shift.user_id)} if shift is not None else None)   # HMS-R007
    return payment


__all__ = ["PaymentRejected", "apply_payment", "receipt_number"]
