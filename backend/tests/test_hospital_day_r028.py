"""HMS-R028: "today" is the hospital's day, and the dashboard counts what the lists and the MIS reports show."""
import re
import uuid
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from fastapi import HTTPException

from app.api.v1.admin import get_admin_stats
from app.api.v1.queue import list_queue, queue_summary
from app.api.v1.requisitions import create_requisition
from app.db.engine import tenant_schema_var
from app.schemas.goods_receipt import GoodsReceiptCreate
from app.schemas.purchase_order import PurchaseOrderCreate
from app.schemas.requisition import RequisitionCreate
from app.services import hospital_day, mis_reports, worklist
from app.services.inventory_service import get_fefo_batches_for_medicine
from tests.test_billing_carryovers_a50 import _bill, _call, _no_gateway, _open, _pay, _user, tenant  # noqa: F401
from tests.test_facilities_a06 import _exec, _fetch, _run

IST = ZoneInfo("Asia/Kolkata")


def ist(text: str) -> datetime:
    return datetime.fromisoformat(text).replace(tzinfo=IST).astimezone(timezone.utc)


@pytest.fixture
def clock(monkeypatch):
    def at(text):
        monkeypatch.setattr(hospital_day, "_now", lambda: ist(text))
    return at


@pytest.mark.parametrize("moment, day", [
    ("2026-12-31 23:59", date(2026, 12, 31)), ("2027-01-01 00:01", date(2027, 1, 1)),
    ("2027-01-01 05:29", date(2027, 1, 1)), ("2027-01-01 05:31", date(2027, 1, 1))])
def test_the_day_changes_at_midnight_in_the_hospital(tenant, clock, moment, day):  # noqa: F811
    clock(moment)
    assert _call(tenant, hospital_day.hospital_today) == day
    start = ist(f"{day} 00:00")
    assert _call(tenant, hospital_day.today_window) == (start, start + timedelta(days=1))
    assert _call(tenant, worklist.today_start) == start


def test_another_time_zone_has_its_own_day(tenant, clock):  # noqa: F811
    _run(_exec("public", "UPDATE public.tenants SET timezone = 'Asia/Dubai' WHERE schema_name = :s", s=tenant[0]))
    clock("2027-01-01 01:00")                              # 23:30 on 31 December in Dubai
    token = tenant_schema_var.set(tenant[0])               # as the request's own tenant check does
    try:
        assert _call(tenant, hospital_day.hospital_today) == date(2026, 12, 31)
    finally:
        tenant_schema_var.reset(token)
        _run(_exec("public", "UPDATE public.tenants SET timezone = 'Asia/Kolkata' WHERE schema_name = :s", s=tenant[0]))


def test_no_code_asks_the_server_for_the_date():
    app = Path(hospital_day.__file__).resolve().parents[1]
    wrong = re.compile(r"\bdate\.today\(\)|now\(timezone\.utc\)\.date\(\)|utcnow\(\)\.date\(\)")
    found = [f"{p.relative_to(app)}:{n}" for p in app.rglob("*.py") for n, line in enumerate(p.read_text().splitlines(), 1) if wrong.search(line)]
    assert found == []


# ── The queue page ────────────────────────────────────────────────────────────

def _visit_at(tenant, moment, status="WAITING_FOR_NURSE"):  # noqa: F811
    """A patient who came at ``moment``: visit and token."""
    invoice = _bill(tenant, 100)
    [row] = _run(_fetch(tenant[0], "SELECT visit_id FROM invoices WHERE id = :i", i=invoice))
    v = row["visit_id"]
    _run(_exec(tenant[0], "UPDATE visits SET registered_at = :t, created_at = :t, nurse_queue_at = :t, status = :s WHERE id = :v", t=ist(moment), s=status, v=v))
    _run(_exec(tenant[0], "UPDATE queue_tokens SET issued_at = :t WHERE visit_id = :v", t=ist(moment), v=v))
    return v, invoice


def _queue(tenant):  # noqa: F811
    tokens = _call(tenant, lambda s: list_queue(None, None, None, session=s, _=_user(tenant, "receptionist")))
    summary = _call(tenant, lambda s: queue_summary(session=s, _=_user(tenant, "receptionist")))
    return {t.visit_id for t in tokens}, summary.waiting_for_nurse.waiting_count


def test_the_queue_and_its_summary_show_the_same_day(tenant, clock):  # noqa: F811
    late, _ = _visit_at(tenant, "2026-12-31 23:50")
    early, _ = _visit_at(tenant, "2027-01-01 00:01")
    clock("2026-12-31 23:55")
    assert late in _queue(tenant)[0]
    for moment in ("2027-01-01 00:02", "2027-01-01 05:29", "2027-01-01 09:00"):
        clock(moment)
        assert _queue(tenant) == ({early}, 1), moment


# ── The admin dashboard ───────────────────────────────────────────────────────

def _stats(tenant, role="hospital_admin"):  # noqa: F811
    return _call(tenant, lambda s: get_admin_stats(session=s, current_user=_user(tenant, role)))


