"""HMS-R046: the hospital admin and an auditor search who changed what; each look is recorded; nobody else may look."""
import uuid
from datetime import date, datetime, timedelta, timezone

import pytest
from fastapi import HTTPException, Response

from app.api.v1.audit_logs import OPEN_TO_AUDITOR, audit_options, changes, search_audit_log
from app.api.v1.users import UserCreate, _checked_extras
from app.main import app
from app.models.tenant.audit_log import AuditLog
from tests.test_facilities_a06 import _alembic, _exec, _fetch, _run
from tests.test_vital_flags_a49 import _call, _user, _visit, tenant  # noqa: F401
from tests.test_vitals_skip_r045 import _person

NOON = datetime(2026, 12, 10, 6, 30, tzinfo=timezone.utc)      # 12:00 in India
DAY = date(2026, 12, 10)


def _entry(schema, user=None, at=NOON, **values):
    entry = {"id": uuid.uuid4(), "action": "UPDATE", "resource_type": "invoice", "tenant_schema": schema, "timestamp": at,
             "user_id": uuid.UUID(user["sub"]) if user else None, "role": user["role"] if user else None} | values

    async def add(session):
        session.add(AuditLog(**entry))
        await session.commit()
    _call(schema, add)
    return entry["id"]


def _look(schema, user, page=1, page_size=100, **filters):
    args = dict(date_from=DAY, date_to=DAY, user_id=None, uhid=None, action=None, resource_type=None) | filters
    response = Response()
    rows = _call(schema, lambda s: search_audit_log(response, **args, page=page, page_size=page_size, session=s, current_user=dict(user)))
    return rows, int(response.headers["X-Total-Count"])


@pytest.fixture(scope="module")
def people(tenant):  # noqa: F811
    return {role: _person(tenant, role, f"R046 {role}") for role in ("hospital_admin", "auditor", "billing_officer", "doctor")}


@pytest.fixture(autouse=True)
def _empty(tenant):  # noqa: F811
    _run(_exec(tenant, "DELETE FROM audit_logs"))


def test_it_says_who_changed_what(tenant, people):  # noqa: F811
    entry = _entry(tenant, people["billing_officer"], old_value={"status": "pending", "total": "100.00"}, new_value={"status": "cancelled", "total": "100.00"},
                   reason="Billed twice", resource_id="inv-1", source_ip="10.0.0.9")
    by_system = _entry(tenant, at=NOON + timedelta(minutes=1), action="CREATE", old_value=None, new_value={"amount": "50.00", "api_key": "abc"})
    for reader in ("hospital_admin", "auditor"):
        rows, total = _look(tenant, people[reader])
        assert ([r.id for r in rows], total) == ([by_system, entry], 2)      # newest first
        row = rows[1]
        assert (row.user_name, row.role, row.reason, row.source_ip) == ("R046 billing_officer", "billing_officer", "Billed twice", "10.0.0.9")
        assert [c.model_dump() for c in row.changes] == [{"field": "status", "before": "pending", "after": "cancelled"}]
        assert rows[0].user_name is None
        assert {c.field: c.after for c in rows[0].changes} == {"amount": "50.00", "api_key": "[REDACTED]"}    # even if stored uncleaned
    assert changes(["a"], None) == [{"field": "value", "before": ["a"], "after": None}]


def test_a_look_is_recorded_too(tenant, people):  # noqa: F811
    visit, patient, uhid = _visit(tenant)
    _look(tenant, people["auditor"], uhid=uhid)
    [seen] = _run(_fetch(tenant, "SELECT * FROM audit_logs"))
    assert (seen["action"], seen["resource_type"], seen["role"], str(seen["user_id"])) == ("READ", "audit_log", "auditor", people["auditor"]["sub"])
    assert seen["patient_id"] == patient and seen["new_value"] == {"from": "2026-12-10", "to": "2026-12-10", "uhid": uhid, "page": 1}
    today = datetime.now(timezone.utc).date()
    rows, _ = _look(tenant, people["hospital_admin"], date_from=today - timedelta(days=1), date_to=today + timedelta(days=1), resource_type="audit_log")
    assert [r.user_name for r in rows] == ["R046 auditor"]


def test_an_auditor_does_not_read_clinical_contents(tenant, people):  # noqa: F811
    _entry(tenant, people["doctor"], resource_type="consultation", old_value={"notes": "Old words"}, new_value={"notes": "Private words"}, reason="Private reason")
    _entry(tenant, people["doctor"], resource_type="a_new_kind_of_record", new_value={"text": "Private words"})
    rows, _ = _look(tenant, people["auditor"])
    assert all(r.contents_hidden for r in rows) and "rivate" not in str(rows) and "Old words" not in str(rows)
    assert {c.field for r in rows for c in r.changes} == {"notes", "text"} and {r.user_name for r in rows} == {"R046 doctor"}
    rows, _ = _look(tenant, people["hospital_admin"], resource_type="consultation")
    assert rows[0].contents_hidden is False and rows[0].changes[0].after == "Private words" and rows[0].reason == "Private reason"
    assert not OPEN_TO_AUDITOR & {"consultation", "prescription", "prescription_item", "vitals", "visit", "patient", "patient_allergy", "lab_result",
                                  "lab_order", "specialist_opinion", "referral", "medical_certificate", "clinical_alert", "pharmacy_dispense"}


