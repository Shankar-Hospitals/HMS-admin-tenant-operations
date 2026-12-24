"""A-53: follow-up recall list — follow-up date passed, patient did not come back; reception records outcomes."""
import uuid
from datetime import date, timedelta

import pytest
from fastapi import HTTPException

from app.api.v1 import queue as queue_api
from app.api.v1.follow_up_recalls import recall_list, record_recall
from app.api.v1.queue import issue_token
from app.schemas.follow_up_recall import RecallUpdate
from app.schemas.queue import QueueTokenCreate
from app.services import follow_up_recalls as svc
from app.services.tenant_provisioning import run_tenant_migrations_sync
from tests.test_facilities_a06 import _alembic, _drop, _exec, _fetch, _register, _run
from tests.test_walkins_a09 import _with_session


@pytest.fixture(scope="module")
def tenant():
    schema = f"a53_{uuid.uuid4().hex[:8]}"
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


def _user(schema, role="receptionist"):
    return {"sub": str(uuid.uuid4()), "role": role, "tenant_schema": schema, "timezone": "Asia/Kolkata"}


def _call(schema, fn):
    return _run(_with_session(schema, fn))


def _today(schema):
    async def go(s):
        return await svc.tenant_today(s)
    return _call(schema, go)


def _doctor(schema):
    doctor_id = uuid.uuid4()
    _run(_exec(schema, "INSERT INTO doctors (id, user_id, full_name, specialization, consultation_fee)"
                       " VALUES (:d, :u, 'Dr Recall', 'GM', 0)", d=doctor_id, u=uuid.uuid4()))
    return doctor_id


def _patient(schema):
    pid, uhid = uuid.uuid4(), f"RC-{uuid.uuid4().hex[:8].upper()}"
    _run(_exec(schema, "INSERT INTO patients (id, uhid, first_name, last_name, gender, phone)"
                       " VALUES (:p, :u, 'Test', 'Recall', 'other', '9000000053')", p=pid, u=uhid))
    return pid, uhid


def _visit(schema, patient_id, doctor_id, *, days_ago, status="CLOSED"):
    token = _call(schema, lambda s: issue_token(QueueTokenCreate(patient_id=patient_id, doctor_id=doctor_id,
                                                                 queue_type="registration"),
                                                session=s, current_user=_user(schema)))
    _run(_exec(schema, "UPDATE visits SET status = :st, created_at = now() - make_interval(days => :d)"
                       " WHERE id = :v", st=status, d=days_ago, v=token.visit_id))
    return token.visit_id


def _consult(schema, visit_id, uhid, follow_up, status="completed"):
    cid = uuid.uuid4()
    _run(_exec(schema, "INSERT INTO consultations (id, visit_id, uhid, status, follow_up_date)"
                       " VALUES (:c, :v, :u, :s, :f)", c=cid, v=visit_id, u=uhid, s=status, f=follow_up))
    return cid


def _appointment(schema, patient_id, doctor_id, status, days_ahead):
    appt = uuid.uuid4()
    _run(_exec(schema, "INSERT INTO appointments (id, patient_id, uhid, doctor_id, slot_time, status, type, channel,"
                       " appt_type, slot_kind, facility_id) VALUES (:a, :p, (SELECT uhid FROM patients WHERE id = :p),"
                       " :d, now() + make_interval(days => :n), :st, 'phone', 'phone', 'opd', 'slot',"
                       " (SELECT id FROM facilities WHERE is_default))",
               a=appt, p=patient_id, d=doctor_id, n=days_ahead, st=status))
    return appt


def _list(schema, **kw):
    params = dict(date_from=None, date_to=None, doctor_id=None, department_id=None, include_closed=False)
    params.update(kw)
    return _call(schema, lambda s: recall_list(**params, session=s, current_user=_user(schema)))


def _ids(rows):
    return {r["consultation_id"] for r in rows}


def _mark(schema, cid, status, note=None, appointment_id=None, user=None):
    return _call(schema, lambda s: record_recall(cid, RecallUpdate(status=status, note=note, appointment_id=appointment_id),
                                                 session=s, current_user=user or _user(schema)))


