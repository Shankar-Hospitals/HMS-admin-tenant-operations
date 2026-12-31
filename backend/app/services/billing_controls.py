"""A-15: discount limits and approvals, bill cancellation, credit notes.

Discounts
    Each role has a limit (``billing_discount_limits``: percent of the bill's gross and an amount); no row means 0,
    ``hospital_admin`` is unlimited. The check is cumulative: the bill's existing discount plus the new one. Within
    the limit the discount is applied at once (and recorded as an approved request, for the audit trail); above it a
    PENDING request is created and an approver whose own limit covers it (not the requester) approves or rejects.
    A discount is spread over the bill's lines in proportion to their net amount and GST is recomputed on the
    discounted values; it may not bring the bill below what has already been paid. Pharmacy dispense invoices are
    not discounted here (their amount authorises the dispense).

Cancellation
    Only an unpaid bill (nothing collected) can be cancelled, always with a reason. ``hospital_admin`` cancels at
    once and is the approver; anyone else creates a PENDING request that a hospital admin approves. A cancelled bill
    cannot change afterwards (enforced here and by database triggers).

Credit notes
    Money is returned on a paid bill only through a credit note: per line (an amount up to what is still creditable
    on that line) or in full (the refundable amount spread over the lines). Each credit-note line carries the
    original line's GST in proportion, so ``taxable + CGST + SGST + IGST = total`` per line and in total; the credit
    note is paired with one refund of the same amount. When everything collected has been refunded the bill
    becomes ``refunded``.
    A part-paid bill can only be closed (HMS-R042): the credit note covers the whole bill, the refund is what was paid,
    and nothing more is owed.

Refund channel (A-50)
    A refund goes back the way the money came in (the latest payment on the bill decides) unless the refunder names
    the mode (``refund_method``). Money collected through
    the gateway is refunded through the gateway (method ``razorpay``, no cash shift). Money collected at a counter
    is handed back at a counter: the refunder needs an open cash shift, and the refund is stamped with that shift so
    shift close nets it from the expected total.
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal

from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import roles as user_roles
from app.models.tenant.invoice import (
    CLOSED_INVOICE_STATUSES,
    BillingApprovalRequest,
    CreditNote,
    CreditNoteLine,
    DiscountLimit,
    Invoice,
    InvoiceLine,
    Payment,
    Refund,
)
from app.db.engine import tenant_schema_var
from app.services import payment_refunds
from app.services.razorpay_keys import HOSPITAL, account_for
from app.services.invoice_lines import LineInput, ZERO, _apply_totals, allocate_discount, compute_line, d, invoice_lines, q
from app.services.patient_routing import follow_bill

GATEWAY_REFUND_METHOD = "razorpay"
ONLINE_INVOICE_METHODS = ("online", "razorpay")
UNLIMITED_ROLES = ("hospital_admin",)
CANCEL_APPROVER_ROLES = ("hospital_admin",)


class BillingControlError(ValueError):
    status_code = 400


class ApprovalRequired(BillingControlError):
    status_code = 403


class Conflict(BillingControlError):
    status_code = 409


@dataclass(frozen=True)
class Limit:
    max_percent: Decimal | None  # None = unlimited
    max_amount: Decimal | None

    def covers(self, amount: Decimal, percent: Decimal) -> bool:
        if self.max_percent is None:
            return True
        return amount <= self.max_amount and percent <= self.max_percent


def _uid(current_user: dict) -> uuid.UUID:
    return uuid.UUID(str(current_user["sub"]))


async def discount_limit(session: AsyncSession, role: str | None) -> Limit:
    if role in UNLIMITED_ROLES:
        return Limit(None, None)
    row = await session.scalar(select(DiscountLimit).where(DiscountLimit.role == role))
    if row is None:
        return Limit(ZERO, ZERO)
    return Limit(d(row.max_percent), d(row.max_amount))


async def within_limit(session: AsyncSession, current_user: dict, amount: Decimal, percent: Decimal) -> bool:
    """One of the user's roles allows this discount (HMS-R069); the request is then made with that role."""
    for role in [current_user.get("role"), *user_roles.held(current_user)]:
        if (await discount_limit(session, role)).covers(amount, percent):
            return user_roles.acts_as(current_user, role)
    return False


