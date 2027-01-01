"""A-33 (HMS-R053): the books of a day for Tally, as an XML file that Tally imports.

Four vouchers a day at most, with totals only: no patient goes to Tally.

* ``billed``: patients owe what was billed; income by kind and GST. Dated by the bill's day, like the revenue report.
* ``credited``: credit notes and returns at the counter, the other way round.
* ``received``: money by way of payment, off what patients owe. Money paid while booking is in it on the day it was paid.
* ``refunded``: money given back.

Every voucher has an id made from the hospital, the day and its kind (``REMOTEID``), so importing a day again changes the
voucher in Tally and adds none. A bill of an earlier day can still change (a charge added, a bill cancelled): the days that
changed after they were handed over go into the next file again. Names of ledgers and voucher types are the hospital's own.
"""
from __future__ import annotations

import uuid
import xml.etree.ElementTree as ET
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Any

from fastapi import HTTPException
from sqlalchemy import func, literal_column, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.engine import tenant_schema_var
from app.models.tenant.prepayment import AppointmentPrepayment as Prepayment
from app.models.tenant.invoice import INVOICE_LINE_SOURCES, CreditNote, CreditNoteLine, Invoice, InvoiceLine, Payment, Refund
from app.models.tenant.pharmacy_retail_sale import PharmacyRetailInvoice, PharmacyRetailPayment, PharmacyRetailReturn
from app.models.tenant.tally import TallyDay
from app.services import hospital_settings
from app.services.audit_service import record_audit
from app.services.doctor_availability_service import tenant_timezone
from app.services.hospital_day import hospital_today
from app.services.invoice_lines import ZERO, d, q
from app.services.mis_reports import day_window

MAX_DAYS = 62           # in one file
LOOK_BACK = 400         # days handed over earlier that are checked for changes
NAMESPACE = uuid.UUID("5b0c0b1e-6c0e-5d6b-9a53-6c1f3a53a033")
# kind: (usual voucher type, end of its number, narration)
VOUCHERS = {"billed": ("Journal", "B", "Bills of the day"), "credited": ("Journal", "C", "Credit notes and returns of the day"),
            "received": ("Receipt", "R", "Money received on the day"), "refunded": ("Payment", "P", "Money given back on the day")}
LEDGERS = {
    "patients": "OPD Patients",
    "income_consultation": "Consultation Income", "income_lab": "Laboratory Income", "income_procedure": "Procedure Income",
    "income_package": "Health Check-up Income", "income_card": "Health Card Income", "income_pharmacy": "Pharmacy Sales",
    "income_counter": "Pharmacy Counter Sales", "income_other": "Other OPD Income",
    "cgst": "Output CGST", "sgst": "Output SGST", "igst": "Output IGST",
    "money_cash": "Cash", "money_upi": "UPI Collections", "money_card": "Card Collections", "money_online": "Razorpay",
    "money_online_pharmacy": "Razorpay Pharmacy", "money_online_lab": "Razorpay Laboratory", "money_other": "Other Collections",
}
assert {f"income_{s}" for s in INVOICE_LINE_SOURCES} <= set(LEDGERS)
Books = dict[str, dict[str, Decimal]]       # {voucher: {ledger key: amount, debit positive}}


def _money_key(method: str | None, account: str | None = None) -> str:
    method = (method or "").lower()
    if method == "razorpay":
        return f"money_online_{account}" if account in ("pharmacy", "lab") else "money_online"
    return f"money_{method}" if method in ("cash", "upi", "card") else "money_other"


