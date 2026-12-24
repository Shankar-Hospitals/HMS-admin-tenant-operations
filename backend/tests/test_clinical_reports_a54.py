"""A-54: clinical reports — top diagnoses, chronic registers, NABH OPD quality; doctors see only their own."""
import json
import uuid
from datetime import date, datetime, timedelta, timezone

import pytest
from fastapi import HTTPException

from app.api.v1 import queue as queue_api
from app.api.v1.clinical_reports import chronic_register, opd_quality, top_diagnoses
from app.api.v1.queue import issue_token
from app.schemas.queue import QueueTokenCreate
from app.services.tenant_provisioning import run_tenant_migrations_sync
from tests.test_facilities_a06 import _drop, _exec, _fetch, _register, _run
from tests.test_walkins_a09 import _with_session


@pytest.fixture(scope="module")
def tenant():
    schema = f"a54_{uuid.uuid4().hex[:8]}"
    _run(_register(schema))
    try:
        run_tenant_migrations_sync(schema)
        yield schema
    finally:
        _run(_drop(schema))


@pytest.fixture(autouse=True)
def _quiet(monkeypatch):
    async def _none(*_a, **_k):
        return None

    monkeypatch.setattr(queue_api.ws_manager, "broadcast", _none)
    monkeypatch.setattr(queue_api, "tenant_razorpay_keys", _none)
    monkeypatch.setattr(queue_api, "ensure_feature_enabled", _none)


ADMIN = None


def _user(schema, role="hospital_admin", sub=None):
    return {"sub": str(sub or uuid.uuid4()), "role": role, "tenant_schema": schema, "timezone": "Asia/Kolkata"}


def _call(schema, fn):
    return _run(_with_session(schema, fn))


def _department(schema, name):
    dep = uuid.uuid4()
    _run(_exec(schema, "INSERT INTO departments (id, name, is_active) VALUES (:i, :n, true)", i=dep, n=name))
    return dep


def _doctor(schema, name, department_id):
    doctor_id, user_id = uuid.uuid4(), uuid.uuid4()
    _run(_exec(schema, "INSERT INTO doctors (id, user_id, full_name, specialization, consultation_fee, department_id)"
                       " VALUES (:d, :u, :n, 'GM', 0, :dep)", d=doctor_id, u=user_id, n=name, dep=department_id))
    return doctor_id, _user(schema, "doctor", user_id)


def _patient(schema):
    pid, uhid = uuid.uuid4(), f"CR-{uuid.uuid4().hex[:8].upper()}"
    _run(_exec(schema, "INSERT INTO patients (id, uhid, first_name, last_name, gender, phone)"
                       " VALUES (:p, :u, 'Test', 'Report', 'other', '9000000054')", p=pid, u=uhid))
    return pid, uhid


def _seen(schema, patient, uhid, doctor_id, department_id, *, at, codes, wait_min=20, consult_min=10):
    """A visit created at ``at`` with a completed consultation carrying ``codes``."""
    token = _call(schema, lambda s: issue_token(QueueTokenCreate(patient_id=patient, doctor_id=doctor_id,
                                                                 queue_type="registration"),
                                                session=s, current_user=_user(schema, "receptionist")))
    started = at + timedelta(minutes=wait_min)
    done = started + timedelta(minutes=consult_min)
    _run(_exec(schema, "UPDATE visits SET status = 'CLOSED', created_at = :a, arrived_at = :a, department_id = :dep,"
                       " consultation_started_at = :s, consultation_completed_at = :c WHERE id = :v",
               a=at, dep=department_id, s=started, c=done, v=token.visit_id))
    dx = json.dumps([{"code": c, "description": f"desc {c}"} for c in codes])
    _run(_exec(schema, "INSERT INTO consultations (id, visit_id, uhid, status, diagnosis_icd10, completed_at)"
                       " VALUES (:i, :v, :u, 'completed', CAST(:dx AS jsonb), :c)",
               i=uuid.uuid4(), v=token.visit_id, u=uhid, dx=dx, c=done))
    return token.visit_id


@pytest.fixture(scope="module")
def data(tenant):
    med, card = _department(tenant, "Medicine"), _department(tenant, "Cardiology")
    dr_a, dr_a_user = _doctor(tenant, "Dr A", med)
    dr_b, dr_b_user = _doctor(tenant, "Dr B", card)
    day = datetime(2026, 11, 10, 4, 30, tzinfo=timezone.utc)   # 10:00 IST
    p1, u1 = _patient(tenant)
    p2, u2 = _patient(tenant)
    p3, u3 = _patient(tenant)
    _seen(tenant, p1, u1, dr_a, med, at=day, codes=["E11.9", "I10"], wait_min=10, consult_min=5)
    _seen(tenant, p1, u1, dr_a, med, at=day + timedelta(hours=30), codes=["E11.9"], wait_min=30, consult_min=15)  # return
    _seen(tenant, p2, u2, dr_a, med, at=day + timedelta(days=1), codes=["J06.9"], wait_min=20, consult_min=10)
    _seen(tenant, p3, u3, dr_b, card, at=day + timedelta(days=2), codes=["I10", "I25.1"], wait_min=40, consult_min=20)
    _seen(tenant, p3, u3, dr_b, card, at=day + timedelta(days=9), codes=["I10"], wait_min=40, consult_min=20)  # not a 72h return
    old, old_uhid = _patient(tenant)   # outside the period, still on the register
    _seen(tenant, old, old_uhid, dr_b, card, at=datetime(2026, 1, 5, 5, 0, tzinfo=timezone.utc), codes=["E10.1"])
    merged, merged_uhid = _patient(tenant)
    _seen(tenant, merged, merged_uhid, dr_a, med, at=day, codes=["E11.9"])
    _run(_exec(tenant, "UPDATE patients SET is_active = false, merged_into_id = :k WHERE id = :m", k=p1, m=merged))
    return dict(med=med, card=card, dr_a=dr_a, dr_a_user=dr_a_user, dr_b=dr_b, dr_b_user=dr_b_user,
                u1=u1, u2=u2, u3=u3, old_uhid=old_uhid, merged_uhid=merged_uhid)


