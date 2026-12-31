"""HMS-R045: a doctor or a senior nurse sends a patient on without pre-vitals: role, reason, record, later vitals."""
import asyncio
import uuid

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from app.api.v1 import mis_reports
from app.api.v1.visits import get_visit, list_visits, transition_visit_status
from app.api.v1.vitals import get_skip_allowed, get_skip_rule, record_vitals, set_skip_rule, skip_vitals
from app.main import app
from app.models.tenant.visit import VisitStatus
from app.schemas.visit import VisitStatusUpdate
from app.schemas.vitals import VitalsSkip, VitalsSkipRule
from app.services.visit_workflow import VisitWorkflowService
from tests.test_facilities_a06 import _alembic, _exec, _fetch, _run
from tests.test_vital_flags_a49 import _call, _complete, _user, _visit, broadcasts, tenant  # noqa: F401
from tests.test_walkins_a09 import _with_session

URGENT = VitalsSkip(reason="URGENT", note="Chest pain")


def _person(schema, role, name):
    user = _user(schema, role)
    _run(_exec("public", "INSERT INTO users (id, tenant_id, tenant_name, username, hashed_password, full_name, role, extra_roles, is_active,"
                         " must_change_password, session_version) VALUES (:i, (SELECT id FROM public.tenants WHERE schema_name = :s), :s,"
                         " :u, 'x', :n, :r, '[]', true, false, 0)", i=uuid.UUID(user["sub"]), s=schema, u=f"r045_{uuid.uuid4().hex[:10]}", n=name, r=role))
    return user


@pytest.fixture
def ward(tenant, broadcasts):  # noqa: F811
    """A department with a doctor, a senior nurse, another nurse, and a way to add patients."""
    dept, doctor_id = uuid.uuid4(), uuid.uuid4()
    doctor, senior, nurse = _person(tenant, "doctor", "Doctor R045"), _person(tenant, "nurse", "Senior R045"), _person(tenant, "nurse", "Nurse R045")
    _run(_exec(tenant, "INSERT INTO departments (id, name, is_active) VALUES (:d, :n, true)", d=dept, n=f"R045 {dept.hex[:6]}"))
    _run(_exec(tenant, "INSERT INTO doctors (id, user_id, full_name, specialization, department_id, is_active)"
                       " VALUES (:i, :u, 'Doctor R045', 'General', :d, true)", i=doctor_id, u=uuid.UUID(doctor["sub"]), d=dept))
    for who in (senior, nurse):
        _run(_exec(tenant, "INSERT INTO nurse_departments (id, user_id, department_id, assigned_by) VALUES (:i, :u, :d, :u)",
                   i=uuid.uuid4(), u=uuid.UUID(who["sub"]), d=dept))
    admin = _person(tenant, "hospital_admin", "Admin R045")

    def rule(enabled=True, nurses=(senior,)):
        return _call(tenant, lambda s: set_skip_rule(VitalsSkipRule(enabled=enabled, nurse_ids=[n["sub"] for n in nurses]),
                                                     session=s, current_user=admin))

    def visit(status="WAITING_FOR_NURSE"):
        visit_id, *_ = _visit(tenant, status)
        _run(_exec(tenant, "UPDATE visits SET department_id = :d, doctor_id = :o WHERE id = :v", d=dept, o=doctor_id, v=visit_id))
        return visit_id

    rule()
    yield type("Ward", (), dict(schema=tenant, dept=dept, doctor=doctor, senior=senior, nurse=nurse, admin=admin,
                                rule=staticmethod(rule), visit=staticmethod(visit), sent=broadcasts))
    rule(nurses=())


def _skip(ward, visit, user, body=URGENT):
    return _call(ward.schema, lambda s: skip_vitals(visit, body, session=s, current_user=dict(user)))


def _row(ward, visit):
    [row] = _run(_fetch(ward.schema, "SELECT * FROM visits WHERE id = :v", v=visit))
    return row


def _refused(code, call):
    with pytest.raises(HTTPException) as exc:
        call()
    assert exc.value.status_code == code
    return exc.value.detail


def _only_for(path, *roles, refused):
    route = next(r for r in app.routes if getattr(r, "path", "") == path)
    [check] = [d.call for d in route.dependant.dependencies if d.name == "current_user"]
    for role in roles:
        _run(check(current_user=_user("any", role)))
    for role in refused:
        _refused(403, lambda r=role: _run(check(current_user=_user("any", r))))


def _chart(ward, visit):
    return _call(ward.schema, lambda s: get_visit(visit, session=s, _={})).vitals_skip