def _gross(invoice: Invoice) -> Decimal:
    return d(invoice.subtotal)


def discount_percent(invoice: Invoice, total_discount: Decimal) -> Decimal:
    gross = _gross(invoice)
    return (total_discount * 100 / gross).quantize(Decimal("0.01")) if gross > 0 else Decimal("100.00")


def _discountable(invoice: Invoice) -> None:
    if invoice.status in CLOSED_INVOICE_STATUSES:
        raise Conflict(f"Invoice is {invoice.status}")
    if invoice.source in ("pharmacy_dispense", "pharmacy"):
        raise Conflict("Pharmacy dispense invoices cannot be discounted")


def resolve_amount(invoice: Invoice, amount, percent) -> Decimal:
    if (amount is None) == (percent is None):
        raise BillingControlError("Give either amount or percent")
    if percent is not None:
        percent = d(percent)
        if percent <= 0 or percent > 100:
            raise BillingControlError("percent must be greater than 0 and at most 100")
        return q(_gross(invoice) * percent / 100)
    amount = q(d(amount))
    if amount <= 0:
        raise BillingControlError("amount must be greater than zero")
    return amount


async def apply_discount(session: AsyncSession, invoice: Invoice, amount: Decimal) -> None:
    """Spread ``amount`` over the invoice's lines and recompute GST and totals."""
    _discountable(invoice)
    lines = await invoice_lines(session, invoice.id)
    open_lines = [li for li in lines if q(d(li.qty) * d(li.rate)) - d(li.discount) > 0]
    if not open_lines:
        raise BillingControlError("Nothing left to discount on this invoice")
    inputs = [LineInput(description=li.description, qty=d(li.qty), rate=d(li.rate), discount=d(li.discount),
                        gst_rate=d(li.gst_rate), tax_inclusive=li.tax_inclusive, interstate=d(li.igst) > 0)
              for li in open_lines]
    allocate_discount(inputs, amount)  # raises when the discount exceeds what is left
    for line, item in zip(open_lines, inputs):
        a = compute_line(item)
        line.discount, line.taxable_value = a.discount, a.taxable_value
        line.cgst, line.sgst, line.igst, line.total = a.cgst, a.sgst, a.igst, a.total
    new_total = sum((d(li.total) for li in lines), ZERO)
    if new_total < d(invoice.paid_amount):
        raise Conflict("The discount would bring the bill below the amount already paid; refund with a credit note instead")
    _apply_totals(invoice, lines)
    await session.flush()
    await follow_bill(session, invoice)   # HMS-R007


async def _pending(session: AsyncSession, invoice_id: uuid.UUID, kind: str) -> BillingApprovalRequest | None:
    return await session.scalar(select(BillingApprovalRequest).where(
        BillingApprovalRequest.invoice_id == invoice_id, BillingApprovalRequest.kind == kind,
        BillingApprovalRequest.status == "PENDING"))


async def request_discount(session: AsyncSession, invoice: Invoice, current_user: dict, *, amount=None,
                           percent=None, reason: str) -> BillingApprovalRequest:
    """Apply a discount within the user's limit, or file it for approval (status PENDING)."""
    _discountable(invoice)
    if not (reason or "").strip():
        raise BillingControlError("A reason is required")
    value = resolve_amount(invoice, amount, percent)
    if await _pending(session, invoice.id, "DISCOUNT") is not None:
        raise Conflict("A discount request is already pending for this invoice")
    cumulative = d(invoice.discount) + value
    pct = discount_percent(invoice, cumulative)
    within = await within_limit(session, current_user, cumulative, pct)
    now = datetime.now(timezone.utc)
    req = BillingApprovalRequest(id=uuid.uuid4(), invoice_id=invoice.id, kind="DISCOUNT", status="PENDING",
                                 amount=value, percent=pct, reason=reason.strip(), requested_by=_uid(current_user),
                                 requested_role=str(current_user.get("role")), requested_at=now)
    session.add(req)
    if within:
        await apply_discount(session, invoice, value)
        req.status, req.decided_by, req.decided_role, req.decided_at = "APPROVED", req.requested_by, req.requested_role, now
        req.decision_note = "within the requester's limit"
    await session.flush()
    return req


