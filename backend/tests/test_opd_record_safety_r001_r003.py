"""HMS-R001, R002, R003: visit states, prescriptions and clinical writes after the 27 Dec 2026 review (PostgreSQL).

* staff cannot move a visit through its states by hand; only "call in" is left, for the assigned doctor or an admin;
* only the assigned doctor writes notes and prescriptions; a colleague takes the visit over with a reason first;
* a completed prescription is locked; an amendment needs a reason, keeps every version and is refused while the
  pharmacy works on the order or after it has handed medicine out.
"""
import asyncio
import uuid

import pytest
from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.api.v1 import consultations as consultations_api
from app.api.v1 import prescriptions as rx_api
from app.api.v1 import visits as visits_api
from app.api.v1.consultations import create_consultation, update_consultation
from app.api.v1.prescriptions import create_prescription, list_prescription_versions, update_prescription
from app.api.v1.visits import hand_over_visit, list_visits_to_cover, transition_visit_status
from app.models.tenant.visit import VisitStatus
from app.schemas.consultation import ConsultationCreate, ConsultationUpdate
from app.schemas.prescription import PrescriptionCreate, PrescriptionUpdate
from app.schemas.visit import VisitHandOver, VisitStatusUpdate
from app.services.pharmacy_dispensing import start_pharmacy_dispense
from app.services.tenant_provisioning import run_tenant_migrations_sync
from tests.test_consultation_versions_a47 import _call, _staff, _visit_in_consultation
from tests.test_facilities_a06 import _alembic, _drop, _engine, _exec, _fetch, _register, _run
from tests.test_reception_payments_a29b import _allowed


@pytest.fixture(scope="module")
def tenant():
    schema = f"r002_{uuid.uuid4().hex[:8]}"
    tenant_id = _run(_register(schema))
    users: list[uuid.UUID] = []
    try:
        run_tenant_migrations_sync(schema)
        [fac] = _run(_fetch(schema, "SELECT id FROM facilities WHERE is_default"))
        department, other = uuid.uuid4(), uuid.uuid4()
        for dept_id, name in ((department, "General Medicine"), (other, "Dermatology")):
            _run(_exec(schema, "INSERT INTO departments (id, name, is_active) VALUES (:i, :n, true)", i=dept_id, n=name))
        yield {"schema": schema, "facility": fac["id"], "users": users, "tenant_id": tenant_id,
               "department": department, "other_department": other}
    finally:
        for user_id in users:
            _run(_exec(schema, "DELETE FROM public.users WHERE id = :u", u=user_id))
        _run(_drop(schema))


@pytest.fixture(autouse=True)
def _quiet(monkeypatch):
    async def _none(*_a, **_k):
        return None
    for module in (consultations_api, rx_api, visits_api):
        monkeypatch.setattr(module.ws_manager, "broadcast", _none)


def _visit(t, status="IN_CONSULTATION"):
    visit_id, doctor = _visit_in_consultation(t)
    _run(_exec(t["schema"], "UPDATE doctors SET department_id = :d WHERE user_id = :u",
               d=t["department"], u=uuid.UUID(doctor["sub"])))
    _run(_exec(t["schema"], "UPDATE visits SET department_id = :d, status = :s WHERE id = :v",
               d=t["department"], s=status, v=visit_id))
    return visit_id, doctor


def _colleague(t, department="department"):
    user = _staff(t, "doctor", "Dr Colleague")
    _run(_exec(t["schema"], "INSERT INTO doctors (id, user_id, full_name, specialization, department_id)"
                            " VALUES (:d, :u, 'Dr Colleague', 'GM', :dep)",
               d=uuid.uuid4(), u=uuid.UUID(user["sub"]), dep=t[department]))
    return user


def _status(t, visit_id):
    return _run(_fetch(t["schema"], "SELECT status FROM visits WHERE id = :v", v=visit_id))[0]["status"]


def _med(name="Paracetamol", quantity="10"):
    return {"medicine": name, "is_free_text": True, "free_text_reason": "Test", "dose": "1", "frequency": "OD",
            "duration": "5 days", "quantity": quantity}


def _prescribe(t, visit_id, doctor, *meds, instructions="Rest"):
    return _call(t, lambda s: create_prescription(
        PrescriptionCreate(visit_id=visit_id, medicines=list(meds), instructions=instructions), session=s,
        current_user=doctor, facility_id=t["facility"]))


