"""A-61: "Waiting for test" during a consultation, and re-saving a prescription after the lab has started."""
import asyncio
import uuid

import pytest
from fastapi import HTTPException

from app.api.v1 import lab as lab_api
from app.api.v1 import prescriptions as rx_api
from app.api.v1 import visits as visits_api
from app.api.v1.lab import enter_lab_results, update_lab_order_status, verify_lab_results
from app.api.v1.prescriptions import create_prescription, get_patient_prescription_view, get_prescription
from app.api.v1.visits import call_back_from_test, list_visits, send_for_test, transition_visit_status
from app.schemas.lab import LabResultCreate
from app.schemas.prescription import PrescriptionCreate
from app.schemas.visit import SendForTest, VisitStatusUpdate
from tests.test_facilities_a06 import _alembic, _columns, _exec, _fetch, _run
from tests.test_procedure_orders_a29 import (  # noqa: F401  (tenant and _quiet are fixtures)
    _call, _done, _order, _procedure, _quiet, _user, _visit, tenant,
)


@pytest.fixture(autouse=True)
def _quiet_a61(monkeypatch):
    sent = []

    async def _record(_tenant, channel, payload):
        sent.append((channel, payload))

    for module in (visits_api, lab_api, rx_api):
        monkeypatch.setattr(module.ws_manager, "broadcast", _record)
    return sent


def _facility(schema, visit_id):
    return _run(_fetch(schema, "SELECT facility_id FROM visits WHERE id = :v", v=visit_id))[0]["facility_id"]


def _in_consultation(schema):
    visit_id, doctor = _visit(schema)
    _run(_exec(schema, "UPDATE visits SET status = 'WAITING_FOR_DOCTOR' WHERE id = :v", v=visit_id))
    _call(schema, lambda s: transition_visit_status(visit_id, VisitStatusUpdate(status="IN_CONSULTATION"),
                                                    session=s, current_user=doctor))
    return visit_id, doctor, _facility(schema, visit_id)


def _send(schema, visit_id, user, facility, note=None):
    return _call(schema, lambda s: send_for_test(visit_id, SendForTest(note=note), session=s, current_user=user,
                                                 facility_id=facility))


def _call_back(schema, visit_id, user, facility):
    return _call(schema, lambda s: call_back_from_test(visit_id, session=s, current_user=user, facility_id=facility))


def _listed(schema, doctor, visit_id):
    rows = _call(schema, lambda s: list_visits(patient_id=None, status_filter="in_consultation", department_id=None,
                                               open_only=False, session=s, current_user=doctor))
    return next(r for r in rows if r.id == visit_id)


def _lab_test(schema, name):
    test_id = uuid.uuid4()
    _run(_exec(schema, "INSERT INTO lab_test_master (id, code, name, price, is_active)"
                       " VALUES (:i, :c, :n, 100, true)", i=test_id, c=f"T{uuid.uuid4().hex[:8]}", n=name))
    return test_id


def _prescribe(schema, visit_id, doctor, facility, *tests):
    payload = PrescriptionCreate(visit_id=visit_id, medicines=[], instructions="Rest",
                                 lab_tests=[{"test_id": t} for t in tests])
    return _call(schema, lambda s: create_prescription(payload, session=s, current_user=doctor, facility_id=facility))


def _orders(schema, visit_id):
    rows = _run(_fetch(schema, "SELECT id, status, tests FROM lab_orders WHERE visit_id = :v ORDER BY ordered_at",
                       v=visit_id))
    return [(r["id"], r["status"], [t["test_name"] for t in r["tests"]]) for r in rows]


def _advance(schema, order_id, facility, *statuses):
    tech = _user(schema, "lab_technician")
    for status in statuses:
        if status == "result_ready":
            _call(schema, lambda s: enter_lab_results(order_id, LabResultCreate(results={"value": "1"}), session=s,
                                                      current_user=tech, facility_id=facility))
        elif status == "verified":
            _call(schema, lambda s: verify_lab_results(order_id, session=s, current_user=tech, facility_id=facility))
        else:
            _call(schema, lambda s: update_lab_order_status(order_id, status, session=s, current_user=tech,
                                                            facility_id=facility))


