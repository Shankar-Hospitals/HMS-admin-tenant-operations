"""HMS-R037: each department asks for its own vitals; a required one is entered or has a reason."""
import uuid
from datetime import date

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from app.api.v1.vitals import get_requirements, get_visit_requirements, record_vitals, set_requirements
from app.schemas.vitals import VitalRule, VitalRules, VitalsCreate
from app.services.vital_requirements import VITALS, levels
from tests.test_facilities_a06 import _alembic, _exec, _fetch, _run
from tests.test_opd_record_safety_r001_r003 import _allowed
from tests.test_vital_flags_a49 import _call, _complete, _user, _visit, broadcasts, tenant  # noqa: F401

pytestmark = pytest.mark.usefixtures("broadcasts")
EYE = {**dict.fromkeys(VITALS, "hidden"), "blood_pressure": "required", "pulse": "optional", "chief_complaint": "required"}


def _department(schema):
    dept = uuid.uuid4()
    _run(_exec(schema, "INSERT INTO departments (id, name, is_active) VALUES (:d, :n, true)", d=dept, n=f"R037 {dept.hex[:6]}"))
    return dept


def _rules(schema, *rules):
    return _call(schema, lambda s: set_requirements(VitalRules(rules=[VitalRule(**r) for r in rules]), session=s,
                                                    current_user=_user(schema, "hospital_admin")))["rules"]


def _patient_visit(schema, dept=None, dob=None):
    visit, patient, _ = _visit(schema)
    _run(_exec(schema, "UPDATE visits SET department_id = :d WHERE id = :v", d=dept, v=visit))
    _run(_exec(schema, "UPDATE patients SET dob = :b WHERE id = :p", b=dob, p=patient))
    return visit


def _save(schema, payload):
    return _call(schema, lambda s: record_vitals(payload, session=s, current_user=_user(schema, "nurse")))


def _asked(schema, visit):
    return _call(schema, lambda s: get_visit_requirements(visit, session=s, _={}))["levels"]


def _refused(schema, payload):
    with pytest.raises(HTTPException) as exc:
        _save(schema, payload)
    assert exc.value.status_code == 422
    return exc.value.detail


@pytest.fixture(autouse=True)
def _no_rules_left(tenant):  # noqa: F811
    yield
    _rules(tenant)


def test_the_closest_rule_applies():
    dept = uuid.uuid4()
    rule = lambda d=None, low=None, high=None, level="optional", vital="weight": {  # noqa: E731
        "department_id": str(d) if d else None, "age_from": low, "age_to": high, "levels": {vital: level}}
    rules = [rule(vital="height"), rule(low=0, high=12, vital="pulse"), rule(dept, vital="spo2"), rule(dept, 0, 5, vital="temperature")]
    changed = lambda d, age: [k for k, v in levels(rules, d, age).items() if v != "required"]  # noqa: E731
    assert changed(dept, 3) == ["temperature"]
    assert changed(dept, 5) == ["spo2"]            # the upper age is not included
    assert changed(dept, None) == ["spo2"]         # no known age: never a rule for an age
    assert changed(uuid.uuid4(), 3) == ["pulse"]
    assert changed(None, 40) == ["height"]
    assert set(levels([], dept, 3).values()) == {"required"}


def test_a_department_asks_only_for_its_own_vitals(tenant):  # noqa: F811
    eye, other = _department(tenant), _department(tenant)
    _rules(tenant, {"department_id": eye, "levels": EYE})
    assert _asked(tenant, _patient_visit(tenant, eye)) == EYE
    assert set(_asked(tenant, _patient_visit(tenant, other)).values()) == {"required"}

    few = dict(bp_systolic=120, bp_diastolic=80, chief_complaint="Blurred sight", known_no_allergies=True, status="completed")
    done = _save(tenant, VitalsCreate(visit_id=_patient_visit(tenant, eye), **few))
    assert (done.status, done.bmi, done.weight) == ("completed", None, None)
    visit = _patient_visit(tenant, other)
    detail = _refused(tenant, VitalsCreate(visit_id=visit, **few))
    assert "Temperature" in detail and "Blood pressure" not in detail
    status = _run(_fetch(tenant, "SELECT status FROM visits WHERE id = :v", v=visit))
    assert status == [{"status": "WAITING_FOR_NURSE"}]     # a refused save changes nothing


