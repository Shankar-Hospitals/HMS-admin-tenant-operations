"""HMS-R004: worklists return one page of today's work plus older open work, however large the tables are (PostgreSQL)."""
import json
import time
import uuid
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from fastapi import HTTPException, Response
from fastapi.encoders import jsonable_encoder
from sqlalchemy import event
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.api.v1.billing import list_invoices
from app.api.v1.lab import list_lab_orders
from app.api.v1.pharmacy import list_pharmacy_queue
from app.api.v1.visits import list_visits
from app.services import worklist
from app.services.tenant_provisioning import run_tenant_migrations_sync
from tests.test_facilities_a06 import _alembic, _drop, _engine, _exec, _fetch, _register, _run

ADMIN = {"sub": str(uuid.uuid4()), "role": "hospital_admin"}
VISITS, LAB_ORDERS = 30_000, 10_000


def _call(schema, fn):
    """Run ``fn(session)``; returns its result, the number of SQL statements and the seconds taken."""
    async def go():
        engine = _engine(schema)
        count = 0

        def counted(*_a):
            nonlocal count
            count += 1
        event.listen(engine.sync_engine, "before_cursor_execute", counted)
        try:
            async with async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)() as session:
                await session.connection()
                count, started = 0, time.perf_counter()
                result = await fn(session)
                return SimpleNamespace(rows=result, statements=count, seconds=time.perf_counter() - started)
        finally:
            await engine.dispose()
    return _run(go())


def _tenant(prefix):
    schema = f"{prefix}_{uuid.uuid4().hex[:8]}"
    _run(_register(schema))
    run_tenant_migrations_sync(schema)
    [fac] = _run(_fetch(schema, "SELECT id FROM facilities WHERE is_default"))
    t = SimpleNamespace(schema=schema, facility=fac["id"], patient=uuid.uuid4(), doctor=uuid.uuid4())
    _run(_exec(schema, "INSERT INTO patients (id, uhid, first_name, last_name, gender, phone)"
                       " VALUES (:p, 'W-0', 'List', 'Patient', 'female', '9000000004')", p=t.patient))
    _run(_exec(schema, "INSERT INTO doctors (id, user_id, full_name, specialization) VALUES (:d, :u, 'Dr List', 'GM')",
               d=t.doctor, u=uuid.uuid4()))
    return t


@pytest.fixture
def small():
    t = _tenant("r004")
    try:
        yield t
    finally:
        _run(_drop(t.schema))


OLD = datetime.now(timezone.utc) - timedelta(days=10)   # "now" is read in each test: a long run can pass midnight


def _visit(t, status, created=None, priority=None):
    created = created or datetime.now(timezone.utc)
    visit_id = uuid.uuid4()
    _run(_exec(t.schema, "INSERT INTO visits (id, facility_id, patient_id, uhid, doctor_id, status, created_at)"
                         " VALUES (:v, :f, :p, 'W-0', :d, :s, :c)",
               v=visit_id, f=t.facility, p=t.patient, d=t.doctor, s=status, c=created))
    if priority:
        _run(_exec(t.schema, "INSERT INTO queue_tokens (id, patient_id, uhid, visit_id, queue_type, token_date, token_scope, token_no, priority,"
                             " status, issued_at) VALUES (:i, :p, 'W-0', :v, 'opd', CURRENT_DATE, :k, 900, :r, 'checked_in', :c)",
                   i=uuid.uuid4(), p=t.patient, v=visit_id, k=visit_id.hex, r=priority, c=created))
    return visit_id