TO_VERIFIED = ("sample_pending", "sample_collected", "processing", "result_ready", "verified")


# ── Waiting for test ─────────────────────────────────────────────────────────

def test_patient_waits_then_shows_back_when_the_procedure_is_done(tenant):
    visit_id, doctor, facility = _in_consultation(tenant)
    assert _listed(tenant, doctor, visit_id).test_wait is None
    order = _order(tenant, visit_id, doctor, _procedure(tenant, "300.00"))

    _send(tenant, visit_id, doctor, facility, note="  ECG  ")
    row = _listed(tenant, doctor, visit_id)
    assert row.status == "IN_CONSULTATION"      # the clinical status does not change
    assert row.test_wait.note == "ECG" and row.test_wait.back is False
    assert [t.done for t in row.test_wait.tests] == [False]

    _done(tenant, order.id, _user(tenant, "nurse"), urgent=True, reason="Chest pain")
    row = _listed(tenant, doctor, visit_id)
    assert row.test_wait.back is True and row.test_wait.back_at is not None

    _call_back(tenant, visit_id, doctor, facility)
    assert _listed(tenant, doctor, visit_id).test_wait is None
    audit = _run(_fetch(tenant, "SELECT count(*) AS n FROM audit_logs WHERE resource_type = 'visit_test_wait'"
                                " AND visit_id = :v", v=visit_id))
    assert audit[0]["n"] == 2


def test_back_waits_for_every_test_and_for_the_lab_to_verify(tenant, _quiet_a61):
    visit_id, doctor, facility = _in_consultation(tenant)
    order = _order(tenant, visit_id, doctor, _procedure(tenant, "300.00"))
    _prescribe(tenant, visit_id, doctor, facility, _lab_test(tenant, "Troponin"))
    _send(tenant, visit_id, doctor, facility)
    lab_id = _orders(tenant, visit_id)[0][0]

    _done(tenant, order.id, _user(tenant, "nurse"), urgent=True, reason="Chest pain")
    assert _listed(tenant, doctor, visit_id).test_wait.back is False
    _advance(tenant, lab_id, facility, *TO_VERIFIED[:-1])
    assert _listed(tenant, doctor, visit_id).test_wait.back is False   # the doctor sees verified results only
    _quiet_a61.clear()
    _advance(tenant, lab_id, facility, "verified")
    wait = _listed(tenant, doctor, visit_id).test_wait
    assert wait.back is True and {t.name for t in wait.tests} >= {"Troponin"}
    assert any(channel == "visit:update" for channel, _ in _quiet_a61)   # the doctor's list refreshes at once


def test_a_test_finished_before_sending_does_not_mark_the_patient_back(tenant):
    visit_id, doctor, facility = _in_consultation(tenant)
    order = _order(tenant, visit_id, doctor, _procedure(tenant, "300.00"))
    _done(tenant, order.id, _user(tenant, "nurse"), urgent=True, reason="Chest pain")
    _send(tenant, visit_id, doctor, facility, note="X-ray outside")
    wait = _listed(tenant, doctor, visit_id).test_wait
    assert wait.back is False and wait.tests == []


def test_only_the_assigned_doctor_and_only_during_a_consultation(tenant):
    visit_id, doctor, facility = _in_consultation(tenant)
    _other_visit, other_doctor, _ = _in_consultation(tenant)
    with pytest.raises(HTTPException) as exc:
        _send(tenant, visit_id, other_doctor, facility)
    assert exc.value.status_code == 404
    with pytest.raises(HTTPException) as exc:
        _call_back(tenant, visit_id, doctor, facility)      # not waiting
    assert exc.value.status_code == 409

    waiting, waiting_doctor = _visit(tenant)                # still with the nurse
    with pytest.raises(HTTPException) as exc:
        _send(tenant, waiting, waiting_doctor, _facility(tenant, waiting))
    assert exc.value.status_code == 409


# ── Re-saving a prescription after the lab has started ───────────────────────

