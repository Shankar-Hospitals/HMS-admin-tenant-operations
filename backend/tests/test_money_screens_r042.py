"""HMS-R042: what the money screens rely on. Split payment, closing a part-paid bill, no double payment or refund, refunds
that wait on the billing home, and a day-end report that agrees."""
import asyncio
import uuid
from decimal import Decimal as D

import pytest
from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.api.v1.billing import (
    cancel_invoice, create_credit_note, get_visit_statement, list_approval_requests, pay_invoice, refund_invoice,
    request_invoice_discount,
)
from app.api.v1.cash_shifts import my_current_shift
from app.schemas.invoice import CreditNoteCreate, DiscountRequestCreate, InvoicePayment, RefundCreate
from tests.test_billing_carryovers_a50 import _bill, _call, _no_gateway, _open, _user, tenant  # noqa: F401
from tests.test_billing_home_r009 import _day_end, _list
from tests.test_facilities_a06 import _alembic, _columns, _drop, _engine, _fetch, _register, _run
from tests.test_token_desk_r011_r012 import _bills, _dept, _doc, _edit, _issue, _refused


def _pay(tenant, bill, user, method="cash", **kw):  # noqa: F811
    return _call(tenant, lambda s: pay_invoice(bill, InvoicePayment(payment_method=method, **kw), session=s, current_user=user))


def _credit(tenant, bill, user, **kw):  # noqa: F811
    return _call(tenant, lambda s: create_credit_note(bill, CreditNoteCreate(reason="not needed", **kw), session=s, current_user=user))


def _row(tenant, bill):  # noqa: F811
    [row] = _run(_fetch(tenant[0], "SELECT * FROM invoices WHERE id = :i", i=bill))
    return row


def _lines(tenant, bill):  # noqa: F811
    return _run(_fetch(tenant[0], "SELECT id, total FROM invoice_lines WHERE invoice_id = :i ORDER BY line_no", i=bill))


def _count(tenant, table, bill):  # noqa: F811
    return _run(_fetch(tenant[0], f"SELECT count(*) AS n, coalesce(sum({'amount' if table != 'credit_notes' else 'total'}), 0) AS s"
                                  f" FROM {table} WHERE invoice_id = :i", i=bill))[0]


def test_split_payment_refund_and_the_day_end_agree(tenant):  # noqa: F811
    cashier = _user(tenant)
    shift = _open(tenant, cashier)
    bill = _bill(tenant, 500)
    part = _pay(tenant, bill, cashier, amount=200, expected_paid=D("0"))
    assert (part.status, part.balance) == ("partially_paid", D("300.00"))
    assert _pay(tenant, bill, cashier, "upi", amount=300, expected_paid=D("200")).status == "paid"
    [line] = _lines(tenant, bill)
    note = _credit(tenant, bill, cashier, refund_method="cash", expected_refunded=D("0"),
                   lines=[{"invoice_line_id": line["id"], "amount": D("50")}])
    assert (note["refund_amount"], note["refund_method"]) == (D("50.00"), "cash")

    now = _call(tenant, lambda s: my_current_shift(session=s, current_user=cashier))
    assert now["collections"] == {"cash": "200.00", "upi": "300.00"} and now["refunds"] == {"cash": "50.00"}
    report = next(r for r in _day_end(tenant)["shifts"] if r["id"] == shift["id"])
    assert (report["collections"], report["refunds"]) == (now["collections"], now["refunds"])
    statement = _call(tenant, lambda s: get_visit_statement(part.visit_id, session=s, _=cashier))
    assert (statement["paid_amount"], statement["refunded_amount"], statement["balance"]) == (D("500.00"), D("50.00"), D("0.00"))


def test_the_same_payment_or_refund_sent_twice_counts_once(tenant):  # noqa: F811
    cashier = _user(tenant)
    _open(tenant, cashier)
    bill = _bill(tenant, 500)
    _pay(tenant, bill, cashier, amount=100, expected_paid=D("0"))
    assert "since you opened it" in _refused(lambda: _pay(tenant, bill, cashier, amount=100, expected_paid=D("0")), 409)
    _pay(tenant, bill, cashier, amount=400, expected_paid=D("100"))
    [line] = _lines(tenant, bill)
    part = {"lines": [{"invoice_line_id": line["id"], "amount": D("100")}], "expected_refunded": D("0")}
    _credit(tenant, bill, cashier, **part)
    _refused(lambda: _credit(tenant, bill, cashier, **part), 409)
    _refused(lambda: _call(tenant, lambda s: refund_invoice(bill, RefundCreate(reason="again", expected_refunded=D("0")),
                                                            session=s, _=cashier)), 409)
    assert _count(tenant, "payments", bill) == {"n": 2, "s": D("500.00")}
    assert _count(tenant, "refunds", bill) == {"n": 1, "s": D("100.00")}


