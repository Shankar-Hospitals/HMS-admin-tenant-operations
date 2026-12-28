"""HMS-R005: the queue page gets the bills of all its patients in one call."""
import uuid
from decimal import Decimal

from app.api.v1.billing import get_invoice_by_visit, list_queue_bills
from tests.test_billing_carryovers_a50 import _bill, _call, _no_gateway, _open, _pay, _user, tenant  # noqa: F401
from tests.test_facilities_a06 import _alembic, _exec, _fetch, _run

D = Decimal


def _bills(tenant):  # noqa: F811
    rows = _call(tenant, lambda s: list_queue_bills(session=s, _=_user(tenant, "receptionist")))
    assert len({r.visit_id for r in rows}) == len(rows)      # one bill per visit
    return {r.id: r for r in rows}


def _visit_of(tenant, invoice_id):  # noqa: F811
    [row] = _run(_fetch(tenant[0], "SELECT visit_id FROM invoices WHERE id = :i", i=invoice_id))
    return row["visit_id"]


def test_each_visit_of_the_day_has_its_current_bill(tenant):  # noqa: F811
    cashier = _user(tenant)
    _open(tenant, cashier)
    paid, waiting, yesterday = _bill(tenant, 500), _bill(tenant, 300), _bill(tenant, 200)
    _pay(tenant, paid, cashier)
    _run(_exec(tenant[0], "UPDATE queue_tokens SET issued_at = now() - interval '25 hours' WHERE visit_id = :v", v=_visit_of(tenant, yesterday)))
    # A later pharmacy bill and an earlier cancelled one never hide the visit's own bill.
    for source, status, age in (("pharmacy_dispense", "paid", "-1 hour"), ("visit", "cancelled", "1 hour")):
        _run(_exec(tenant[0], "INSERT INTO invoices (id, visit_id, uhid, subtotal, discount, tax, total, paid_amount, status, source, created_at, updated_at)"
                              f" SELECT :i, visit_id, uhid, 9, 0, 0, 9, 0, :st, :so, now() - interval '{age}', now() FROM invoices WHERE id = :w",
                   i=uuid.uuid4(), w=waiting, st=status, so=source))
    bills = _bills(tenant)
    assert (bills[paid].status, bills[paid].total) == ("paid", D("500.00"))
    assert (bills[waiting].status, bills[waiting].total) == ("draft", D("300.00"))
    assert yesterday not in bills
    for bill in bills.values():      # the same bill as the one-visit call
        assert _call(tenant, lambda s, v=bill.visit_id: get_invoice_by_visit(v, session=s, _=cashier)).id == bill.id


def test_migration_0132_adds_the_index_and_is_reversible(tenant):  # noqa: F811
    def index():
        return len(_run(_fetch(tenant[0], "SELECT 1 FROM pg_indexes WHERE schemaname = :s AND indexname = 'ix_queue_tokens_issued_at'", s=tenant[0])))
    assert index() == 1
    _alembic(tenant[0], "downgrade", "0131")
    assert index() == 0
    _alembic(tenant[0], "upgrade", "head")
    assert index() == 1
