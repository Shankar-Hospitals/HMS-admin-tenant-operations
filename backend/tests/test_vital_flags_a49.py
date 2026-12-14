"""A-49: abnormal vitals flags (advisory), hospital ranges, impossible values, queue exposure and events."""
import uuid
from datetime import date

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from app.api.v1 import vitals as vitals_api
from app.api.v1.queue import list_queue
from app.api.v1.visits import get_visit, list_visits
from app.schemas.vitals import VitalBounds, VitalFlagRanges, VitalsCreate
from app.services import vital_flags
from app.services.tenant_provisioning import run_tenant_migrations_sync
from tests.test_facilities_a06 import _drop, _exec, _fetch, _register, _run
from tests.test_walkins_a09 import _with_session

D = vital_flags.DEFAULT_RANGES


@pytest.fixture(scope="module")
def tenant():
    schema = f"a49_{uuid.uuid4().hex[:8]}"
    _run(_register(schema, hospital="A49 Hospital"))
    try:
        run_tenant_migrations_sync(schema)
        yield schema
    finally:
        _run(_drop(schema))


@pytest.fixture
def broadcasts(monkeypatch):
    sent = []

    async def capture(tenant, channel, payload):
        sent.append((tenant, channel, payload))

    monkeypatch.setattr(vitals_api.ws_manager, "broadcast", capture)
    return sent


def _call(schema, fn):
    return _run(_with_session(schema, fn))


def _user(schema, role):
    return {"sub": str(uuid.uuid4()), "role": role, "tenant_schema": schema, "timezone": "Asia/Kolkata"}


def _visit(schema, status="WAITING_FOR_NURSE"):
    patient_id, visit_id = uuid.uuid4(), uuid.uuid4()
    uhid = f"VF-{uuid.uuid4().hex[:8]}"
    _run(_exec(schema, "INSERT INTO patients (id, uhid, first_name, last_name, gender, phone)"
                       " VALUES (:p, :u, 'Test', 'Vitals', 'male', '9000000049')", p=patient_id, u=uhid))
    _run(_exec(schema, "INSERT INTO visits (id, facility_id, patient_id, uhid, status)"
                       " VALUES (:v, (SELECT id FROM facilities WHERE is_default), :p, :u, :s)",
               v=visit_id, p=patient_id, u=uhid, s=status))
    return visit_id, patient_id, uhid


def _complete(visit_id, **overrides):
    values = dict(temperature=37.0, pulse=80, respiratory_rate=16, bp_systolic=120, bp_diastolic=80, spo2=98,
                  pain_score=1, height=170.0, weight=70.0, blood_glucose=100.0, chief_complaint="Cough",
                  known_no_allergies=True, general_condition="Stable", level_of_consciousness="Alert",
                  nurse_notes="Seen", status="completed")
    values.update(overrides)
    return VitalsCreate(visit_id=visit_id, **values)


def _fields(flags):
    return {(f["field"], f["direction"]) for f in flags}


# ── default boundaries ────────────────────────────────────────────────────────

@pytest.mark.parametrize("field, flagged, normal, direction", [
    ("spo2", 91, 92, "low"),
    ("bp_systolic", 180, 179, "high"),
    ("bp_systolic", 89, 90, "low"),
    ("bp_diastolic", 110, 109, "high"),
    ("pulse", 121, 120, "high"),
    ("pulse", 49, 50, "low"),
    ("temperature", 39.0, 38.9, "high"),
    ("respiratory_rate", 25, 24, "high"),
    ("respiratory_rate", 9, 10, "low"),
    ("blood_glucose", 69.0, 70.0, "low"),
    ("blood_glucose", 300.5, 300.0, "high"),
])
def test_each_default_boundary(field, flagged, normal, direction):
    [flag] = vital_flags.compute_flags({field: flagged}, D)
    assert (flag["field"], flag["direction"]) == (field, direction)
    assert vital_flags.compute_flags({field: normal}, D) == []


def test_flag_content_and_untracked_fields():
    [flag] = vital_flags.compute_flags({"spo2": 88, "pain_score": 10, "weight": 140.0}, D)
    assert flag == {"field": "spo2", "label": "SpO2", "value": 88, "unit": "%", "direction": "low", "limit": 92,
                    "text": "SpO2 88 %, below 92"}
    assert vital_flags.compute_flags({"temperature": 39.04}, D)[0]["value"] == 39.0   # compared at 0.1 °C


# ── impossible values ─────────────────────────────────────────────────────────

@pytest.mark.parametrize("values", [
    {"spo2": 101}, {"pulse": 0}, {"temperature": 50.0}, {"bp_systolic": 350},
    {"bp_systolic": 90, "bp_diastolic": 95},        # diastolic must be below systolic
    {"bp_systolic": 100, "bp_diastolic": 100},
])
def test_physiologically_impossible_values_are_rejected(values):
    with pytest.raises(ValidationError):
        VitalsCreate(visit_id=uuid.uuid4(), **values)


# ── hospital ranges ───────────────────────────────────────────────────────────