@pytest.mark.parametrize("what", ("payment", "refund"))
def test_two_at_the_same_moment_count_once(tenant, what):  # noqa: F811
    cashier = _user(tenant)
    _open(tenant, cashier)
    bill = _bill(tenant, 500)
    if what == "refund":
        _pay(tenant, bill, cashier)
    [line] = _lines(tenant, bill)

    async def go():
        engine = _engine(tenant[0])
        maker = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)

        async def one():
            async with maker() as s:
                try:
                    if what == "payment":
                        await pay_invoice(bill, InvoicePayment(payment_method="cash", amount=100, expected_paid=D("0")),
                                          session=s, current_user=dict(cashier))
                    else:
                        await create_credit_note(bill, CreditNoteCreate(
                            reason="not needed", expected_refunded=D("0"),
                            lines=[{"invoice_line_id": line["id"], "amount": D("100")}]), session=s, current_user=dict(cashier))
                    return "done"
                except HTTPException as exc:
                    return str(exc.status_code)
        try:
            return await asyncio.gather(one(), one())
        finally:
            await engine.dispose()

    assert sorted(_run(go())) == ["409", "done"]
    assert _count(tenant, "payments" if what == "payment" else "refunds", bill) == {"n": 1, "s": D("100.00")}


def test_a_part_paid_bill_is_closed_by_returning_what_was_paid(tenant):  # noqa: F811
    cashier = _user(tenant)
    _open(tenant, cashier)
    bill = _bill(tenant, 500)
    _refused(lambda: _credit(tenant, bill, cashier), 409)       # nothing was paid: cancel it instead
    _pay(tenant, bill, cashier, amount=120)
    _refused(lambda: _call(tenant, lambda s: cancel_invoice(bill, RefundCreate(reason="patient left"), session=s,
                                                            current_user=_user(tenant, "hospital_admin"))), 409)
    [line] = _lines(tenant, bill)
    _refused(lambda: _credit(tenant, bill, cashier, lines=[{"invoice_line_id": line["id"], "amount": D("20")}]), 409)
    note = _credit(tenant, bill, cashier)
    assert (note["total"], note["refund_amount"]) == (D("500.00"), D("120.00"))     # the whole charge is taken back
    row = _row(tenant, bill)
    assert (row["status"], row["refunded_amount"]) == ("refunded", D("120.00"))
    _refused(lambda: _pay(tenant, bill, cashier), 400)
    _refused(lambda: _credit(tenant, bill, cashier), 409)


def test_a_part_paid_bill_can_also_be_returned_in_full_through_refund(tenant):  # noqa: F811
    cashier = _user(tenant)
    _open(tenant, cashier)
    bill = _bill(tenant, 500)
    _refused(lambda: _call(tenant, lambda s: refund_invoice(bill, RefundCreate(reason="none"), session=s, _=cashier)), 400)
    _pay(tenant, bill, cashier, amount=120)
    _call(tenant, lambda s: refund_invoice(bill, RefundCreate(reason="patient left"), session=s, _=cashier))
    assert _count(tenant, "refunds", bill)["s"] == D("120.00") and _row(tenant, bill)["status"] == "refunded"


def test_money_owed_to_the_patient_waits_on_the_billing_home(tenant):  # noqa: F811
    cashier, dept = _user(tenant), _dept(tenant)
    _open(tenant, cashier)
    token = _issue(tenant, _doc(tenant, 500, dept), dept=dept)
    [bill] = _bills(tenant, token)
    _pay(tenant, bill["id"], cashier)
    assert _edit(tenant, token, doctor_id=_doc(tenant, 300, dept)).refund_due == D("200.00")

    def waiting():
        return {r.id: r.refund_due for r in _list(tenant, state="to_refund")}
    assert waiting()[bill["id"]] == D("200.00")
    [line] = _lines(tenant, bill["id"])
    _credit(tenant, bill["id"], cashier, lines=[{"invoice_line_id": line["id"], "amount": D("150")}])
    assert waiting()[bill["id"]] == D("50.00")
    _credit(tenant, bill["id"], cashier, lines=[{"invoice_line_id": line["id"], "amount": D("50")}])
    assert bill["id"] not in waiting() and _row(tenant, bill["id"])["status"] == "paid"


def test_an_approver_sees_whose_bill_a_request_is_about(tenant):  # noqa: F811
    officer = _user(tenant)
    bill = _bill(tenant, 500)
    _call(tenant, lambda s: request_invoice_discount(bill, DiscountRequestCreate(percent=D("10"), reason="staff family"),
                                                     session=s, current_user=officer))
    [item] = _call(tenant, lambda s: list_approval_requests(status_filter="PENDING", invoice_id=bill, session=s, _=officer))
    assert (item.kind, item.amount, item.bill_total, item.patient_name) == ("DISCOUNT", D("50.00"), D("500.00"), "Test Refund")
    assert item.visit_id == _row(tenant, bill)["visit_id"] and item.uhid.startswith("RF-")


def test_migration_is_reversible():
    schema = f"r042_{uuid.uuid4().hex[:8]}"
    _run(_register(schema))
    try:
        for step, there in ((("upgrade", "head"), True), (("downgrade", "0142"), False), (("upgrade", "head"), True)):
            _alembic(schema, *step)
            assert ("refund_due" in _run(_columns(schema, "invoices"))) is there
    finally:
        _run(_drop(schema))