def _order(t, status, changed=None):
    """A pharmacy order and a lab order in ``status``; returns (pharmacy id, lab id)."""
    changed = changed or datetime.now(timezone.utc)
    visit_id, rx, pq, lab = _visit(t, "CLOSED", changed), uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    pharmacy_status, lab_status = status
    _run(_exec(t.schema, "INSERT INTO prescriptions (id, visit_id, uhid, status, version, medicines)"
                         " VALUES (:i, :v, 'W-0', 'finalized', 1, '[]')", i=rx, v=visit_id))
    _run(_exec(t.schema, "INSERT INTO pharmacy_queue (id, prescription_id, uhid, status, updated_at)"
                         " VALUES (:i, :r, 'W-0', :s, :c)", i=pq, r=rx, s=pharmacy_status, c=changed))
    _run(_exec(t.schema, "INSERT INTO lab_orders (id, visit_id, facility_id, uhid, tests, status, ordered_at)"
                         " VALUES (:i, :v, :f, 'W-0', '[{\"test_name\": \"CBC\"}]', :s, :c)",
               i=lab, v=visit_id, f=t.facility, s=lab_status, c=changed))
    return pq, lab


def _visits(t, **kw):
    response = Response()
    args = {"patient_id": None, "status_filter": None, "department_id": None, "open_only": False, "current_user": ADMIN, **kw}
    rows = _call(t.schema, lambda s: list_visits(session=s, response=response, **args)).rows
    return [v.id for v in rows], int(response.headers["X-Total-Count"])


def _pharmacy(t, **kw):
    return [i.id for i in _call(t.schema, lambda s: list_pharmacy_queue(status_filter=None, session=s, _=ADMIN, **kw)).rows]


def _lab(t, **kw):
    args = {"status_filter": None, "visit_id": None, "current_user": ADMIN, "facility_id": t.facility, **kw}
    return [i.id for i in _call(t.schema, lambda s: list_lab_orders(session=s, **args)).rows]


def test_visits_default_to_today_and_older_open_work(small):
    today_closed = _visit(small, "CLOSED")
    old_open = _visit(small, "WAITING_FOR_DOCTOR", OLD)
    old_not_dispatched = _visit(small, "CONSULTATION_COMPLETED", OLD)
    old_closed = _visit(small, "CLOSED", OLD)
    old_cancelled = _visit(small, "CANCELLED", OLD)
    ids, total = _visits(small)
    assert ids[0] == today_closed and set(ids) == {today_closed, old_open, old_not_dispatched} and total == 3
    assert _visits(small, status_filter="closed") == ([today_closed], 1)
    assert set(_visits(small, patient_id=small.patient)[0]) == {today_closed, old_open, old_not_dispatched, old_closed, old_cancelled}
    day = OLD.astimezone(timezone(timedelta(hours=5, minutes=30))).date()
    assert set(_visits(small, date_from=day, date_to=day)[0]) == {old_open, old_not_dispatched, old_closed, old_cancelled}
    assert _visits(small, date_from=day, date_to=day, status_filter="closed") == ([old_closed], 1)
    with pytest.raises(HTTPException) as exc:
        _visits(small, date_from=day, date_to=day - timedelta(days=1))
    assert exc.value.status_code == 422


def test_one_request_can_ask_for_several_statuses(small):
    """HMS-R005: a page that shows two lists does not need two requests."""
    waiting = _visit(small, "WAITING_FOR_NURSE")
    preparing = _visit(small, "IN_PRE_VITAL")
    _visit(small, "CLOSED")
    assert set(_visits(small, status_filter="WAITING_FOR_NURSE, IN_PRE_VITAL")[0]) == {waiting, preparing}
    for unknown in ("WAITING_FOR_NURSE,nonsense", "WAITING_FOR_NURSE,"):
        with pytest.raises(HTTPException) as exc:
            _visits(small, status_filter=unknown)
        assert exc.value.status_code == 422