async def check_inline_discount(session: AsyncSession, invoice: Invoice | None, current_user: dict,
                                amount: Decimal, gross_added: Decimal) -> None:
    """A discount given while adding charges (``POST /billing``) must be within the user's limit."""
    if amount <= 0:
        return
    existing_discount = d(invoice.discount) if invoice is not None else ZERO
    gross = (_gross(invoice) if invoice is not None else ZERO) + gross_added
    cumulative = existing_discount + amount
    pct = (cumulative * 100 / gross).quantize(Decimal("0.01")) if gross > 0 else Decimal("100.00")
    if not await within_limit(session, current_user, cumulative, pct):
        raise ApprovalRequired("This discount is above your limit: add the charges without it and request the "
                               "discount for approval")


def _cancellable(invoice: Invoice) -> None:
    if invoice.status == "cancelled":
        raise Conflict("Invoice is already cancelled")
    if invoice.status in ("paid", "refunded") or d(invoice.paid_amount) > 0:
        raise Conflict("Money has been collected on this invoice: refund it with a credit note instead")


def mark_cancelled(invoice: Invoice, *, cancelled_by: uuid.UUID, approved_by: uuid.UUID, reason: str) -> None:
    _cancellable(invoice)
    invoice.status = "cancelled"
    invoice.cancelled_at = datetime.now(timezone.utc)
    invoice.cancelled_by = cancelled_by
    invoice.cancel_approved_by = approved_by
    invoice.cancel_reason = reason


async def request_cancellation(session: AsyncSession, invoice: Invoice, current_user: dict,
                               reason: str) -> BillingApprovalRequest:
    _cancellable(invoice)
    if await _pending(session, invoice.id, "CANCELLATION") is not None:
        raise Conflict("A cancellation request is already pending for this invoice")
    req = BillingApprovalRequest(id=uuid.uuid4(), invoice_id=invoice.id, kind="CANCELLATION", status="PENDING",
                                 reason=reason, requested_by=_uid(current_user),
                                 requested_role=str(current_user.get("role")), requested_at=datetime.now(timezone.utc))
    session.add(req)
    await session.flush()
    return req


async def decide(session: AsyncSession, req: BillingApprovalRequest, invoice: Invoice, current_user: dict, *,
                 approve: bool, note: str | None) -> BillingApprovalRequest:
    if req.status != "PENDING":
        raise Conflict(f"Request is already {req.status.lower()}")
    approver = _uid(current_user)
    if approver == req.requested_by:
        raise ApprovalRequired("You cannot decide your own request")
    if approve:
        if req.kind == "DISCOUNT":
            cumulative = d(invoice.discount) + d(req.amount)
            if not await within_limit(session, current_user, cumulative, discount_percent(invoice, cumulative)):
                raise ApprovalRequired("This discount is above your own limit")
            await apply_discount(session, invoice, d(req.amount))
        else:
            if not user_roles.acts_as(current_user, *CANCEL_APPROVER_ROLES):
                raise ApprovalRequired("Only a hospital admin can approve a cancellation")
            mark_cancelled(invoice, cancelled_by=req.requested_by, approved_by=approver, reason=req.reason)
            await follow_bill(session, invoice, current_user)   # HMS-R007
    elif req.kind == "CANCELLATION" and not user_roles.acts_as(current_user, *CANCEL_APPROVER_ROLES):
        raise ApprovalRequired("Only a hospital admin can decide a cancellation")
    req.status = "APPROVED" if approve else "REJECTED"
    req.decided_by, req.decided_role, req.decided_at = approver, current_user.get("role"), datetime.now(timezone.utc)
    req.decision_note = note
    await session.flush()
    return req


