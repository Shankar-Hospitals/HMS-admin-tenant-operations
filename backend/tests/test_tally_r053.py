"""A-33 (HMS-R053): the file for Tally."""
import uuid
import xml.etree.ElementTree as ET
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal as D

import pytest

from app.api.v1.tally import save_tally_names, tally_file, tally_names, tally_overview
from app.schemas.tally import TallyFileIn, TallyNames
from app.services import mis_reports, tally
from tests.test_billing_carryovers_a50 import _call, _no_gateway, _user, tenant  # noqa: F401
from tests.test_doctor_share_r053 import _money, _refund
from tests.test_facilities_a06 import _alembic, _columns, _drop, _exec, _fetch, _register, _run
from tests.test_packages_r053 import _bill_of, _doctor, _hospital  # noqa: F401
from tests.test_tariff_screens_r043 import _charge, _new, _today
from tests.test_token_desk_r011_r012 import _issue, _refused, _together


@pytest.fixture(autouse=True)
def _clean(tenant):  # noqa: F811
    for table in ("tally_days", "hospital_settings WHERE key = 'tally_names'"):
        _run(_exec(tenant[0], f"DELETE FROM {table}"))


_days = iter(date(2026, 3, 1) + timedelta(days=3 * n) for n in range(60))      # every test has days of its own


def _billed(t, day, fee=500):
    token = _issue(t, _doctor(t, fee)[0])
    bill = _bill_of(t, token)["id"]
    _run(_exec(t[0], "UPDATE invoices SET created_at = :a WHERE id = :i", a=datetime(day.year, day.month, day.day, 6, tzinfo=timezone.utc), i=bill))
    return token, bill


def _file(t, first, last=None):
    answer = _call(t, lambda s: tally_file(TallyFileIn(first=first, last=last or first), session=s, current_user=_user(t)))
    found = {}
    for voucher in ET.fromstring(answer.body).iter("VOUCHER"):
        entries = [(e.findtext("LEDGERNAME"), e.findtext("ISDEEMEDPOSITIVE"), D(e.findtext("AMOUNT"))) for e in voucher.iter("ALLLEDGERENTRIES.LIST")]
        assert sum(a for _, _, a in entries) == 0 and all((a < 0) == (side == "Yes") for _, side, a in entries)     # Tally: a debit is negative
        found[voucher.findtext("VOUCHERNUMBER")] = (voucher, {name: -a for name, _, a in entries})
    return found


def _number(day, letter):
    return f"HMS-{day:%Y%m%d}-{letter}"


def _overview(t):
    return _call(t, lambda s: tally_overview(session=s, _={}))


def test_a_day_has_the_bills_the_money_and_the_refunds(tenant):  # noqa: F811
    day = next(_days)
    token, bill = _billed(tenant, day)
    taxed = _new(tenant, 100).id
    _run(_exec(tenant[0], "UPDATE services SET gst_rate = 18 WHERE id = :s", s=taxed))
    _charge(tenant, token.visit_id, {"service_id": taxed})
    _money(tenant, bill, day)
    _refund(tenant, bill, day)
    _run(_exec(tenant[0], "UPDATE refunds SET refunded_at = :a WHERE invoice_id = :i", a=datetime(day.year, day.month, day.day, 7, tzinfo=timezone.utc), i=bill))
    made = _file(tenant, day)
    assert set(made) == {_number(day, c) for c in "BCRP"}
    assert made[_number(day, "R")][1] == {"Cash": D(618), "OPD Patients": D(-618)} == {k: -v for k, v in made[_number(day, "P")][1].items()}
    _voucher, billed = made[_number(day, "B")]
    assert (billed["OPD Patients"], billed["Consultation Income"], billed["Output CGST"], billed["Output SGST"]) == (D(618), D(-500), D(-9), D(-9))
    assert {k: -v for k, v in billed.items()} == made[_number(day, "C")][1]


def test_importing_again_changes_the_same_vouchers(tenant):  # noqa: F811
    day = next(_days)
    token, bill = _billed(tenant, day)
    first, later = _file(tenant, day), _file(tenant, day)
    ids = {n: v.get("REMOTEID") for n, (v, _) in first.items()}
    assert ids == {n: v.get("REMOTEID") for n, (v, _) in later.items()} and len(set(ids.values())) == len(ids)
    assert uuid.UUID(ids[_number(day, "B")]) and first[_number(day, "B")][0].get("ACTION") == "Create"
    assert _overview(tenant)["changed"] == []
    _charge(tenant, token.visit_id, {"service_id": _new(tenant, 200).id})
    assert _overview(tenant)["changed"] == [day]
    other = day + timedelta(days=1)
    assert _file(tenant, other)[_number(day, "B")][1]["OPD Patients"] == D(700)       # the changed day goes along
    assert (_overview(tenant)["changed"], _overview(tenant)["last_day"]) == ([], other)
    _run(_exec(tenant[0], "UPDATE invoices SET status = 'cancelled' WHERE id = :i", i=bill))
    gone, entries = _file(tenant, other)[_number(day, "B")]
    assert (gone.get("ACTION"), gone.get("REMOTEID"), entries) == ("Delete", ids[_number(day, "B")], {})


