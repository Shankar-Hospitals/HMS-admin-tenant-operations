"""HMS-R008: the routing screen finds patients by name, phone, UHID or token and offers only what the user may do."""
import uuid

import pytest
from fastapi import HTTPException, Response

from app.api.v1.routing import list_route_steps, present_route_step, start_route_step
from app.schemas.patient_route import RoutePresentationRequest
from app.services.patient_routing import allowed_actions
from tests.test_billing_carryovers_a50 import _call, _user, tenant  # noqa: F401
from tests.test_facilities_a06 import _exec, _run


def _patient(tenant, first, last, phone, token, *steps, doctor=None, age="0 days"):  # noqa: F811
    """A closed visit with route ``steps`` of (destination, status). Returns {destination: step id}."""
    schema, facility, _ = tenant
    p, v, r = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    uhid = f"RT-{p.hex[:8]}"
    _run(_exec(schema, "INSERT INTO patients (id, uhid, first_name, last_name, gender, phone) VALUES (:p, :u, :f, :l, 'other', :n)",
               p=p, u=uhid, f=first, l=last, n=phone))
    _run(_exec(schema, "INSERT INTO visits (id, facility_id, patient_id, uhid, doctor_id, status) VALUES (:v, :f, :p, :u, :d, 'CLOSED')",
               v=v, f=facility, p=p, u=uhid, d=doctor))
    _run(_exec(schema, "INSERT INTO queue_tokens (id, patient_id, uhid, visit_id, queue_type, token_date, token_scope, token_no, priority, status, issued_at)"
                       " VALUES (:i, :p, :u, :v, 'opd', CURRENT_DATE, :k, :n, 'normal', 'completed', now())",
               i=uuid.uuid4(), p=p, u=uhid, v=v, k=p.hex[:12], n=token))
    _run(_exec(schema, "INSERT INTO patient_routes (id, visit_id, patient_id, uhid, facility_id, status, version) VALUES (:r, :v, :p, :u, :f, 'AWAITING_PATIENT', 1)",
               r=r, v=v, p=p, u=uhid, f=facility))
    ids = {}
    for destination, status in steps:
        ids[destination] = uuid.uuid4()
        _run(_exec(schema, "INSERT INTO patient_route_steps (id, route_id, visit_id, destination, status, late_presentation, version, presentation_deadline_at, created_at)"
                           f" VALUES (:i, :r, :v, :d, :s, false, 1, now(), now() - interval '{age}')", i=ids[destination], r=r, v=v, d=destination, s=status))
    return ids


def _list(tenant, user, **kw):  # noqa: F811
    args = {"destination": None, "status": None, "tab": None, "q": None, "page": 1, "page_size": 100, "response": Response(), **kw}
    return _call(tenant, lambda s: list_route_steps(session=s, current_user=user, facility_id=uuid.UUID(user["facility_id"]), **args))


def test_tabs_show_todays_steps_and_departments_see_patients_on_their_way(tenant):  # noqa: F811
    # First in the file: it counts every step of the hospital, which the tests share.
    steps = _patient(tenant, "On", "Way", "9000000001", 1, ("PHARMACY", "AWAITING_PATIENT"), ("LAB", "IN_SERVICE"), ("BILLING", "NOT_PRESENTED"))
    old = _patient(tenant, "Old", "Case", "9000000002", 2, ("PHARMACY", "AWAITING_PATIENT"), age="5 days")
    _patient(tenant, "Ancient", "Case", "9000000003", 3, ("PHARMACY", "AWAITING_PATIENT"), age="40 days")
    desk = _user(tenant, "receptionist")

    def ids(user, tab):
        return [r.id for r in _list(tenant, user, tab=tab)]

    assert ids(desk, "waiting") == [steps["PHARMACY"]]
    assert ids(desk, "arrived") == [steps["LAB"]]
    assert ids(desk, "not_arrived") == [steps["BILLING"]]
    assert ids(_user(tenant, "pharmacist"), "waiting") == [steps["PHARMACY"]]
    assert ids(_user(tenant, "lab_technician"), "waiting") == []
    assert [r.id for r in _list(tenant, desk, q="case")] == [old["PHARMACY"]]       # 30 days back
    response = Response()
    assert len(_list(tenant, desk, q="9000", page_size=1, response=response)) == 1 and response.headers["X-Total-Count"] == "4"