def test_visits_appointments_and_departments(tenant, clock):  # noqa: F811
    schema = tenant[0]
    _visit_at(tenant, "2027-01-09 23:59", "CLOSED")
    _visit_at(tenant, "2027-01-10 00:01", "CLOSED")
    waiting, _ = _visit_at(tenant, "2027-01-10 05:29")
    _visit_at(tenant, "2027-01-10 05:00", "CANCELLED")
    [who] = _run(_fetch(schema, "SELECT patient_id, doctor_id FROM visits WHERE id = :v", v=waiting))
    for moment, status in (("2027-01-10 00:00", "completed"), ("2027-01-10 23:45", "scheduled"), ("2027-01-10 10:00", "cancelled"),
                           ("2027-01-10 11:00", "held"), ("2027-01-11 09:00", "scheduled"), ("2027-01-09 23:45", "completed")):
        _run(_exec(schema, "INSERT INTO appointments (id, facility_id, patient_id, uhid, doctor_id, slot_time, status, type, appt_type, channel, hold_expires_at)"
                           " VALUES (gen_random_uuid(), :f, :p, 'U', :d, :t, :s, 'scheduled', 'opd', 'desk', :h)", f=tenant[1], p=who["patient_id"], d=who["doctor_id"],
                   t=ist(moment), s=status, h=ist(moment) if status == "held" else None))
    clock("2027-01-10 05:29")
    stats = _stats(tenant)
    assert (stats.visits_today, stats.visits_completed_today, stats.visits_in_progress_today) == (2, 1, 1)
    assert (stats.appointments_today, stats.appointments_completed_today, stats.appointments_cancelled_today) == (3, 1, 1)
    census = _call(tenant, lambda s: mis_reports.opd_census(s, start=ist("2027-01-10 00:00"), end=ist("2027-01-11 00:00")))
    assert census["total"] == stats.visits_today


def test_money_is_what_was_taken_today_as_in_the_collections_report(tenant, clock):  # noqa: F811
    desk = _user(tenant)
    _open(tenant, desk)
    yesterday, today = _bill(tenant, 300), _bill(tenant, 200)
    for invoice, amount, moment in ((yesterday, 300, "2027-01-01 00:10"), (today, 50, "2027-01-01 05:20")):
        _pay(tenant, invoice, desk, amount=Decimal(amount))
        _run(_exec(tenant[0], "UPDATE payments SET paid_at = :t WHERE invoice_id = :i", t=ist(moment), i=invoice))
    _run(_exec(tenant[0], "UPDATE invoices SET created_at = :t WHERE id = :i", t=ist("2026-12-31 18:00"), i=yesterday))
    clock("2027-01-01 05:29")
    stats = _stats(tenant)
    assert (stats.revenue_today, stats.revenue_total, stats.invoices_paid_today) == (350.0, 350.0, 1)      # part payments count, by the day they came
    report = _call(tenant, lambda s: mis_reports.collections(s, start=ist("2027-01-01 00:00"), end=ist("2027-01-02 00:00")))
    assert float(report["net"]) == stats.revenue_today
    clock("2026-12-31 23:59")
    assert _stats(tenant).revenue_today == 0
    assert _stats(tenant, "operations_manager").revenue_today is None


def test_lab_and_pharmacy_use_the_states_of_their_pages(tenant):  # noqa: F811
    visit, _ = _visit_at(tenant, "2027-01-01 10:00")
    for status in ("ordered", "processing", "result_ready", "verified", "completed", "rejected", "cancelled"):
        _run(_exec(tenant[0], "INSERT INTO lab_orders (id, visit_id, uhid, status) VALUES (gen_random_uuid(), :v, 'U', :s)", v=visit, s=status))
    stats = _stats(tenant)
    assert (stats.lab_resulted, stats.lab_rejected, stats.lab_pending, stats.lab_total) == (3, 1, 2, 6)
    assert stats.pharmacy_pending == stats.pharmacy_total - stats.pharmacy_dispensed


# ── Dates that are checked or filled in ───────────────────────────────────────

def test_an_indent_for_today_is_accepted_after_midnight(tenant, clock):  # noqa: F811
    def raise_indent(day):
        payload = RequisitionCreate(from_location="opd", to_location="Pharmacy", need_by_date=day, items="Gauze")
        return _call(tenant, lambda s: create_requisition(payload, session=s, current_user={**_user(tenant, "nurse"), "full_name": "N"}))
    clock("2027-01-01 00:30")
    assert raise_indent(date(2027, 1, 1)).request_date == date(2027, 1, 1)
    with pytest.raises(HTTPException) as err:
        raise_indent(date(2026, 12, 31))
    assert err.value.status_code == 422


def test_order_and_receipt_dates_are_filled_in_by_the_server():
    order = PurchaseOrderCreate(supplier_id=uuid.uuid4(), items=[{
        "medicine_product_id": uuid.uuid4(), "ordered_quantity": 1, "unit_of_measure": "strip", "unit_purchase_price": 1}])
    assert order.po_date is None and GoodsReceiptCreate(purchase_order_id=uuid.uuid4()).received_date is None


def test_stock_expires_at_the_end_of_the_day_in_the_hospital(clock):
    asked = []

    class Session:
        async def execute(self, statement):
            asked.append(statement)
            raise LookupError                               # the statement is enough
    clock("2027-01-01 00:01")
    with pytest.raises(LookupError):
        _run(get_fefo_batches_for_medicine(Session(), tenant_id=uuid.uuid4(), facility_id=uuid.uuid4(),
                                           pharmacy_location_id=uuid.uuid4(), medicine_id=uuid.uuid4()))
    assert date(2027, 1, 1) in asked[-1].compile().params.values()