def _patch(t, visit_id, user, **changes):
    return _call(t, lambda s: update_prescription(visit_id, PrescriptionUpdate(**changes), session=s, current_user=user))


def _completed(t, *meds):
    visit_id, doctor = _visit(t)
    _call(t, lambda s: create_consultation(ConsultationCreate(visit_id=visit_id, chief_complaint="Fever"),
                                           session=s, current_user=doctor))
    _prescribe(t, visit_id, doctor, *(meds or (_med(),)))
    _call(t, lambda s: update_consultation(visit_id, ConsultationUpdate(status="completed"), session=s, current_user=doctor))
    assert _status(t, visit_id) == "CLOSED"
    return visit_id, doctor


def _refused(code, fn):
    with pytest.raises(HTTPException) as exc:
        fn()
    assert exc.value.status_code == code, exc.value.detail
    return exc.value.detail


def _versions(t, visit_id, user):
    return _call(t, lambda s: list_prescription_versions(visit_id, session=s, _=user))


# ── R001: visit states ───────────────────────────────────────────────────────

@pytest.mark.parametrize("role,allowed", [("doctor", True), ("hospital_admin", True), ("receptionist", False),
                                          ("nurse", False), ("billing_officer", False), ("pharmacist", False)])
def test_only_doctor_and_admin_reach_the_status_route(role, allowed):
    assert _allowed("PATCH", "/api/v1/visits/{visit_id}/status", role) is allowed


@pytest.mark.parametrize("role", ["doctor", "hospital_admin"])
@pytest.mark.parametrize("target", [s for s in VisitStatus if s != VisitStatus.IN_CONSULTATION])
def test_no_other_state_can_be_set_by_hand(tenant, role, target):
    visit_id, doctor = _visit(tenant)
    user = doctor if role == "doctor" else _staff(tenant, role, "Admin")
    _refused(409, lambda: _call(tenant, lambda s: transition_visit_status(
        visit_id, VisitStatusUpdate(status=target), session=s, current_user=user)))
    assert _status(tenant, visit_id) == "IN_CONSULTATION"


def test_the_assigned_doctor_calls_the_patient_in_and_the_audit_names_the_real_role(tenant):
    visit_id, doctor = _visit(tenant, "WAITING_FOR_DOCTOR")
    call_in = lambda user: _call(tenant, lambda s: transition_visit_status(   # noqa: E731
        visit_id, VisitStatusUpdate(status="IN_CONSULTATION"), session=s, current_user=user))
    _refused(403, lambda: call_in(_colleague(tenant)))
    assert call_in(doctor).status == "IN_CONSULTATION"
    [row] = _run(_fetch(tenant["schema"], "SELECT role, user_id FROM audit_logs WHERE resource_type = 'visit_state'"
                                          " AND visit_id = :v", v=visit_id))
    assert row == {"role": "doctor", "user_id": uuid.UUID(doctor["sub"])}


def test_a_patient_still_with_the_nurse_cannot_be_called_in(tenant):
    visit_id, doctor = _visit(tenant, "IN_PRE_VITAL")
    _refused(400, lambda: _call(tenant, lambda s: transition_visit_status(
        visit_id, VisitStatusUpdate(status="IN_CONSULTATION"), session=s, current_user=doctor)))


# ── R003: assigned doctor and hand-over ──────────────────────────────────────

def test_another_doctor_cannot_edit_amend_or_prescribe(tenant):
    visit_id, doctor = _visit(tenant)
    other = _colleague(tenant)
    _call(tenant, lambda s: create_consultation(ConsultationCreate(visit_id=visit_id, chief_complaint="Fever"),
                                                session=s, current_user=doctor))
    _prescribe(tenant, visit_id, doctor, _med())
    edit = lambda **c: _call(tenant, lambda s: update_consultation(   # noqa: E731
        visit_id, ConsultationUpdate(**c), session=s, current_user=other))
    _refused(403, lambda: edit(notes="not mine"))
    _refused(403, lambda: _patch(tenant, visit_id, other, medicines=[_med("Other")]))
    _refused(404, lambda: _prescribe(tenant, visit_id, other, _med("Other")))
    _call(tenant, lambda s: update_consultation(visit_id, ConsultationUpdate(status="completed"), session=s,
                                                current_user=doctor))
    _refused(403, lambda: edit(status="amended", amendment_reason="not mine", notes="x"))
    _refused(403, lambda: _patch(tenant, visit_id, other, instructions="x", amendment_reason="not mine"))