def test_a_pharmacist_finds_a_late_patient_by_any_detail_and_reopens_the_step(tenant):  # noqa: F811
    late = _patient(tenant, "Asha", "Latecomer", "9000000071", 7, ("PHARMACY", "NOT_PRESENTED"), ("LAB", "NOT_PRESENTED"))
    _patient(tenant, "Other", "Person", "9000000082", 8, ("PHARMACY", "NOT_PRESENTED"))
    pharmacist = _user(tenant, "pharmacist")
    uhid = _list(tenant, pharmacist, q="latecomer")[0].uhid
    for q in ("9000000071", "+91 90000 00071", "asha late", uhid.lower(), "7"):
        [row] = _list(tenant, pharmacist, q=q)
        assert row.id == late["PHARMACY"], q
        assert (row.patient_name, row.token_no, row.actions) == ("Asha Latecomer", 7, ["present"])
    assert _list(tenant, pharmacist, q="%") == []


def test_a_doctor_sees_only_their_own_patients_and_no_buttons(tenant):  # noqa: F811
    doctor = _user(tenant, "doctor")
    doctor_id = uuid.uuid4()
    _run(_exec(tenant[0], "INSERT INTO doctors (id, user_id, full_name, specialization, consultation_fee) VALUES (:d, :u, 'Dr Route', 'GM', 100)",
               d=doctor_id, u=uuid.UUID(doctor["sub"])))
    mine = _patient(tenant, "My", "Patient", "9000000011", 4, ("PHARMACY", "AWAITING_PATIENT"), doctor=doctor_id)
    _patient(tenant, "Their", "Patient", "9000000012", 5, ("PHARMACY", "AWAITING_PATIENT"))
    for kw in ({"tab": "waiting"}, {"q": "patient"}):
        [row] = _list(tenant, doctor, **kw)
        assert (row.id, row.doctor_name, row.actions) == (mine["PHARMACY"], "Dr Route", [])
    with pytest.raises(HTTPException) as exc:      # the older call is unchanged
        _list(tenant, doctor)
    assert exc.value.status_code == 403


def test_another_facility_is_never_listed(tenant):  # noqa: F811
    _patient(tenant, "Here", "Only", "9000000021", 6, ("PHARMACY", "AWAITING_PATIENT"))
    assert _list(tenant, {**_user(tenant, "receptionist"), "facility_id": str(uuid.uuid4())}, q="here") == []


ROLES = ("receptionist", "nurse", "hospital_admin", "pharmacist", "lab_technician", "billing_officer", "doctor", "operations_manager")


@pytest.mark.parametrize("role", ROLES)
def test_a_button_is_offered_exactly_when_the_server_accepts_it(tenant, role):  # noqa: F811
    """EXIT steps have no order behind them, so the answer depends on the role alone; the others are checked for start."""
    user = _user(tenant, role)
    for destination in ("PHARMACY", "LAB", "BILLING", "EXIT"):
        for status in ("AWAITING_PATIENT", "PRESENTED"):
            if status == "AWAITING_PATIENT" and destination != "EXIT":
                continue
            step = _patient(tenant, "Role", "Check", "9000000031", 9, (destination, status))[destination]

            async def act(s):
                if status == "PRESENTED":
                    return await start_route_step(step, session=s, current_user=user)
                return await present_route_step(step, RoutePresentationRequest(), session=s, current_user=user)
            try:
                _call(tenant, act)
                accepted = True
            except HTTPException as exc:
                assert exc.status_code == 403
                accepted = False
            assert bool(allowed_actions([role], destination, status)) == accepted, (destination, status)


def test_departments_steps_never_offer_completion():
    for role, destination in (("pharmacist", "PHARMACY"), ("lab_technician", "LAB"), ("billing_officer", "BILLING")):
        assert allowed_actions([role], destination, "IN_SERVICE") == []
        assert allowed_actions([role], destination, "PRESENTED") == ["start"]
        assert allowed_actions([role], destination, "COMPLETED") == []