def test_hospital_overrides_a_range_and_admin_only(tenant):
    admin = _user(tenant, "hospital_admin")
    route = next(r for r in vitals_api.router.routes if r.path == "/flag-ranges" and "PUT" in r.methods)
    [check] = [d.call for d in route.dependant.dependencies if d.name == "current_user"]
    for role in ("nurse", "doctor", "receptionist"):
        with pytest.raises(HTTPException):
            _run(check(current_user={"role": role}))

    with pytest.raises(HTTPException) as exc:
        _call(tenant, lambda s: vitals_api.set_flag_ranges(VitalFlagRanges(ranges={"spo2": VitalBounds(low=95, high=90)}),
                                                           session=s, current_user=admin))
    assert exc.value.status_code == 422
    with pytest.raises(HTTPException):
        _call(tenant, lambda s: vitals_api.set_flag_ranges(VitalFlagRanges(ranges={"height": VitalBounds(low=100)}),
                                                           session=s, current_user=admin))

    out = _call(tenant, lambda s: vitals_api.set_flag_ranges(
        VitalFlagRanges(ranges={"spo2": VitalBounds(low=94), "pulse": VitalBounds(high=None)}),
        session=s, current_user=admin))
    assert out["ranges"]["spo2"] == {"low": 94.0, "high": None}
    assert out["ranges"]["pulse"] == {"low": 50, "high": None}           # high bound turned off, low kept
    assert out["ranges"]["bp_systolic"] == D["bp_systolic"]             # untouched vitals keep the defaults

    nurse = _user(tenant, "nurse")
    ranges = _call(tenant, lambda s: vitals_api.get_flag_ranges(session=s, _=nurse))["ranges"]
    assert vital_flags.compute_flags({"spo2": 93, "pulse": 150}, ranges)[0]["field"] == "spo2"
    assert len(vital_flags.compute_flags({"spo2": 93, "pulse": 150}, ranges)) == 1

    _call(tenant, lambda s: vitals_api.set_flag_ranges(VitalFlagRanges(ranges={}), session=s, current_user=admin))
    assert _call(tenant, lambda s: vitals_api.get_flag_ranges(session=s, _=nurse))["ranges"] == D


# ── vitals, queue APIs and events ─────────────────────────────────────────────

def test_completing_critical_vitals_flags_queues_and_emits_events(tenant, broadcasts):
    nurse, admin = _user(tenant, "nurse"), _user(tenant, "hospital_admin")
    visit_id, _, uhid = _visit(tenant)
    _run(_exec(tenant, "INSERT INTO queue_tokens (id, patient_id, uhid, token_no, token_scope, token_date, queue_type,"
                       " priority, status, visit_id) VALUES (:t, (SELECT patient_id FROM visits WHERE id = :v), :u,"
                       " 7, 'test', :d, 'opd', 'normal', 'checked_in', :v)",
               t=uuid.uuid4(), v=visit_id, u=uhid, d=date.today()))

    saved = _call(tenant, lambda s: vitals_api.record_vitals(_complete(visit_id, spo2=88, bp_systolic=190),
                                                             session=s, current_user=nurse))
    assert _fields(saved.flags) == {("spo2", "low"), ("bp_systolic", "high")}
    assert saved.status == "completed"                                   # advisory: never blocks completion

    [visit] = [v for v in _call(tenant, lambda s: list_visits(
        patient_id=None, status_filter="WAITING_FOR_DOCTOR", department_id=None, open_only=False,
        session=s, current_user=admin)) if v.id == visit_id]
    assert _fields(visit.vital_flags) == {("spo2", "low"), ("bp_systolic", "high")}
    detail = _call(tenant, lambda s: get_visit(visit_id, session=s, _=admin))
    assert _fields(detail.vital_flags) == {("spo2", "low"), ("bp_systolic", "high")}
    [token] = [t for t in _call(tenant, lambda s: list_queue(queue_type=None, department_id=None, status_filter=None,
                                                              session=s, _=admin)) if t.visit_id == visit_id]
    assert _fields(token.vital_flags) == {("spo2", "low"), ("bp_systolic", "high")}
    fetched = _call(tenant, lambda s: vitals_api.get_vitals(visit_id, session=s, _=nurse))
    assert _fields(fetched.flags) == {("spo2", "low"), ("bp_systolic", "high")}

    [event] = _run(_fetch(tenant, "SELECT event_type, payload FROM outbox_events WHERE aggregate_id = :v",
                          v=str(visit_id)))
    assert event["event_type"] == "vitals.critical"
    assert {(f["field"], f["direction"]) for f in event["payload"]["flags"]} == {("spo2", "low"), ("bp_systolic", "high")}
    critical = [p for (_, channel, p) in broadcasts if p.get("event") == "critical_vitals"]
    assert len(critical) == 1 and critical[0]["visit_id"] == str(visit_id)
    assert all(t == tenant for (t, _, _) in broadcasts)


def test_normal_or_draft_vitals_emit_no_critical_event(tenant, broadcasts):
    nurse = _user(tenant, "nurse")
    normal_visit, _, _ = _visit(tenant)
    _call(tenant, lambda s: vitals_api.record_vitals(_complete(normal_visit), session=s, current_user=nurse))
    draft_visit, _, _ = _visit(tenant)
    draft = _call(tenant, lambda s: vitals_api.record_vitals(
        VitalsCreate(visit_id=draft_visit, spo2=85, status="draft"), session=s, current_user=nurse))
    assert _fields(draft.flags) == {("spo2", "low")}                      # shown while still a draft
    rows = _run(_fetch(tenant, "SELECT count(*) AS n FROM outbox_events WHERE event_type = 'vitals.critical'"
                               " AND aggregate_id IN (:a, :b)", a=str(normal_visit), b=str(draft_visit)))
    assert rows == [{"n": 0}]
    assert not [p for (_, _, p) in broadcasts if p.get("event") == "critical_vitals"]