def test_pages_do_not_overlap_and_todays_emergency_comes_first(small):
    old = [_visit(small, "WAITING_FOR_DOCTOR", OLD - timedelta(minutes=i), "emergency") for i in range(2)]
    now = datetime.now(timezone.utc)
    waiting = [_visit(small, "WAITING_FOR_DOCTOR", now, "normal") for _ in range(4)]   # the same instant
    emergency = _visit(small, "WAITING_FOR_DOCTOR", now + timedelta(seconds=1), "emergency")
    pages = [_visits(small, page=p, page_size=3) for p in (1, 2, 3, 4)]
    assert [len(ids) for ids, _ in pages] == [3, 3, 1, 0] and all(total == 7 for _, total in pages)
    assert pages[0][0][0] == emergency
    seen = [i for ids, _ in pages for i in ids]
    assert set(seen) == {*old, *waiting, emergency} and len(set(seen)) == 7
    assert set(seen[5:]) == set(old)   # a pile of old work never pushes today's patients back


def test_an_urgent_patient_is_on_the_first_page_before_ordinary_ones(small):
    now = datetime.now(timezone.utc)
    ordinary = [_visit(small, "WAITING_FOR_DOCTOR", now, "normal") for _ in range(3)]
    urgent = _visit(small, "WAITING_FOR_DOCTOR", now + timedelta(seconds=1), "urgent")
    first, total = _visits(small, page=1, page_size=2)
    assert first[0] == urgent and first[1] in ordinary and total == 4


def test_pharmacy_and_lab_keep_older_unfinished_orders(small):
    today = _order(small, ("dispensed", "completed"))
    pending = _order(small, ("pending", "ordered"), OLD)
    part_given = _order(small, ("partially_dispensed", "verified"), OLD)
    finished = _order(small, ("dispensed", "completed"), OLD)
    again = _order(small, ("cancelled", "rejected"), OLD)       # HMS-R018: the sample is still to be taken again
    assert _pharmacy(small) == [today[0], *([pending[0], part_given[0]] if pending[0] < part_given[0] else [part_given[0], pending[0]])]
    assert set(_lab(small)) == {today[1], pending[1], part_given[1], again[1]} and _lab(small)[0] == today[1]
    _run(_exec(small.schema, "UPDATE lab_orders SET completed_at = now() WHERE id = :i", i=finished[1]))
    assert finished[1] in _lab(small)   # ordered earlier, completed today
    assert len(_pharmacy(small, date_from=date(2020, 1, 1))) == 5
    assert len(_lab(small, date_from=date(2020, 1, 1), page_size=2, page=3)) == 1


@pytest.fixture(scope="module")
def large():
    t = _tenant("r004v")
    old = "now() - interval '2 days' - (g * 3 || ' min')::interval"
    med = json.dumps([{"medicine": "Paracetamol 500 mg", "dose": "1", "frequency": "1-0-1-0", "duration": "5 days",
                       "route": "oral", "quantity": "10", "medicine_product_id": str(uuid.uuid4())}] * 3)
    test = json.dumps([{"test_id": str(uuid.uuid4()), "test_code": "CBC", "test_name": "Complete blood count",
                        "unit": "g/dL", "reference_range": "12-16", "price": "300.00"}] * 2)
    uid = lambda kind: f"md5('{kind}' || g)::uuid"   # noqa: E731
    fill = f"FROM generate_series(1, {VISITS}) g"
    try:
        for sql in (
            f"INSERT INTO patients (id, uhid, first_name, last_name, gender, phone) SELECT {uid('p')}, 'V-' || g, 'Bulk', 'Patient', 'male', '9' || lpad(g::text, 9, '0') {fill}",
            # Every kind of row at its worst: nothing was ever finished, so every row is still "open work".
            f"INSERT INTO visits (id, facility_id, patient_id, uhid, doctor_id, status, created_at) SELECT {uid('v')}, '{t.facility}', {uid('p')}, 'V-' || g, '{t.doctor}', 'CONSULTATION_COMPLETED', {old} {fill}",
            f"INSERT INTO queue_tokens (id, patient_id, uhid, visit_id, queue_type, token_date, token_scope, token_no, priority, status, issued_at) SELECT {uid('t')}, {uid('p')}, 'V-' || g, {uid('v')}, 'opd', CURRENT_DATE - 2, 'bulk' || g, 1 + g % 300, 'normal', 'completed', {old} {fill}",
            f"INSERT INTO prescriptions (id, visit_id, uhid, status, version, medicines) SELECT {uid('r')}, {uid('v')}, 'V-' || g, 'finalized', 1, '{med}' {fill}",
            f"INSERT INTO pharmacy_queue (id, prescription_id, uhid, status, updated_at) SELECT {uid('q')}, {uid('r')}, 'V-' || g, 'pending', {old} {fill}",
            f"INSERT INTO invoices (id, visit_id, uhid, status, source, created_at) SELECT {uid('i')}, {uid('v')}, 'V-' || g, 'pending', 'visit', {old} {fill}",
            f"INSERT INTO lab_orders (id, visit_id, facility_id, uhid, tests, status, ordered_at) SELECT {uid('l')}, {uid('v')}, '{t.facility}', 'V-' || g, '{test}', 'verified', {old} FROM generate_series(1, {LAB_ORDERS}) g",
            f"INSERT INTO lab_results (id, lab_order_id, uhid, results) SELECT {uid('s')}, {uid('l')}, 'V-' || g, '{{\"CBC\": \"13.1\"}}' FROM generate_series(1, {LAB_ORDERS}) g",
            "ANALYZE",
        ):
            _run(_exec(t.schema, sql.replace(":", r"\:")))
        yield t
    finally:
        _run(_drop(t.schema))