async def books(session: AsyncSession, first: date, last: date) -> dict[date, Books]:
    """What each of these days brought. Days without money or bills are left out."""
    _, zone = await tenant_timezone(session, tenant_schema_var.get())
    start, end = day_window(zone, first, last)
    found: dict[date, Books] = defaultdict(lambda: defaultdict(lambda: defaultdict(lambda: ZERO)))

    here = literal_column(f"'{zone.key}'")     # the name of a zone that exists, written out so that GROUP BY sees the same expression

    def on(column):
        return func.date(func.timezone(here, column))

    async def rows(statement, column, *groups):
        return (await session.execute(statement.where(column >= start, column < end).group_by(on(column), *groups))).all()

    def post(day, voucher, key, amount, against="patients"):
        """Debit ``against`` for what ``key`` is credited with (a negative amount: the other way round)."""
        found[day][voucher][key] -= d(amount)
        found[day][voucher][against] += d(amount)

    taxes = ("cgst", "sgst", "igst")
    for voucher, line, head, sign in (("billed", InvoiceLine, Invoice, 1), ("credited", CreditNoteLine, CreditNote, -1)):
        sums = [func.sum(getattr(line, name)) for name in ("taxable_value", *taxes)]
        statement = select(on(head.created_at), InvoiceLine.source, *sums)
        if line is InvoiceLine:
            statement = statement.join(Invoice, Invoice.id == InvoiceLine.invoice_id).where(Invoice.status != "cancelled")
        else:
            statement = statement.select_from(CreditNoteLine).join(CreditNote, CreditNote.id == CreditNoteLine.credit_note_id).join(
                InvoiceLine, InvoiceLine.id == CreditNoteLine.invoice_line_id)
        for day, source, *amounts in await rows(statement, head.created_at, InvoiceLine.source):
            for key, amount in zip((f"income_{source}", *taxes), amounts):
                post(day, voucher, key, sign * d(amount))

    def counter(day, voucher, total, tax):      # the counter keeps the tax as one sum: half central, half state
        half = q(d(tax) / 2)
        for key, amount in (("income_counter", d(total) - d(tax)), ("cgst", half), ("sgst", d(tax) - half)):
            post(day, voucher, key, amount)

    sale = PharmacyRetailInvoice
    for day, total, tax in await rows(select(on(sale.created_at), func.sum(sale.total), func.sum(sale.tax)), sale.created_at):
        counter(day, "billed", total, tax)
    back = PharmacyRetailReturn
    share = func.round(back.refund_amount * sale.tax / func.nullif(sale.total, 0), 2)      # of the tax of that sale
    for day, total, tax in await rows(select(on(back.processed_at), func.sum(back.refund_amount), func.coalesce(func.sum(share), 0))
                                      .join(sale, sale.id == back.invoice_id), back.processed_at):
        counter(day, "credited", -d(total), -d(tax))
        post(day, "refunded", "money_cash", total)

    paid, returned = Payment, Refund
    for day, method, account, amount in await rows(select(on(paid.paid_at), paid.payment_method, paid.account, func.sum(paid.amount)).where(
            paid.status == "captured"), paid.paid_at, paid.payment_method, paid.account):
        post(day, "received", _money_key(method, account), -d(amount))
    for day, method, account, amount in await rows(select(on(returned.refunded_at), returned.payment_method, returned.account, func.sum(returned.amount))
                                                   .where(returned.status == "completed"), returned.refunded_at, returned.payment_method, returned.account):
        post(day, "refunded", _money_key(method, account), amount)
    retail = PharmacyRetailPayment
    for day, method, amount in await rows(select(on(retail.paid_at), retail.payment_method, func.sum(retail.amount)), retail.paid_at, retail.payment_method):
        post(day, "received", _money_key(method, "pharmacy"), -d(amount))
    rest = Prepayment.amount - Prepayment.used_amount       # HMS-R047: paid while booking and on no bill
    for day, method, account, amount in await rows(select(on(Prepayment.paid_at), Prepayment.payment_method, Prepayment.account, func.sum(rest)),
                                                   Prepayment.paid_at, Prepayment.payment_method, Prepayment.account):
        post(day, "received", _money_key(method or "razorpay", account), -d(amount))
    for day, account, amount in await rows(select(on(Prepayment.returned_at), Prepayment.account, func.sum(rest)).where(Prepayment.status == "returned"),
                                           Prepayment.returned_at, Prepayment.account):
        post(day, "refunded", _money_key("razorpay", account), amount)
    return {day: plain for day, vouchers in sorted(found.items()) if (plain := _plain(vouchers))}


def _plain(vouchers: dict) -> Books:
    kept = {kind: {k: q(a) for k, a in sorted(lines.items()) if q(a) != 0} for kind, lines in vouchers.items()}
    return {kind: kept[kind] for kind in VOUCHERS if kept.get(kind)}


def _read(amounts: dict) -> Books:
    return {kind: {k: d(a) for k, a in lines.items()} for kind, lines in amounts.items()}


# ── names ────────────────────────────────────────────────────────────────────

async def names(session: AsyncSession) -> dict[str, dict[str, str]]:
    saved = await hospital_settings.get_setting(session, hospital_settings.TALLY_NAMES) or {}
    return {"ledgers": {k: saved.get("ledgers", {}).get(k, v) for k, v in LEDGERS.items()},
            "voucher_types": {k: saved.get("voucher_types", {}).get(k, v[0]) for k, v in VOUCHERS.items()}}


async def save_names(session: AsyncSession, new: dict[str, dict[str, str]], current_user: dict) -> None:
    if set(new["ledgers"]) != set(LEDGERS) or set(new["voucher_types"]) != set(VOUCHERS):
        raise HTTPException(status_code=422, detail="Every ledger and voucher type needs a name")
    old = await names(session)
    await hospital_settings.set_setting(session, hospital_settings.TALLY_NAMES, new, updated_by=uuid.UUID(str(current_user["sub"])))
    record_audit(session, current_user=current_user, action="UPDATE", resource_type="tally_names", resource_id=None, old_value=old, new_value=new)


# ── the file ─────────────────────────────────────────────────────────────────