NOV = dict(start_date=date(2026, 11, 1), end_date=date(2026, 11, 30))


def _top(tenant, user, **kw):
    params = dict(start_date=NOV["start_date"], end_date=NOV["end_date"], limit=20, group_by=None, doctor_id=None,
                  department_id=None, facility_id=None)
    params.update(kw)
    return _call(tenant, lambda s: top_diagnoses(**params, session=s, current_user=user))


def test_top_diagnoses_by_period_department_and_doctor(tenant, data):
    admin = _user(tenant)
    top = _top(tenant, admin)
    counts = {r["code"]: (r["consultations"], r["patients"]) for r in top["rows"]}
    assert counts["E11.9"] == (3, 2) and counts["I10"] == (3, 2) and counts["J06.9"] == (1, 1)
    assert "E10.1" not in counts   # January, outside the period
    assert top["completed_consultations"] == 6
    assert [r["code"] for r in top["rows"]][:2] == ["E11.9", "I10"]   # ties broken by code

    by_dep = _top(tenant, admin, group_by="department")
    cardio = [r for r in by_dep["rows"] if r["group_name"] == "Cardiology"]
    assert [(r["code"], r["consultations"]) for r in cardio] == [("I10", 2), ("I25.1", 1)]

    only_b = _top(tenant, admin, doctor_id=data["dr_b"])
    assert {r["code"] for r in only_b["rows"]} == {"I10", "I25.1"}
    assert len(_top(tenant, admin, limit=1)["rows"]) == 1

    with pytest.raises(HTTPException) as exc:
        _top(tenant, admin, start_date=date(2026, 11, 30), end_date=date(2026, 11, 1))
    assert exc.value.status_code == 422


def test_doctor_sees_only_their_own(tenant, data):
    mine = _top(tenant, data["dr_a_user"])
    assert {r["code"] for r in mine["rows"]} == {"E11.9", "I10", "J06.9"}
    with pytest.raises(HTTPException) as exc:
        _top(tenant, data["dr_a_user"], doctor_id=data["dr_b"])
    assert exc.value.status_code == 403
    with pytest.raises(HTTPException) as exc:   # a doctor login with no doctor profile
        _top(tenant, _user(tenant, "doctor"))
    assert exc.value.status_code == 403
    reg = _call(tenant, lambda s: chronic_register("hypertension", doctor_id=None, department_id=None, facility_id=None,
                                                   session=s, current_user=data["dr_b_user"]))
    assert [r["uhid"] for r in reg["rows"]] == [data["u3"]]


def test_chronic_registers(tenant, data):
    admin = _user(tenant)
    diabetes = _call(tenant, lambda s: chronic_register("diabetes", doctor_id=None, department_id=None, facility_id=None,
                                                        session=s, current_user=admin))
    uhids = {r["uhid"] for r in diabetes["rows"]}
    assert uhids == {data["u1"], data["old_uhid"]}   # merged record left out; old diagnosis kept
    [p1] = [r for r in diabetes["rows"] if r["uhid"] == data["u1"]]
    assert p1["diagnosed_visits"] == 2 and p1["codes"] == ["E11.9"] and p1["first_diagnosed_at"] < p1["last_diagnosed_at"]
    hyper = _call(tenant, lambda s: chronic_register("hypertension", doctor_id=None, department_id=None,
                                                     facility_id=None, session=s, current_user=admin))
    assert {r["uhid"] for r in hyper["rows"]} == {data["u1"], data["u3"]}
    audit = _run(_fetch(tenant, "SELECT new_value FROM audit_logs WHERE resource_type = 'chronic_register'"
                                " ORDER BY timestamp"))
    assert audit and audit[-1]["new_value"]["condition"] == "hypertension"


def test_opd_quality_indicators(tenant, data):
    admin = _user(tenant)

    def q(**kw):
        params = dict(start_date=NOV["start_date"], end_date=NOV["end_date"], doctor_id=None, department_id=None,
                      facility_id=None)
        params.update(kw)
        return _call(tenant, lambda s: opd_quality(**params, session=s, current_user=admin))

    allq = q()
    # 6 visits in November (5 seen + the merged record's visit)
    assert allq["visits"] == 6
    assert allq["waiting_time"]["count"] == 6 and allq["waiting_time"]["median_minutes"] == 25.0
    assert allq["consultation_time"]["median_minutes"] == 12.5
    assert allq["return_within_72h"] == {"returns": 1, "visits": 6, "rate_percent": 16.7}
    cardio = q(department_id=data["card"])
    assert cardio["visits"] == 2 and cardio["return_within_72h"]["returns"] == 0
    assert cardio["waiting_time"]["mean_minutes"] == 40.0
    empty = q(start_date=date(2026, 10, 1), end_date=date(2026, 10, 31))
    assert empty["visits"] == 0 and empty["return_within_72h"]["rate_percent"] is None
    assert empty["waiting_time"]["median_minutes"] is None