def _list(ward, user, **filters):
    args = dict(patient_id=None, status_filter=None, department_id=None, open_only=False, vitals_owed=False) | filters
    return {v.id: v for v in _call(ward.schema, lambda s: list_visits(**args, session=s, current_user=dict(user)))}


@pytest.mark.parametrize("who", ["doctor", "senior"])
@pytest.mark.parametrize("status", ["WAITING_FOR_NURSE", "IN_PRE_VITAL"])
def test_the_doctor_or_a_senior_nurse_sends_the_patient_on(ward, who, status):
    visit, user = ward.visit(status), getattr(ward, who)
    _skip(ward, visit, user)
    row = _row(ward, visit)
    assert (row["status"], str(row["vitals_skipped_by"]), row["vitals_skip_reason"], row["vitals_skip_note"]) == (
        "WAITING_FOR_DOCTOR", user["sub"], "URGENT", "Chest pain")
    assert row["doctor_queue_at"] and row["vitals_skipped_at"] and row["pre_vital_completed_at"] is None
    actions = {a["action"]: a for a in _run(_fetch(ward.schema, "SELECT * FROM audit_logs WHERE visit_id = :v", v=visit))}
    assert actions["vitals.skipped"]["reason"] == "Care cannot wait" and str(actions["vitals.skipped"]["user_id"]) == user["sub"]
    assert "UPDATE" in actions     # the change of state has its own entry, as every other
    assert ward.sent[-1][2]["event"] == "vitals_skipped"
    chart = _chart(ward, visit)
    assert (chart.by_name, chart.reason, chart.note, chart.taken_later) == (
        {"doctor": "Doctor R045", "senior": "Senior R045"}[who], "URGENT", "Chest pain", False)
    assert _list(ward, ward.doctor)[visit].vitals_skip.reason == "URGENT"
    called = _call(ward.schema, lambda s: transition_visit_status(
        visit, VisitStatusUpdate(status=VisitStatus.IN_CONSULTATION), session=s, current_user=dict(ward.doctor)))
    assert called.status == "IN_CONSULTATION"


def test_nobody_else_may(ward):
    visit = ward.visit()
    assert "senior nurse" in _refused(403, lambda: _skip(ward, visit, ward.nurse))
    other = _person(ward.schema, "doctor", "Other doctor")
    _run(_exec(ward.schema, "INSERT INTO doctors (id, user_id, full_name, specialization, department_id, is_active)"
                            " VALUES (:i, :u, 'Other doctor', 'General', :d, true)", i=uuid.uuid4(), u=uuid.UUID(other["sub"]), d=ward.dept))
    assert "another doctor" in _refused(403, lambda: _skip(ward, visit, other))
    _run(_exec(ward.schema, "DELETE FROM nurse_departments WHERE user_id = :u", u=uuid.UUID(ward.senior["sub"])))
    assert "your departments" in _refused(403, lambda: _skip(ward, visit, ward.senior))
    assert _row(ward, visit)["status"] == "WAITING_FOR_NURSE"
    _only_for("/api/v1/vitals/{visit_id}/skip", "nurse", "doctor", refused=("hospital_admin", "receptionist", "billing_officer"))


@pytest.mark.parametrize("body", [{}, {"reason": "HURRY"}, {"reason": "OTHER"}, {"reason": "OTHER", "note": "  x "}])
def test_a_reason_is_required(body):
    with pytest.raises(ValidationError):
        VitalsSkip(**body)


def test_only_a_patient_who_is_still_with_the_nurse(ward):
    for status in ("REGISTERED", "WAITING_FOR_DOCTOR", "IN_CONSULTATION", "CLOSED", "CANCELLED"):
        _refused(409, lambda s=status: _skip(ward, ward.visit(s), ward.doctor))
    assert not VisitWorkflowService.can_transition("WAITING_FOR_NURSE", "WAITING_FOR_DOCTOR")   # no other way round


def test_the_hospital_can_turn_it_off_and_names_its_senior_nurses(ward):
    allowed = lambda user: _call(ward.schema, lambda s: get_skip_allowed(session=s, current_user=dict(user)))["allowed"]  # noqa: E731
    assert [allowed(u) for u in (ward.doctor, ward.senior, ward.nurse)] == [True, True, False]
    ward.rule(enabled=False)
    assert [allowed(u) for u in (ward.doctor, ward.senior)] == [False, False]
    assert "does not allow" in _refused(403, lambda: _skip(ward, ward.visit(), ward.doctor))
    assert "nurses of this hospital" in _refused(422, lambda: ward.rule(nurses=(ward.doctor,)))
    assert "nurses of this hospital" in _refused(422, lambda: ward.rule(nurses=(_person("other_hospital", "nurse", "Elsewhere"),)))
    assert _call(ward.schema, lambda s: get_skip_rule(session=s, _={})) == {"enabled": False, "nurse_ids": [ward.senior["sub"]]}
    assert _run(_fetch(ward.schema, "SELECT id FROM audit_logs WHERE resource_type = 'vitals_skip_rule'"))