def _hand_over(t, visit_id, user, reason="ON_LEAVE", doctor_id=None, note="Leave from today"):
    return _call(t, lambda s: hand_over_visit(visit_id, VisitHandOver(doctor_id=doctor_id, reason=reason, note=note), session=s,
                                              current_user=user, facility_id=t["facility"]))


def _doctor_id(t, user):
    return _run(_fetch(t["schema"], "SELECT id FROM doctors WHERE user_id = :u", u=uuid.UUID(user["sub"])))[0]["id"]


def test_a_colleague_takes_the_visit_over_with_a_reason_and_then_works_on_it(tenant):
    visit_id, doctor = _visit(tenant)
    _call(tenant, lambda s: create_consultation(ConsultationCreate(visit_id=visit_id, chief_complaint="Fever"),
                                                session=s, current_user=doctor))
    colleague = _colleague(tenant)
    cover = lambda user: [v.id for v in _call(tenant, lambda s: list_visits_to_cover(   # noqa: E731
        session=s, current_user=user, facility_id=tenant["facility"]))]
    assert visit_id in cover(colleague) and visit_id not in cover(doctor)
    assert visit_id not in cover(_colleague(tenant, "other_department"))

    assert _hand_over(tenant, visit_id, colleague).doctor_name == "Dr Colleague"
    _call(tenant, lambda s: update_consultation(visit_id, ConsultationUpdate(notes="seen by colleague"), session=s,
                                                current_user=colleague))
    _prescribe(tenant, visit_id, colleague, _med())
    _refused(403, lambda: _call(tenant, lambda s: update_consultation(
        visit_id, ConsultationUpdate(notes="back again"), session=s, current_user=doctor)))
    [row] = _run(_fetch(tenant["schema"], "SELECT reason, old_value, new_value FROM audit_logs"
                                          " WHERE action = 'HAND_OVER' AND visit_id = :v", v=visit_id))
    assert row["reason"] == "ON_LEAVE" and row["new_value"]["note"] == "Leave from today"
    assert row["old_value"]["doctor_id"] == str(_doctor_id(tenant, doctor))
    assert row["new_value"]["doctor_id"] == str(_doctor_id(tenant, colleague))


def test_hand_over_limits(tenant):
    visit_id, doctor = _visit(tenant)
    colleague, third = _colleague(tenant), _colleague(tenant)
    outsider = _colleague(tenant, "other_department")
    _refused(409, lambda: _hand_over(tenant, visit_id, outsider))                                   # other department
    _refused(403, lambda: _hand_over(tenant, visit_id, colleague, doctor_id=_doctor_id(tenant, third)))
    with pytest.raises(ValidationError):   # a review by a colleague is not a hand-over
        VisitHandOver(reason="Second opinion")
    _refused(403, lambda: _hand_over(tenant, visit_id, doctor, doctor_id=_doctor_id(tenant, colleague)))   # not given away
    _refused(409, lambda: _hand_over(tenant, visit_id, doctor))                                     # already theirs
    admin = _staff(tenant, "hospital_admin", "Admin")
    _refused(422, lambda: _hand_over(tenant, visit_id, admin))
    _hand_over(tenant, visit_id, admin, doctor_id=_doctor_id(tenant, colleague))
    _hand_over(tenant, visit_id, third, reason="UNAVAILABLE", note=None)
    completed, owner = _completed(tenant)
    _refused(409, lambda: _hand_over(tenant, completed, colleague))
    assert not _allowed("POST", "/api/v1/visits/{visit_id}/hand-over", "receptionist")


# ── R002: locked prescriptions ───────────────────────────────────────────────

def test_a_prescription_is_edited_freely_until_completion(tenant):
    visit_id, doctor = _visit(tenant)
    _prescribe(tenant, visit_id, doctor, _med())
    assert _patch(tenant, visit_id, doctor, medicines=[_med("Ibuprofen")]).items[0].medicine == "Ibuprofen"
    _prescribe(tenant, visit_id, doctor, _med("Cetirizine"))
    assert _versions(tenant, visit_id, doctor) == []