@pytest.mark.parametrize("name", ["visits", "pharmacy", "lab", "billing"])
def test_a_full_table_still_answers_with_one_small_quick_page(large, name):
    call = {
        "visits": lambda s, r: list_visits(patient_id=None, status_filter=None, department_id=None, open_only=False,
                                           session=s, response=r, current_user=ADMIN),
        "pharmacy": lambda s, r: list_pharmacy_queue(status_filter=None, session=s, response=r, _=ADMIN),
        "lab": lambda s, r: list_lab_orders(status_filter=None, visit_id=None, session=s, response=r, current_user=ADMIN,
                                            facility_id=large.facility),
        "billing": lambda s, r: list_invoices(session=s, response=r, _=ADMIN),
    }[name]
    response = Response()
    runs = [_call(large.schema, lambda s: call(s, response)) for _ in range(5)]
    assert int(response.headers["X-Total-Count"]) == (LAB_ORDERS if name == "lab" else VISITS)
    assert len(runs[0].rows) == worklist.DEFAULT_PAGE_SIZE
    assert len(json.dumps(jsonable_encoder(runs[0].rows))) < 300_000
    assert runs[0].statements <= 16   # one query per table, never one per row
    print(name, [round(r.seconds, 3) for r in runs], len(json.dumps(jsonable_encoder(runs[0].rows))), runs[0].statements)
    assert sorted(r.seconds for r in runs)[2] < 1.5   # 0.5 s is the target; slack for a busy test machine


def test_page_size_has_a_hard_maximum():
    from app.main import app
    for path in ("/api/v1/visits", "/api/v1/pharmacy", "/api/v1/lab", "/api/v1/billing"):
        params = {p["name"]: p["schema"] for p in app.openapi()["paths"][path]["get"]["parameters"]}
        assert params["page_size"]["maximum"] == worklist.MAX_PAGE_SIZE and params["page"]["minimum"] == 1


def test_migration_0130_adds_the_indexes_and_is_reversible(small):
    def indexes():
        return {r["indexname"] for r in _run(_fetch(
            small.schema, "SELECT indexname FROM pg_indexes WHERE schemaname = :s", s=small.schema))}
    names = {"ix_visits_created_at", "ix_visits_status", "ix_lab_orders_ordered_at", "ix_lab_orders_status",
             "ix_pharmacy_queue_updated_at", "ix_pharmacy_queue_status", "ix_invoices_created_at", "ix_invoices_status"}
    assert names <= indexes()
    _alembic(small.schema, "downgrade", "0129")
    assert not names & indexes()
    _alembic(small.schema, "upgrade", "head")
    assert names <= indexes()