def test_filters(tenant, people):  # noqa: F811
    visit, patient, uhid = _visit(tenant)
    other_visit, duplicate, old_uhid = _visit(tenant)
    _run(_exec(tenant, "UPDATE patients SET merged_into_id = :p WHERE id = :d", p=patient, d=duplicate))
    admin = people["hospital_admin"]
    ids = {
        "patient": _entry(tenant, admin, patient_id=patient, resource_type="patient"),
        "visit": _entry(tenant, admin, visit_id=visit, resource_type="visit_state"),
        "duplicate": _entry(tenant, people["doctor"], patient_id=duplicate, resource_type="patient", action="CREATE"),
        "nobody": _entry(tenant, people["doctor"]),
    }
    found = lambda **f: {name for name, i in ids.items() if i in {r.id for r in _look(tenant, admin, **f)[0]}}  # noqa: E731
    assert found(uhid=uhid) == found(uhid=f" {old_uhid} ") == {"patient", "visit", "duplicate"}
    assert found(user_id=uuid.UUID(people["doctor"]["sub"])) == {"duplicate", "nobody"}
    assert found(resource_type="patient", action="CREATE") == {"duplicate"}
    rows, _ = _look(tenant, admin, uhid=uhid)
    assert {r.patient_uhid for r in rows} == {uhid, old_uhid}
    with pytest.raises(HTTPException) as exc:
        _look(tenant, admin, uhid="NOBODY")
    assert exc.value.status_code == 404


def test_days_are_the_hospitals_days(tenant, people):  # noqa: F811
    first = _entry(tenant, at=datetime(2026, 12, 9, 18, 30, tzinfo=timezone.utc))        # 10 Dec 00:00 in India
    last = _entry(tenant, at=datetime(2026, 12, 10, 18, 29, tzinfo=timezone.utc))
    _entry(tenant, at=datetime(2026, 12, 9, 18, 29, tzinfo=timezone.utc))
    _entry(tenant, at=datetime(2026, 12, 10, 18, 30, tzinfo=timezone.utc))
    assert [r.id for r in _look(tenant, people["hospital_admin"])[0]] == [last, first]
    for wrong in ((DAY, DAY - timedelta(days=1)), (DAY - timedelta(days=366), DAY)):
        with pytest.raises(HTTPException) as exc:
            _look(tenant, people["hospital_admin"], date_from=wrong[0], date_to=wrong[1])
        assert exc.value.status_code == 422


def test_pages_do_not_overlap(tenant, people):  # noqa: F811
    ids = {_entry(tenant) for _ in range(5)}      # all at the same moment
    pages = [_look(tenant, people["hospital_admin"], page=p, page_size=2) for p in (1, 2, 3)]
    assert [len(rows) for rows, _ in pages] == [2, 2, 1] and {total for _, total in pages} == {5}
    assert {r.id for rows, _ in pages for r in rows} == ids


def test_only_the_admin_and_the_auditor_and_only_their_hospital(tenant, people):  # noqa: F811
    outsider = _person("another_hospital", "super_admin", "Outside Person")
    _entry(tenant, outsider)
    assert _look(tenant, people["hospital_admin"])[0][0].user_name == "Platform support"
    options = _call(tenant, lambda s: audit_options(session=s, current_user=dict(people["auditor"])))
    names = {p["name"] for p in options["people"]}
    assert "R046 doctor" in names and "Outside Person" not in names
    assert "invoice" in options["resource_types"] and {"UPDATE", "READ"} <= set(options["actions"])
    routes = [r for r in app.routes if getattr(r, "path", "").startswith("/api/v1/audit-logs")]
    assert len(routes) == 2 and all(r.methods == {"GET"} for r in routes)      # nothing can change the log
    for route in routes:
        [check] = [d.call for d in route.dependant.dependencies if d.name == "current_user"]
        for role in ("hospital_admin", "auditor"):
            _run(check(current_user=_user("any", role)))
        for role in ("receptionist", "nurse", "doctor", "billing_officer", "operations_manager", "store_manager", "pharmacist", "lab_technician", "super_admin"):
            with pytest.raises(HTTPException) as exc:
                _run(check(current_user=_user("any", role)))
            assert exc.value.status_code == 403


def test_the_admin_creates_an_auditor_who_has_no_other_role():
    assert UserCreate(full_name="A", phone="+919000000046", role="auditor").role == "auditor"
    for main, extras in (("auditor", ["billing_officer"]), ("billing_officer", ["auditor"])):
        with pytest.raises(HTTPException) as exc:
            _checked_extras(main, extras)
        assert exc.value.status_code == 422
    assert _checked_extras("auditor", []) == []


def test_migration_0147_is_reversible(tenant):  # noqa: F811
    added = {"ix_audit_logs_timestamp", "ix_audit_logs_user_id_timestamp"}
    present = lambda: added & {r["indexname"] for r in _run(_fetch(tenant, "SELECT indexname FROM pg_indexes WHERE schemaname = :s", s=tenant))}  # noqa: E731
    assert present() == added
    _alembic(tenant, "downgrade", "0146")
    assert present() == set()
    _alembic(tenant, "upgrade", "head")
    assert present() == added