def test_a_completed_prescription_changes_only_by_an_amendment_that_keeps_versions(tenant):
    visit_id, doctor = _completed(tenant)
    _refused(409, lambda: _prescribe(tenant, visit_id, doctor, _med("Dolo", "5")))
    _refused(422, lambda: _patch(tenant, visit_id, doctor, medicines=[_med("Dolo", "5")]))
    _refused(422, lambda: _patch(tenant, visit_id, doctor, medicines=[_med("Dolo", "5")], amendment_reason="  "))

    amended = _patch(tenant, visit_id, doctor, medicines=[_med("Dolo", "5")], amendment_reason="Wrong strength chosen")
    assert [i.medicine for i in amended.items] == ["Dolo"] and amended.version == 2
    _patch(tenant, visit_id, doctor, instructions="Drink water", amendment_reason="Advice added")
    first, second, third = _versions(tenant, visit_id, doctor)
    assert [v.version for v in (first, second, third)] == [1, 2, 3]
    assert (first.medicines[0]["medicine"], first.medicines[0]["quantity"], first.reason) == ("Paracetamol", "10", None)
    assert (second.medicines[0]["medicine"], second.reason, second.created_by_name) == ("Dolo", "Wrong strength chosen", "Dr Original")
    assert third.instructions == "Drink water" and third.medicines == second.medicines and first.instructions == "Rest"
    [snapshot] = _run(_fetch(tenant["schema"], "SELECT snapshot_json AS s FROM prescription_document_requests"
                                               " WHERE visit_id = :v", v=visit_id))
    assert "Dolo" in str(snapshot["s"]) and "Paracetamol" not in str(snapshot["s"])


def _order(t, visit_id, status="pending"):
    """The pharmacy's order for the visit, as created when the patient reaches the pharmacy."""
    [rx] = _run(_fetch(t["schema"], "SELECT id, uhid FROM prescriptions WHERE visit_id = :v", v=visit_id))
    queue_id = uuid.uuid4()
    _run(_exec(t["schema"], "INSERT INTO pharmacy_queue (id, prescription_id, uhid, status) VALUES (:i, :p, :u, :s)",
               i=queue_id, p=rx["id"], u=rx["uhid"], s=status))
    return queue_id


def _location(t):
    location_id = uuid.uuid4()
    _run(_exec(t["schema"], "INSERT INTO pharmacy_locations (id, tenant_id, facility_id, location_code,"
                            " location_name, location_type, active) VALUES (:i, :t, :f, :c, 'Main', 'PHARMACY', true)",
               i=location_id, t=t["tenant_id"], f=t["facility"], c=uuid.uuid4().hex[:8]))
    return location_id


def _start(t, queue_id, location_id):
    async def go(s):
        dispense = await start_pharmacy_dispense(
            s, queue_id=queue_id, tenant_id=uuid.UUID(str(t["tenant_id"])), facility_id=t["facility"],
            pharmacy_location_id=location_id, started_by=uuid.uuid4())
        await s.commit()
        return dispense.id
    return go


def test_medicines_cannot_be_amended_while_the_pharmacy_works_on_the_order_or_after(tenant):
    visit_id, doctor = _completed(tenant)
    queue_id = _order(tenant, visit_id)
    dispense_id = _call(tenant, _start(tenant, queue_id, _location(tenant)))
    change = lambda: _patch(tenant, visit_id, doctor, medicines=[_med("Dolo")], amendment_reason="Wrong strength")   # noqa: E731
    assert "Ask the pharmacy to cancel" in _refused(409, change)
    _patch(tenant, visit_id, doctor, instructions="Rest more", amendment_reason="Advice added")   # words are allowed
    _run(_exec(tenant["schema"], "UPDATE pharmacy_dispenses SET status = 'CONFIRMED' WHERE id = :d", d=dispense_id))
    assert "already completed" in _refused(409, change)


