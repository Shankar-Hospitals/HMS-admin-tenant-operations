"""HMS-R009: the billing home lists what is still to collect and finds any of today's patients."""
import uuid
from datetime import datetime
from decimal import Decimal as D
from zoneinfo import ZoneInfo

import pytest
from fastapi import Response

from app.api.v1.billing import billing_dues, billing_worklist_page
from app.api.v1.cash_shifts import day_end
from tests.test_billing_carryovers_a50 import _bill, _call, _no_gateway, _open, _pay, _user, tenant  # noqa: F401
from tests.test_facilities_a06 import _exec, _fetch, _run


def _list(tenant, **kw):  # noqa: F811
    args = {"state": "unpaid", "older": False, "q": None, "page": 1, "page_size": 100, "response": Response(), **kw}
    return _call(tenant, lambda s: billing_worklist_page(session=s, _=_user(tenant), facility_id=tenant[1], **args))


def _dues(tenant, facility=None):  # noqa: F811
    return _call(tenant, lambda s: billing_dues(session=s, _=_user(tenant), facility_id=facility or tenant[1]))


def _name(tenant, invoice_id, first, last, phone):  # noqa: F811
    _run(_exec(tenant[0], "UPDATE patients SET first_name = :f, last_name = :l, phone = :n WHERE id ="
                          " (SELECT v.patient_id FROM visits v JOIN invoices i ON i.visit_id = v.id WHERE i.id = :i)",
               f=first, l=last, n=phone, i=invoice_id))


def _day_end(tenant):  # noqa: F811
    admin = _user(tenant, "hospital_admin")
    today = datetime.now(ZoneInfo("Asia/Kolkata")).date()
    return _call(tenant, lambda s: day_end(day=today, facility_id=None, session=s, current_user=admin))


def test_dues_by_state_and_the_total_equals_the_day_end_report(tenant):  # noqa: F811
    # First in the file: it counts every bill of the hospital, which the tests share.
    cashier = _user(tenant)
    _open(tenant, cashier)
    unpaid, part, paid, old = (_bill(tenant, fee) for fee in (500, 300, 200, 150))
    _pay(tenant, part, cashier, amount=100)
    _pay(tenant, paid, cashier)
    _run(_exec(tenant[0], "UPDATE invoices SET created_at = now() - interval '3 days' WHERE id = :i", i=old))

    assert [r.id for r in _list(tenant)] == [unpaid]
    [row] = _list(tenant, state="part_paid")
    assert (row.id, row.total, row.paid_amount, row.balance) == (part, D("300.00"), D("100.00"), D("200.00"))
    assert [r.id for r in _list(tenant, state="paid")] == [paid]
    assert [r.id for r in _list(tenant, older=True)] == [old]

    dues = _dues(tenant)
    assert (dues.today_total, dues.today_count, dues.older_total, dues.older_count) == (D("700.00"), 2, D("150.00"), 1)
    report = _day_end(tenant)
    assert (report["dues_total"], report["dues_count"]) == (dues.today_total, dues.today_count)
    assert _dues(tenant, facility=uuid.uuid4()).today_count == 0

    response = Response()
    assert len(_list(tenant, page_size=1, response=response)) == 1 and response.headers["X-Total-Count"] == "1"


def test_a_search_finds_a_bill_by_every_detail_whatever_its_state(tenant):  # noqa: F811
    cashier = _user(tenant)
    _open(tenant, cashier)
    bill = _bill(tenant, 400)
    _name(tenant, bill, "Leela", "Searched", "9000000091")
    _pay(tenant, bill, cashier)
    [facts] = _run(_fetch(tenant[0], "SELECT i.receipt_number, p.uhid, t.token_no FROM invoices i JOIN visits v ON v.id = i.visit_id"
                                     " JOIN patients p ON p.id = v.patient_id JOIN queue_tokens t ON t.visit_id = v.id WHERE i.id = :i", i=bill))
    for q in ("leela sear", "90000 00091", facts["uhid"], facts["receipt_number"]):
        [row] = _list(tenant, q=q)
        assert (row.id, row.status, row.patient_name) == (bill, "paid", "Leela Searched"), q
    assert bill in [r.id for r in _list(tenant, q=str(facts["token_no"]))]
    assert _list(tenant, q="nobody at all") == []


def test_a_search_also_finds_todays_patient_without_a_bill(tenant):  # noqa: F811
    bill = _bill(tenant, 250)
    _name(tenant, bill, "Without", "Bill", "9000000092")
    [visit] = _run(_fetch(tenant[0], "SELECT visit_id AS id FROM invoices WHERE id = :i", i=bill))
    assert [r.status for r in _list(tenant, q="without bill")] == ["draft"]
    _run(_exec(tenant[0], "UPDATE invoices SET status = 'cancelled' WHERE id = :i", i=bill))
    rows = _list(tenant, q="without bill")
    assert [(r.status, r.id) for r in rows] == [("cancelled", bill), ("no_bill", visit["id"])]
    assert [r.status for r in _list(tenant, q="without bill", page=2)] == []


@pytest.mark.parametrize("path", ("worklist", "dues"))
def test_only_the_counter_roles_may_open_it(path):
    from app.api.v1.billing import router
    [route] = [r for r in router.routes if r.path.endswith(f"/{path}")]
    [guard] = [d.call for d in route.dependant.dependencies if "require_role" in getattr(d.call, "__qualname__", "")]
    import asyncio
    from fastapi import HTTPException
    for role in ("nurse", "doctor", "pharmacist", "operations_manager"):
        with pytest.raises(HTTPException) as exc:
            asyncio.run(guard(current_user={"role": role}))
        assert exc.value.status_code == 403