def test_children_have_their_own_set(tenant):  # noqa: F811
    dept, today = _department(tenant), date.today()
    _rules(tenant, {"department_id": dept, "age_from": 0, "age_to": 5, "levels": {"blood_pressure": "optional"}})
    child, adult = (_patient_visit(tenant, dept, date(today.year - years, 1, 1)) for years in (2, 40))
    without = dict(bp_systolic=None, bp_diastolic=None)
    assert _save(tenant, _complete(child, **without)).status == "completed"
    assert "Blood pressure" in _refused(tenant, _complete(adult, **without))


def test_a_measurement_not_taken_needs_a_reason_which_is_kept(tenant):  # noqa: F811
    visit = _patient_visit(tenant)
    no_weight = dict(weight=None, not_taken={"weight": " Patient refused ", "pulse": "Machine not working"})
    draft = _save(tenant, _complete(visit, **no_weight, status="draft"))
    assert draft.not_taken == {"weight": "Patient refused"}      # the pulse was taken after all
    done = _save(tenant, _complete(visit, **no_weight))
    assert (done.status, done.not_taken, done.bmi) == ("completed", {"weight": "Patient refused"}, None)
    [audit] = _run(_fetch(tenant, "SELECT new_value FROM audit_logs WHERE action = 'vitals.completed' AND visit_id = :v", v=visit))
    assert "Patient refused" in str(audit["new_value"])

    visit = _patient_visit(tenant)
    assert "Blood pressure" in _refused(tenant, _complete(visit, bp_diastolic=None))
    assert _save(tenant, _complete(visit)).not_taken is None


@pytest.mark.parametrize("wrong", [{"weight": "  "}, {"weight": "x" * 201}, {"chief_complaint": "Refused"}, {"mood": "Refused"}])
def test_a_reason_is_text_and_only_for_measurements(wrong):
    with pytest.raises(ValidationError):
        VitalsCreate(visit_id=uuid.uuid4(), not_taken=wrong)


def test_allergies_are_always_asked(tenant):  # noqa: F811
    _rules(tenant, {"levels": dict.fromkeys(VITALS, "hidden")})
    with pytest.raises(ValidationError):
        VitalsCreate(visit_id=uuid.uuid4(), status="completed")
    with pytest.raises(ValidationError):
        VitalRule(levels={"allergies": "hidden"})
    assert _save(tenant, VitalsCreate(visit_id=_patient_visit(tenant), known_no_allergies=True, status="completed")).status == "completed"


def test_rules_that_cannot_work_are_refused_and_changes_are_audited(tenant):  # noqa: F811
    dept = _department(tenant)
    for bad in (
        [{"department_id": uuid.uuid4()}],
        [{"age_from": 12, "age_to": 5}],
        [{"department_id": dept}, {"department_id": dept}],
        [{"department_id": dept, "age_to": 12}, {"department_id": dept, "age_from": 11}],
    ):
        with pytest.raises(HTTPException) as exc:
            _rules(tenant, *bad)
        assert exc.value.status_code == 422
    good = [{"department_id": dept}, {"department_id": dept, "age_to": 12}, {"department_id": dept, "age_from": 12, "levels": {"weight": "optional"}}, {}]
    saved = _rules(tenant, *good)
    assert _call(tenant, lambda s: get_requirements(session=s, _={}))["rules"] == saved and len(saved) == 4
    assert _run(_fetch(tenant, "SELECT 1 FROM audit_logs WHERE resource_type = 'vital_requirements'"))
    for role in ("nurse", "doctor", "receptionist"):
        assert not _allowed("PUT", "/api/v1/vitals/requirements", role)
    assert _allowed("GET", "/api/v1/vitals/requirements/{visit_id}", "nurse")


def test_migration_0141_is_reversible(tenant):  # noqa: F811
    column = "SELECT 1 FROM information_schema.columns WHERE table_schema = :s AND table_name = 'vitals' AND column_name = 'not_taken'"
    _alembic(tenant, "downgrade", "0140")
    assert _run(_fetch(tenant, column, s=tenant)) == []
    _alembic(tenant, "upgrade", "head")
    assert len(_run(_fetch(tenant, column, s=tenant))) == 1