@pytest.mark.parametrize("steps", [TO_VERIFIED[:2], TO_VERIFIED, (*TO_VERIFIED, "completed")])
def test_resaving_keeps_a_started_lab_order(tenant, steps):
    visit_id, doctor, facility = _in_consultation(tenant)
    cbc = _lab_test(tenant, "CBC")
    _prescribe(tenant, visit_id, doctor, facility, cbc)
    order_id = _orders(tenant, visit_id)[0][0]
    _advance(tenant, order_id, facility, *steps)

    _prescribe(tenant, visit_id, doctor, facility, cbc)
    assert _orders(tenant, visit_id) == [(order_id, steps[-1], ["CBC"])]


def test_a_test_added_later_gets_its_own_order_and_both_are_read_back(tenant):
    visit_id, doctor, facility = _in_consultation(tenant)
    cbc, crp, esr = (_lab_test(tenant, n) for n in ("CBC", "CRP", "ESR"))
    _prescribe(tenant, visit_id, doctor, facility, cbc)
    first = _orders(tenant, visit_id)[0][0]
    _advance(tenant, first, facility, *TO_VERIFIED)

    _prescribe(tenant, visit_id, doctor, facility, cbc, crp)
    assert [(s, t) for _, s, t in _orders(tenant, visit_id)] == [("verified", ["CBC"]), ("ordered", ["CRP"])]
    _prescribe(tenant, visit_id, doctor, facility, cbc, esr)    # the unstarted order is edited in place
    assert [(s, t) for _, s, t in _orders(tenant, visit_id)] == [("verified", ["CBC"]), ("ordered", ["ESR"])]

    rx = _call(tenant, lambda s: get_prescription(visit_id, session=s, _=doctor))
    assert [t["test_name"] for t in rx.lab_tests] == ["CBC", "ESR"]
    view = _call(tenant, lambda s: get_patient_prescription_view(visit_id, session=s, current_user=doctor,
                                                                 facility_id=facility))
    assert [t.test_name for t in view.lab_tests] == ["CBC", "ESR"]

    _prescribe(tenant, visit_id, doctor, facility, cbc)         # the added test is taken off again
    assert [(s, t) for _, s, t in _orders(tenant, visit_id)] == [("verified", ["CBC"])]


def test_an_order_the_lab_has_not_sampled_is_edited_in_place(tenant):
    visit_id, doctor, facility = _in_consultation(tenant)
    cbc, crp = _lab_test(tenant, "CBC"), _lab_test(tenant, "CRP")
    _prescribe(tenant, visit_id, doctor, facility, cbc)
    order_id = _orders(tenant, visit_id)[0][0]
    _advance(tenant, order_id, facility, "sample_pending")
    _prescribe(tenant, visit_id, doctor, facility, crp)
    assert _orders(tenant, visit_id) == [(order_id, "sample_pending", ["CRP"])]


def test_resaving_while_the_lab_collects_the_sample_loses_neither(tenant):
    visit_id, doctor, facility = _in_consultation(tenant)
    cbc = _lab_test(tenant, "CBC")
    _prescribe(tenant, visit_id, doctor, facility, cbc)
    order_id = _orders(tenant, visit_id)[0][0]
    _advance(tenant, order_id, facility, "sample_pending")

    from tests.test_walkins_a09 import _with_session
    payload = PrescriptionCreate(visit_id=visit_id, medicines=[], instructions="Rest", lab_tests=[{"test_id": cbc}])

    async def both():
        await asyncio.gather(
            _with_session(tenant, lambda s: create_prescription(payload, session=s, current_user=doctor,
                                                                facility_id=facility)),
            _with_session(tenant, lambda s: update_lab_order_status(
                order_id, "sample_collected", session=s, current_user=_user(tenant, "lab_technician"),
                facility_id=facility)),
        )

    _run(both())
    assert _orders(tenant, visit_id) == [(order_id, "sample_collected", ["CBC"])]


def test_migration_is_reversible(tenant):
    columns = {"sent_for_test_at", "sent_for_test_note"}
    assert columns <= _run(_columns(tenant, "visits"))
    _alembic(tenant, "downgrade", "0126")
    assert not columns & _run(_columns(tenant, "visits"))
    _alembic(tenant, "upgrade", "head")
    assert columns <= _run(_columns(tenant, "visits"))