# ── credit notes ──────────────────────────────────────────────────────────────

async def credited_by_line(session: AsyncSession, invoice_id: uuid.UUID) -> dict[uuid.UUID, Decimal]:
    rows = (await session.execute(
        select(CreditNoteLine.invoice_line_id, func.sum(CreditNoteLine.total))
        .join(CreditNote, CreditNote.id == CreditNoteLine.credit_note_id)
        .where(CreditNote.invoice_id == invoice_id)
        .group_by(CreditNoteLine.invoice_line_id))).all()
    return {line_id: d(total) for line_id, total in rows}


def _split(amounts: dict[uuid.UUID, Decimal], total: Decimal) -> dict[uuid.UUID, Decimal]:
    """Spread ``total`` over keys in proportion to ``amounts`` (largest remainder, to the paisa)."""
    base = sum(amounts.values(), ZERO)
    paise = int(total * 100)
    shares = {k: v * paise / base for k, v in amounts.items()}
    floors = {k: int(s) for k, s in shares.items()}
    for k in sorted(shares, key=lambda k: shares[k] - floors[k], reverse=True)[:paise - sum(floors.values())]:
        floors[k] += 1
    return {k: Decimal(v) / 100 for k, v in floors.items() if v}


async def _next_number(session: AsyncSession) -> str:
    value = await session.scalar(text("SELECT nextval('credit_note_number_seq')"))
    return f"CN-{int(value):06d}"


@dataclass(frozen=True)
class RefundChannel:
    payment_method: str
    at_counter: bool


async def refund_channel(session: AsyncSession, invoice: Invoice, method: str | None = None) -> RefundChannel:
    """A-50: how money on ``invoice`` goes back — ``method`` when given, else the way the latest payment came in."""
    if method:
        return RefundChannel(method, method != GATEWAY_REFUND_METHOD)
    latest = (await session.execute(select(Payment.payment_method, Payment.gateway, Payment.shift_id).where(
        Payment.invoice_id == invoice.id).order_by(Payment.paid_at.desc(), Payment.id.desc()).limit(1))).first()
    if latest is not None:
        method, gateway, shift_id = latest
        if gateway and shift_id is None:
            return RefundChannel(GATEWAY_REFUND_METHOD, False)
        return RefundChannel(method or "cash", True)
    method = (invoice.payment_method or "cash").lower()  # bills settled before payments were recorded (A-14)
    if method in ONLINE_INVOICE_METHODS:
        return RefundChannel(GATEWAY_REFUND_METHOD, False)
    return RefundChannel(method, True)