def test_the_vitals_can_still_be_taken_afterwards(ward):
    visit, plain = ward.visit(), ward.visit("WAITING_FOR_DOCTOR")
    save = lambda v, **kw: _call(ward.schema, lambda s: record_vitals(_complete(v, **kw), session=s, current_user=dict(ward.nurse)))  # noqa: E731
    waiting = lambda: set(_list(ward, ward.nurse, status_filter="WAITING_FOR_NURSE,IN_PRE_VITAL", vitals_owed=True))  # noqa: E731
    _skip(ward, visit, ward.doctor)
    assert visit in waiting() and plain not in waiting()
    assert visit not in _list(ward, ward.nurse, status_filter="WAITING_FOR_NURSE,IN_PRE_VITAL")
    save(visit, status="draft", pulse=None)
    assert visit in waiting() and _chart(ward, visit).taken_later is False
    assert "goes to the doctor" not in _refused(422, lambda: save(visit, pulse=None))
    _run(_exec(ward.schema, "UPDATE visits SET status = 'IN_CONSULTATION' WHERE id = :v", v=visit))
    assert save(visit).status == "completed"
    row = _row(ward, visit)
    assert (row["status"], row["vitals_skip_reason"]) == ("IN_CONSULTATION", "URGENT")      # the record of the skip stays
    assert visit not in waiting() and _chart(ward, visit).taken_later is True
    _refused(409, lambda: save(visit))
    _refused(409, lambda: save(plain))      # a visit that was not skipped is as before
    closed = ward.visit()
    _skip(ward, closed, ward.doctor)
    _run(_exec(ward.schema, "UPDATE visits SET status = 'CLOSED' WHERE id = :v", v=closed))
    _refused(409, lambda: save(closed))
    assert closed not in waiting()


def test_two_at_once_record_one_skip(ward):
    visit = ward.visit()

    async def both():
        return await asyncio.gather(*(_with_session(ward.schema, lambda s, u=u: skip_vitals(visit, URGENT, session=s, current_user=dict(u)))
                                      for u in (ward.doctor, ward.senior)), return_exceptions=True)

    results = _run(both())
    assert sorted(getattr(r, "status_code", 204) for r in results) == [204, 409]
    assert len(_run(_fetch(ward.schema, "SELECT id FROM audit_logs WHERE visit_id = :v AND action = 'vitals.skipped'", v=visit))) == 1


def test_the_report_counts_who_skips_and_why(ward):
    first, second, third = ward.visit(), ward.visit(), ward.visit()
    _skip(ward, first, ward.doctor)
    _skip(ward, second, ward.senior, VitalsSkip(reason="OTHER", note="Only a dressing"))
    _call(ward.schema, lambda s: record_vitals(_complete(first), session=s, current_user=dict(ward.nurse)))
    data = _call(ward.schema, lambda s: mis_reports._run(s, mis_reports.mis_reports.vitals_skipped, None, None, None))
    [dept] = [d for d in data["by_department"] if d["key"] == str(ward.dept)]
    assert (dept["visits"], dept["skipped"], dept["taken_later"], str(dept["share"])) == (3, 2, 1, "66.7")
    people = {p["key"]: (p["name"], p["skipped"]) for p in data["by_person"]}
    assert people[ward.doctor["sub"]] == ("Doctor R045", 1) and people[ward.senior["sub"]] == ("Senior R045", 1)
    assert {"Other reason", "Care cannot wait"} <= {r["name"] for r in data["by_reason"]}
    assert data["skipped"] == sum(p["skipped"] for p in data["by_person"]) == sum(d["skipped"] for d in data["by_department"])
    assert third
    _only_for("/api/v1/reports/mis/vitals-skipped", "hospital_admin", refused=("billing_officer", "operations_manager", "nurse"))


def test_migration_0146_is_reversible(tenant):  # noqa: F811
    columns = lambda: {r["column_name"] for r in _run(_fetch(tenant, "SELECT column_name FROM information_schema.columns"  # noqa: E731
                                                                     " WHERE table_schema = :s AND table_name = 'visits' AND column_name LIKE 'vitals_skip%'", s=tenant))}
    added = {"vitals_skipped_at", "vitals_skipped_by", "vitals_skip_reason", "vitals_skip_note"}
    assert columns() == added
    _alembic(tenant, "downgrade", "0145")
    assert columns() == set()
    _alembic(tenant, "upgrade", "head")
    assert columns() == added