def test_due_list_only_patients_who_did_not_come_back(tenant):
    today = _today(tenant)
    doctor = _doctor(tenant)
    other_doctor = _doctor(tenant)

    due_p, due_uhid = _patient(tenant)
    due = _consult(tenant, _visit(tenant, due_p, doctor, days_ago=10), due_uhid, today - timedelta(days=3))

    back_p, back_uhid = _patient(tenant)   # came back after the follow-up date
    back = _consult(tenant, _visit(tenant, back_p, doctor, days_ago=10), back_uhid, today - timedelta(days=3))
    _visit(tenant, back_p, doctor, days_ago=1)

    future_p, future_uhid = _patient(tenant)   # follow-up still ahead
    future = _consult(tenant, _visit(tenant, future_p, doctor, days_ago=2), future_uhid, today + timedelta(days=2))

    draft_p, draft_uhid = _patient(tenant)   # consultation not completed
    draft = _consult(tenant, _visit(tenant, draft_p, doctor, days_ago=10), draft_uhid, today - timedelta(days=3),
                     status="draft")

    booked_p, booked_uhid = _patient(tenant)   # already has an appointment booked since
    booked = _consult(tenant, _visit(tenant, booked_p, doctor, days_ago=10), booked_uhid, today - timedelta(days=3))
    _appointment(tenant, booked_p, doctor, "scheduled", 2)

    old_p, old_uhid = _patient(tenant)   # outside the default 30-day window
    old = _consult(tenant, _visit(tenant, old_p, other_doctor, days_ago=60), old_uhid, today - timedelta(days=45))

    rows = _list(tenant)
    ids = _ids(rows)
    assert due in ids
    assert not ids & {back, future, draft, booked, old}
    [row] = [r for r in rows if r["consultation_id"] == due]
    assert (row["uhid"], row["days_overdue"], row["recall_status"], row["doctor_name"]) == (due_uhid, 3, None, "Dr Recall")

    assert old in _ids(_list(tenant, date_from=today - timedelta(days=60)))
    assert _ids(_list(tenant, date_from=today - timedelta(days=60), doctor_id=other_doctor)) == {old}
    with pytest.raises(HTTPException) as exc:
        _list(tenant, date_from=today, date_to=today - timedelta(days=1))
    assert exc.value.status_code == 422


def test_outcomes_keep_or_close_the_recall_and_are_audited(tenant):
    today = _today(tenant)
    doctor = _doctor(tenant)
    pid, uhid = _patient(tenant)
    cid = _consult(tenant, _visit(tenant, pid, doctor, days_ago=8), uhid, today - timedelta(days=2))

    first = _mark(tenant, cid, "NO_ANSWER")
    assert (first.status, first.attempts) == ("NO_ANSWER", 1)
    [row] = [r for r in _list(tenant) if r["consultation_id"] == cid]
    assert (row["recall_status"], row["attempts"]) == ("NO_ANSWER", 1)

    declined = _mark(tenant, cid, "DECLINED", note="feeling better")
    assert (declined.status, declined.attempts, declined.note) == ("DECLINED", 2, "feeling better")
    assert cid not in _ids(_list(tenant))
    assert cid in _ids(_list(tenant, include_closed=True))

    audit = _run(_fetch(tenant, "SELECT old_value, new_value FROM audit_logs WHERE resource_type = 'follow_up_recall'"
                                " AND resource_id = :i ORDER BY timestamp", i=str(first.id)))
    assert [(a["old_value"]["status"], a["new_value"]["status"]) for a in audit] == [(None, "NO_ANSWER"),
                                                                                    ("NO_ANSWER", "DECLINED")]


def test_booked_links_the_patients_own_appointment_only(tenant):
    today = _today(tenant)
    doctor = _doctor(tenant)
    pid, uhid = _patient(tenant)
    cid = _consult(tenant, _visit(tenant, pid, doctor, days_ago=8), uhid, today - timedelta(days=2))
    other, _ = _patient(tenant)
    foreign_appt = _appointment(tenant, other, doctor, "cancelled", 1)
    own_appt = _appointment(tenant, pid, doctor, "cancelled", 1)
    with pytest.raises(HTTPException) as exc:
        _mark(tenant, cid, "BOOKED", appointment_id=foreign_appt)
    assert exc.value.status_code == 422
    booked = _mark(tenant, cid, "BOOKED", appointment_id=own_appt)
    assert (booked.status, booked.appointment_id) == ("BOOKED", own_appt)
    assert cid not in _ids(_list(tenant))


def test_refusals(tenant):
    with pytest.raises(HTTPException) as exc:
        _mark(tenant, uuid.uuid4(), "CALLED")
    assert exc.value.status_code == 422
    doctor = _doctor(tenant)
    pid, uhid = _patient(tenant)
    no_date = _consult(tenant, _visit(tenant, pid, doctor, days_ago=3), uhid, None)
    with pytest.raises(HTTPException) as exc:
        _mark(tenant, no_date, "CALLED")
    assert exc.value.status_code == 409
    with pytest.raises(Exception):
        RecallUpdate(status="LOST")


def test_merged_patients_are_left_out(tenant):
    today = _today(tenant)
    doctor = _doctor(tenant)
    pid, uhid = _patient(tenant)
    kept, _ = _patient(tenant)
    cid = _consult(tenant, _visit(tenant, pid, doctor, days_ago=8), uhid, today - timedelta(days=2))
    _run(_exec(tenant, "UPDATE patients SET is_active = false, merged_into_id = :k WHERE id = :p", k=kept, p=pid))
    assert cid not in _ids(_list(tenant))


def test_migration_is_reversible():
    schema = f"a53m_{uuid.uuid4().hex[:8]}"
    _run(_register(schema))
    try:
        _alembic(schema, "upgrade", "head")
        _alembic(schema, "downgrade", "0125")
        assert _run(_fetch(schema, "SELECT to_regclass('follow_up_recalls') AS t")) == [{"t": None}]
        _alembic(schema, "upgrade", "head")
    finally:
        _run(_drop(schema))