def test_after_the_pharmacy_cancels_an_amendment_reopens_the_order_and_keeps_the_old_lines(tenant):
    visit_id, doctor = _completed(tenant)
    queue_id = _order(tenant, visit_id)
    dispense_id = _call(tenant, _start(tenant, queue_id, _location(tenant)))
    [old] = _run(_fetch(tenant["schema"], "SELECT i.id FROM prescription_items i JOIN prescriptions p"
                                          " ON p.id = i.prescription_id WHERE p.visit_id = :v", v=visit_id))
    _run(_exec(tenant["schema"], "INSERT INTO pharmacy_dispense_items (id, dispense_id, prescription_item_id,"
                                 " prescribed_name_snapshot, prescribed_quantity, internal_requested_quantity,"
                                 " internal_confirmed_quantity, outside_purchase_quantity, substitution_flag,"
                                 " no_substitution_applied, status) VALUES (:i, :d, :p, 'Paracetamol', 10, 0, 0, 0,"
                                 " false, false, 'PENDING')", i=uuid.uuid4(), d=dispense_id, p=old["id"]))
    _run(_exec(tenant["schema"], "UPDATE pharmacy_dispenses SET status = 'CANCELLED' WHERE id = :d", d=dispense_id))
    _run(_exec(tenant["schema"], "UPDATE pharmacy_queue SET status = 'cancelled' WHERE id = :q", q=queue_id))

    amended = _patch(tenant, visit_id, doctor, medicines=[_med("Dolo")], amendment_reason="Out of stock")
    assert [i.medicine for i in amended.items] == ["Dolo"]
    [queue] = _run(_fetch(tenant["schema"], "SELECT status FROM pharmacy_queue WHERE id = :q", q=queue_id))
    assert queue["status"] == "pending"
    [kept] = _run(_fetch(tenant["schema"], "SELECT superseded_at FROM prescription_items WHERE id = :i", i=old["id"]))
    assert kept["superseded_at"] is not None


def test_amending_and_dispensing_at_once_never_dispenses_the_old_medicines(tenant):
    location_id = _location(tenant)
    outcomes = set()
    for attempt in range(6):
        visit_id, doctor = _completed(tenant)
        queue_id = _order(tenant, visit_id)

        async def go():
            engine = _engine(tenant["schema"])
            make = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

            async def amend():
                await asyncio.sleep(0.004 * (attempt % 3))
                async with make() as s:
                    return await update_prescription(visit_id, PrescriptionUpdate(
                        medicines=[_med("Dolo")], amendment_reason="Wrong strength"), session=s, current_user=doctor)

            async def start():
                async with make() as s:
                    return await _start(tenant, queue_id, location_id)(s)
            try:
                return await asyncio.gather(amend(), start(), return_exceptions=True)
            finally:
                await engine.dispose()
        amended, dispense_id = _run(go())
        assert isinstance(dispense_id, uuid.UUID), dispense_id
        [row] = _run(_fetch(tenant["schema"], "SELECT d.prescription_version AS dispensed, p.version AS current"
                                              " FROM pharmacy_dispenses d JOIN prescriptions p ON p.id = d.prescription_id"
                                              " WHERE d.id = :d", d=dispense_id))
        assert row["dispensed"] == row["current"]
        if isinstance(amended, Exception):
            assert isinstance(amended, HTTPException) and amended.status_code == 409
        outcomes.add(isinstance(amended, Exception))
    assert outcomes


def test_migration_0128_backfills_completed_visits_and_is_reversible():
    schema = f"r002m_{uuid.uuid4().hex[:8]}"
    _run(_register(schema))
    try:
        _alembic(schema, "upgrade", "0127")
        [fac] = _run(_fetch(schema, "SELECT id FROM facilities WHERE is_default"))
        patient_id = uuid.uuid4()
        _run(_exec(schema, "INSERT INTO patients (id, uhid, first_name, last_name, gender, phone)"
                           " VALUES (:p, 'M-1', 'Mig', 'Ration', 'male', '9000000048')", p=patient_id))
        for status in ("CLOSED", "IN_CONSULTATION"):
            visit_id = uuid.uuid4()
            _run(_exec(schema, "INSERT INTO visits (id, facility_id, patient_id, uhid, status) VALUES (:v, :f, :p, 'M-1', :s)",
                       v=visit_id, f=fac["id"], p=patient_id, s=status))
            _run(_exec(schema, "INSERT INTO prescriptions (id, visit_id, uhid, status, version, medicines, instructions)"
                               " VALUES (:i, :v, 'M-1', 'finalized', 1, CAST('[{\"medicine\": \"Old\"}]' AS jsonb), :s)",
                       i=uuid.uuid4(), v=visit_id, s=status))
        _alembic(schema, "upgrade", "0128")
        [row] = _run(_fetch(schema, "SELECT version, snapshot, created_by FROM prescription_versions"))
        assert row == {"version": 1, "snapshot": {"medicines": [{"medicine": "Old"}], "instructions": "CLOSED"}, "created_by": None}
        _alembic(schema, "downgrade", "0127")
        assert _run(_fetch(schema, "SELECT to_regclass('prescription_versions') AS t")) == [{"t": None}]
        _alembic(schema, "upgrade", "head")
    finally:
        _run(_drop(schema))