async def overview(session: AsyncSession) -> dict[str, Any]:
    """What was handed over, which of these days changed since, and the days that wait."""
    today = await hospital_today(session)
    handed = {row.day: row for row in await session.scalars(select(TallyDay).where(TallyDay.day >= today - timedelta(days=LOOK_BACK)))}
    last = max(handed, default=None)
    now = await books(session, min(handed), last) if handed else {}
    return {"last_day": last, "last_made_at": handed[last].made_at if last else None, "yesterday": today - timedelta(days=1),
            "changed": sorted(day for day, row in handed.items() if now.get(day, {}) != _read(row.amounts))}


async def make(session: AsyncSession, first: date, last: date, current_user: dict) -> bytes:
    """The file of these days and of the earlier ones that changed since they were handed over."""
    if last < first or (last - first).days >= MAX_DAYS:
        raise HTTPException(status_code=422, detail=f"Choose 1 to {MAX_DAYS} days")
    if last >= await hospital_today(session):
        raise HTTPException(status_code=409, detail="A day can be handed over once it is over")
    await session.execute(select(func.pg_advisory_xact_lock(func.hashtext(f"tally:{tenant_schema_var.get()}"))))
    changed = [day for day in (await overview(session))["changed"] if not first <= day <= last]
    asked = [first + timedelta(days=n) for n in range((last - first).days + 1)]
    days = sorted({*changed, *asked})
    now = await books(session, days[0], days[-1])
    before = {row.day: _read(row.amounts) for row in await session.scalars(select(TallyDay).where(TallyDay.day.in_(days)))}
    content = render(tenant_schema_var.get(), {day: (now.get(day, {}), before.get(day, {})) for day in days}, await names(session))
    stamp, actor = datetime.now(timezone.utc), uuid.UUID(str(current_user["sub"]))
    rows = [{"day": day, "amounts": {k: {key: str(a) for key, a in v.items()} for k, v in now.get(day, {}).items()}, "made_at": stamp, "made_by": actor} for day in days]
    statement = insert(TallyDay).values(rows)
    await session.execute(statement.on_conflict_do_update(index_elements=["day"], set_={n: statement.excluded[n] for n in ("amounts", "made_at", "made_by")}))
    record_audit(session, current_user=current_user, action="EXPORT", resource_type="tally_file", resource_id=None,
                 new_value={"from": str(first), "to": str(last), "changed_days": [str(day) for day in changed]})
    return content


def render(schema: str, days: dict[date, tuple[Books, Books]], called: dict[str, dict[str, str]]) -> bytes:
    """``days``: {day: (books, books handed over before)}. A voucher that is empty now is deleted in Tally."""
    envelope = ET.Element("ENVELOPE")
    ET.SubElement(ET.SubElement(envelope, "HEADER"), "TALLYREQUEST").text = "Import Data"
    data = ET.SubElement(ET.SubElement(envelope, "BODY"), "IMPORTDATA")
    ET.SubElement(ET.SubElement(data, "REQUESTDESC"), "REPORTNAME").text = "Vouchers"
    messages = ET.SubElement(data, "REQUESTDATA")
    for day, (now, before) in days.items():
        for kind, (_, letter, narration) in VOUCHERS.items():
            lines = now.get(kind)
            if not lines and not before.get(kind):
                continue
            key, voucher_type = str(uuid.uuid5(NAMESPACE, f"{schema}:{day}:{kind}")), called["voucher_types"][kind]
            voucher = ET.SubElement(ET.SubElement(messages, "TALLYMESSAGE"), "VOUCHER",
                                    {"REMOTEID": key, "VCHTYPE": voucher_type, "ACTION": "Create" if lines else "Delete"})
            for tag, text in (("DATE", f"{day:%Y%m%d}"), ("EFFECTIVEDATE", f"{day:%Y%m%d}"), ("GUID", key), ("VOUCHERTYPENAME", voucher_type),
                              ("VOUCHERNUMBER", f"HMS-{day:%Y%m%d}-{letter}"), ("PERSISTEDVIEW", "Accounting Voucher View"), ("ISINVOICE", "No"),
                              ("NARRATION", f"{narration}, from HMS")):
                ET.SubElement(voucher, tag).text = text
            # two keys can be the same ledger in Tally
            total: dict[str, Decimal] = defaultdict(lambda: ZERO)
            for ledger, amount in (lines or {}).items():
                total[called["ledgers"][ledger]] += amount
            for ledger, amount in sorted(total.items(), key=lambda entry: (entry[1] < 0, entry[0])):     # debits first
                if amount == 0:
                    continue
                entry = ET.SubElement(voucher, "ALLLEDGERENTRIES.LIST")
                for tag, text in (("LEDGERNAME", ledger), ("ISDEEMEDPOSITIVE", "Yes" if amount > 0 else "No"), ("AMOUNT", str(-amount))):
                    ET.SubElement(entry, tag).text = text
    return ET.tostring(envelope, encoding="utf-8", xml_declaration=True)