def test_days_follow_the_hospitals_clock_and_agree_with_the_reports(tenant):  # noqa: F811
    day = next(_days)
    _token, bill = _billed(tenant, day)
    _money(tenant, bill, day)
    _run(_exec(tenant[0], "UPDATE payments SET paid_at = :a, payment_method = 'upi' WHERE invoice_id = :i",
               a=datetime(day.year, day.month, day.day, 19, tzinfo=timezone.utc), i=bill))      # 00:30 on the next day in India

    async def reports(s):
        zone = (await tally.tenant_timezone(s, tenant[0]))[1]
        start, end = mis_reports.day_window(zone, day, day + timedelta(days=1))
        return await mis_reports.revenue(s, start=start, end=end), await mis_reports.collections(s, start=start, end=end), \
            await tally.books(s, day, day + timedelta(days=1))
    revenue, collected, books = _call(tenant, reports)
    assert books[day]["billed"]["patients"] == revenue["totals"]["billed"] == D(500) and "received" not in books[day]
    assert books[day + timedelta(days=1)]["received"] == {"money_upi": collected["net"], "patients": D(-500)}


def test_ledgers_have_the_hospitals_names(tenant):  # noqa: F811
    day = next(_days)
    _billed(tenant, day)
    names = _call(tenant, lambda s: tally_names(session=s, _={}))
    names["ledgers"].update(patients="Debtors & Patients <OPD>", income_consultation="OPD Income")
    names["voucher_types"]["billed"] = "HMS Sales"
    _call(tenant, lambda s: save_tally_names(TallyNames(**names), session=s, current_user=_user(tenant)))
    voucher, entries = _file(tenant, day)[_number(day, "B")]
    assert (voucher.get("VCHTYPE"), entries) == ("HMS Sales", {"Debtors & Patients <OPD>": D(500), "OPD Income": D(-500)})
    names["ledgers"].pop("igst")
    _refused(lambda: _call(tenant, lambda s: save_tally_names(TallyNames(**names), session=s, current_user=_user(tenant))), 422)


def test_only_days_that_are_over_and_no_patient_in_the_file(tenant):  # noqa: F811
    today = _today(tenant)
    _refused(lambda: _file(tenant, today), 409)
    _refused(lambda: _file(tenant, today - timedelta(days=2), today - timedelta(days=3)), 422)
    _refused(lambda: _file(tenant, today - timedelta(days=90), today - timedelta(days=1)), 422)
    day = next(_days)
    token, _bill = _billed(tenant, day)
    [patient] = _run(_fetch(tenant[0], "SELECT first_name, uhid FROM patients WHERE id = (SELECT patient_id FROM visits WHERE id = :v)", v=token.visit_id))
    body = _call(tenant, lambda s: tally_file(TallyFileIn(first=day, last=day), session=s, current_user=_user(tenant))).body.decode()
    assert patient["first_name"] not in body and patient["uhid"] not in body


def test_two_files_at_once(tenant):  # noqa: F811
    day = next(_days)
    _billed(tenant, day)
    made = _run(_together(tenant[0], *([lambda s: tally_file(TallyFileIn(first=day, last=day), session=s, current_user=_user(tenant))] * 3)))
    assert len({m.body for m in made}) == 1
    assert len(_run(_fetch(tenant[0], "SELECT 1 FROM tally_days"))) == 1


def test_roles_and_migration():
    from app.main import app
    from tests.test_operations_manager_role import _roles
    roles = {(m, r.path): _roles(r.dependant) for r in app.routes for m in getattr(r, "methods", ()) if r.path.startswith("/api/v1/tally")}
    assert len(roles) == 4 and all(allowed == {"billing_officer", "hospital_admin"} for allowed in roles.values())
    schema = f"r053t_{uuid.uuid4().hex[:8]}"
    _run(_register(schema))
    try:
        _alembic(schema, "upgrade", "head")
        _alembic(schema, "downgrade", "0154")
        assert not _run(_columns(schema, "tally_days"))
        _alembic(schema, "upgrade", "head")
        assert _run(_columns(schema, "tally_days"))
    finally:
        _run(_drop(schema))