async def issue_credit_note(session: AsyncSession, invoice: Invoice, current_user: dict, *, reason: str,
                            lines: list[tuple[uuid.UUID, Decimal]] | None = None,
                            payment_method: str | None = None, shift=None) -> CreditNote:
    """Credit (and refund) the given line amounts, or — with ``lines=None`` — everything still refundable.

    ``payment_method`` is how the money goes back (see ``refund_channel``); ``shift`` is the refunder's open cash
    shift, share-locked by the caller, for money handed back at a counter (A-50).
    """
    if not (reason or "").strip():
        raise BillingControlError("A reason is required")
    closing = invoice.status == "partially_paid"
    if invoice.status != "paid" and not closing:
        raise Conflict("Credit notes are issued against bills that were paid")
    if closing and lines is not None:
        raise Conflict("This bill is not fully paid. Collect the balance first, or return everything that was paid")
    refundable = d(invoice.paid_amount) - d(invoice.refunded_amount)
    if refundable <= 0:
        raise Conflict("Nothing left to refund on this invoice")
    invoice_rows = {li.id: li for li in await invoice_lines(session, invoice.id)}
    credited = await credited_by_line(session, invoice.id)
    creditable = {lid: d(li.total) - credited.get(lid, ZERO) for lid, li in invoice_rows.items()}
    if lines is None:
        open_lines = {lid: amt for lid, amt in creditable.items() if amt > 0}
        if not open_lines:
            raise Conflict("Nothing left to credit on this invoice")
        wanted = open_lines if closing else _split(open_lines, min(refundable, sum(open_lines.values(), ZERO)))
    else:
        wanted = {}
        for line_id, amount in lines:
            amount = q(d(amount))
            if line_id not in invoice_rows:
                raise BillingControlError("Line does not belong to this invoice")
            if line_id in wanted:
                raise BillingControlError("A line can appear once per credit note")
            if amount <= 0 or amount > creditable[line_id]:
                raise BillingControlError(f"Line {invoice_rows[line_id].line_no}: amount must be greater than zero "
                                          f"and at most {creditable[line_id]}")
            wanted[line_id] = amount
        if not wanted:
            raise BillingControlError("At least one line is required")
    total = sum(wanted.values(), ZERO)
    if total > refundable and not closing:
        raise Conflict(f"Only {refundable} can still be refunded on this invoice")

    note = CreditNote(id=uuid.uuid4(), credit_note_number=await _next_number(session), invoice_id=invoice.id,
                      reason=reason.strip(), created_by=_uid(current_user), total=total)
    session.add(note)
    await session.flush()
    sums = {"taxable_value": ZERO, "cgst": ZERO, "sgst": ZERO, "igst": ZERO}
    for line_id, amount in wanted.items():
        src: InvoiceLine = invoice_rows[line_id]
        ratio = amount / d(src.total)
        cgst, sgst, igst = q(d(src.cgst) * ratio), q(d(src.sgst) * ratio), q(d(src.igst) * ratio)
        taxable = amount - cgst - sgst - igst
        session.add(CreditNoteLine(id=uuid.uuid4(), credit_note_id=note.id, invoice_line_id=line_id,
                                   description=src.description, taxable_value=taxable, cgst=cgst, sgst=sgst,
                                   igst=igst, total=amount))
        for key, value in (("taxable_value", taxable), ("cgst", cgst), ("sgst", sgst), ("igst", igst)):
            sums[key] += value
    note.taxable_value, note.cgst, note.sgst, note.igst = sums["taxable_value"], sums["cgst"], sums["sgst"], sums["igst"]
    refunded = min(total, refundable)
    method = payment_method or invoice.payment_method
    # HMS-R044: money paid online goes back to its payment, and so to its account
    online = method == GATEWAY_REFUND_METHOD
    parts = await payment_refunds.plan_refunds(session, invoice, refunded) if online else [(None, refunded)]
    counter_account = await account_for(session, tenant_schema_var.get(), invoice)
    automatic = online and await payment_refunds.is_automatic(session)
    for payment, amount in parts:
        refund = Refund(id=uuid.uuid4(), invoice_id=invoice.id, amount=amount, reason=note.reason,
                        credit_note_id=note.id, refunded_at=datetime.now(timezone.utc), payment_method=method,
                        shift_id=shift.id if shift is not None else None, refunded_by=_uid(current_user),
                        status="completed", payment_id=payment.id if payment else None,
                        account=(payment.account or HOSPITAL) if payment else counter_account)
        session.add(refund)
        if automatic and payment is not None:
            payment_refunds.send(session, refund)
    invoice.refunded_amount = d(invoice.refunded_amount) + refunded
    invoice.refund_due = max(d(invoice.refund_due) - refunded, ZERO)
    if invoice.refunded_amount >= d(invoice.paid_amount):
        invoice.status = "refunded"
    await session.flush()
    if closing:
        await follow_bill(session, invoice, current_user)   # nothing is left to pay
    return note


__all__ = [
    "ApprovalRequired", "BillingControlError", "Conflict", "Limit", "apply_discount", "check_inline_discount",
    "RefundChannel", "credited_by_line", "decide", "discount_limit", "issue_credit_note", "refund_channel", "mark_cancelled", "request_cancellation",
    "request_discount", "resolve_amount",
]
