"""HMS-R069: one login, several roles. Unit rules, then the real app on PostgreSQL with real sign-ins."""
import asyncio
import itertools
import json
import uuid

import pytest
from fastapi import HTTPException
from sqlalchemy import select

from app.core import roles
from app.core.security import create_access_token, decode_token
from app.models.public.user import User
from app.services import billing_controls
from app.services.tenant_provisioning import run_tenant_migrations_sync
from app.websocket.router import _staff_token_allows
from tests.test_facilities_a06 import _drop, _engine, _exec, _fetch, _run
from tests.test_login_lockout_a45 import FakeRedis, _add_user, _bearer, _client, _login
from tests.test_public_field_api_a08 import _create_tenant

API = "/api/v1"
ALL = ("receptionist", "nurse", "doctor", "billing_officer", "hospital_admin", "lab_technician", "pharmacist",
       "store_manager", "operations_manager", "auditor", "super_admin")


def _person(*held):
    return {"sub": "x", "role": held[0], roles.HELD: list(held)}


# ── rules without a database ──────────────────────────────────────────────────

@pytest.mark.parametrize("role", ALL)
def test_one_role_is_judged_exactly_as_before(role):
    for size in (1, 2, 3):
        for some in itertools.combinations(ALL, size):
            for person in ({"role": role}, _person(role)):
                assert (roles.admit(dict(person), *some), roles.acts_as(dict(person), *some), roles.holds(person, *some),
                        roles.confined_to(dict(person), *some)) == (role in some,) * 4


@pytest.mark.parametrize("main,extra", itertools.permutations(sorted(roles.COMBINABLE_ROLES), 2))
def test_a_pair_may_do_what_either_role_may_and_is_named_by_it(main, extra):
    for allowed, acting in (((main,), main), ((extra,), extra), ((extra, main), main), (("doctor",), None)):
        person = _person(main, extra)
        assert roles.admit(person, *allowed) is (acting is not None)
        assert person["role"] == (acting or main)


def test_a_limit_holds_only_while_no_other_allowed_role_is_free_of_it():
    both = _person("nurse", "receptionist")
    assert roles.admit(both, "nurse", "receptionist") and not roles.confined_to(both, "nurse")
    assert both["role"] == "receptionist"                      # reception is what allows the longer list
    # the other role may not use this endpoint, so it frees nothing
    ops = _person("operations_manager", "billing_officer")
    assert roles.admit(ops, "operations_manager", "hospital_admin") and roles.confined_to(ops, "operations_manager")
    assert not roles.confined_to(_person("operations_manager", "billing_officer"), "operations_manager")


@pytest.mark.parametrize("main,extras,kept", (
    ("receptionist", ["billing_officer", "receptionist", "billing_officer"], ["billing_officer"]),
    ("receptionist", ["super_admin", "doctor", "field_staff", "patient", "auditor", "nurse"], ["nurse"]),
    ("doctor", ["hospital_admin"], []), ("super_admin", ["nurse"], []), ("field_staff", ["nurse"], []),
    ("nurse", None, []), ("nurse", "hospital_admin", []),
))
def test_which_further_roles_count(main, extras, kept):
    assert roles.valid_extras(main, extras) == kept


# ── through the app ───────────────────────────────────────────────────────────

@pytest.fixture(scope="module")
def hospital():
    tenants = _run(_create_tenant("r69a")), _run(_create_tenant("r69b"))
    here, other = tenants
    try:
        run_tenant_migrations_sync(here["schema"])
        run_tenant_migrations_sync(other["schema"])
        for feature in ("opd_queue", "billing", "lab", "pharmacy", "appointments", "vitals", "nurse_roster"):
            _run(_exec("public", "INSERT INTO public.tenant_features (id, tenant_id, feature, enabled) VALUES (:i, :t, :f, true)"
                                 " ON CONFLICT DO NOTHING", i=uuid.uuid4(), t=here["id"], f=feature))
        here["admin"], other["admin"] = _run(_add_user(here, "hospital_admin")), _run(_add_user(other, "hospital_admin"))
        here["dept"], here["other_dept"], here["doctor"] = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
        for dept in (here["dept"], here["other_dept"]):
            _run(_exec(here["schema"], "INSERT INTO departments (id, name) VALUES (:i, :n)", i=dept, n=f"D {dept.hex[:6]}"))
        _run(_exec(here["schema"], "INSERT INTO doctors (id, user_id, full_name, specialization, consultation_fee, department_id,"
                                   " free_follow_up_days, free_follow_up_visits) VALUES (:d, :u, 'Doc One', 'GM', 500, :dep, 0, 0)",
                   d=here["doctor"], u=uuid.uuid4(), dep=here["dept"]))
        here["b"] = other
        yield here
    finally:
        for t in tenants:
            _run(_exec("public", "DELETE FROM public.users WHERE tenant_id = :t", t=t["id"]))
            _run(_drop(t["schema"]))


def _staff(hospital, role, *extras):
    user = _run(_add_user(hospital, role))
    _run(_exec("public", "UPDATE public.users SET extra_roles = CAST(:e AS json) WHERE id = :i", e=json.dumps(extras), i=user["id"]))
    return user


class _Session:
    """A signed-in person."""

    def __init__(self, client, tokens):
        self.client, self.tokens = client, tokens

    async def __call__(self, method, path, code=200, **kw):
        answer = await self.client.request(method, API + path, headers=_bearer(self.tokens["access_token"]), **kw)
        assert answer.status_code == code, f"{method} {path}: {answer.status_code} {answer.text[:300]}"
        return answer.json() if answer.content else None


def _with(hospital, *people):
    """Run ``fn(session, ...)`` with each person signed in."""
    def deco(fn):
        async def go():
            async with _client(FakeRedis()) as client:
                sessions = []
                for person in people:
                    answer = await _login(client, person["username"])
                    assert answer.status_code == 200, answer.text
                    sessions.append(_Session(client, answer.json()))
                return await fn(*sessions)
        return _run(go())
    return deco


def _new_patient():
    return {"first_name": f"Test{uuid.uuid4().hex[:6]}", "last_name": "Patient", "age": 40, "gender": "female",
            "phone": f"+9198{uuid.uuid4().int % 10**8:08d}", "override_duplicate": True}


async def _token(session, hospital):
    patient = await session("POST", "/patients", 201, json=_new_patient())
    return await session("POST", "/queue", 201, json={"patient_id": patient["id"], "doctor_id": str(hospital["doctor"]),
                                                      "department_id": str(hospital["dept"]), "queue_type": "consultation"})


def _requests(user):
    """The request log: {last part of the path: role}."""
    return {r["path"].split("/")[-1]: r["role"] for r in _run(_fetch(
        "public", "SELECT path, role FROM public.audit_log WHERE user_id = :u ORDER BY created_at", u=user["id"]))}


def _records(hospital, user, action):
    """The roles in the hospital's own audit entries."""
    return [r["role"] for r in _run(_fetch(hospital["schema"], "SELECT role FROM audit_logs WHERE user_id = :u AND action = :a",
                                           u=user["id"], a=action))]


def test_reception_and_billing_in_one_login_from_registration_to_refund(hospital):
    person = _staff(hospital, "receptionist", "billing_officer")

    @_with(hospital, person)
    async def _(me):
        assert decode_token(me.tokens["access_token"])["extra_roles"] == ["billing_officer"]
        token = await _token(me, hospital)
        await me("POST", "/cash-shifts/open", 201, json={"opening_float": 0})
        bill = await me("GET", f"/billing/visit/{token['visit_id']}")
        paid = await me("POST", f"/billing/{bill['id']}/pay", json={"payment_method": "cash"})
        assert paid["status"] == "paid"
        await me("POST", f"/billing/{bill['id']}/credit-notes", 201, json={"reason": "visit not needed"})
        assert (await me("GET", f"/billing/visit/{token['visit_id']}"))["status"] == "refunded"

    # the audit log names the role that allowed each action, in the request log and in the record's own entry
    requests = _requests(person)
    assert (requests["patients"], requests["credit-notes"]) == ("receptionist", "billing_officer")
    assert _records(hospital, person, "CREDIT_NOTE") == ["billing_officer"]


@pytest.mark.parametrize("held", (("receptionist",), ("receptionist", "nurse")))
def test_without_the_billing_role_the_refund_is_refused(hospital, held):
    person = _staff(hospital, *held)

    @_with(hospital, person)
    async def _(me):
        await me("POST", f"/billing/{uuid.uuid4()}/credit-notes", 403, json={"reason": "not allowed"})


def test_taking_a_role_away_works_at_once_and_giving_one_at_the_next_refresh(hospital):
    person = _staff(hospital, "receptionist", "billing_officer")
    gone = f"/billing/{uuid.uuid4()}/credit-notes"

    @_with(hospital, person, hospital["admin"])
    async def _(me, admin):
        await me("POST", gone, 404, json={"reason": "no such bill"})
        assert (await admin("PATCH", f"/users/{person['id']}", json={"extra_roles": []}))["extra_roles"] == []
        await me("POST", gone, 403, json={"reason": "no such bill"})
        await me("GET", "/patients")                                   # still signed in with the main role
        await admin("PATCH", f"/users/{person['id']}", json={"extra_roles": ["nurse"]})
        await me("GET", "/pharmacy-dashboard/capabilities")
        me.tokens = (await me.client.post(f"{API}/auth/refresh", json={"refresh_token": me.tokens["refresh_token"]})).json()
        assert decode_token(me.tokens["access_token"])["extra_roles"] == ["nurse"]
        await me("GET", "/nurse-roster")
        # a new main role signs the person out, as before, and drops itself from the further roles
        changed = await admin("PATCH", f"/users/{person['id']}", json={"role": "nurse"})
        assert (changed["role"], changed["extra_roles"]) == ("nurse", [])
        await me("GET", "/patients", 401)

    changes = _run(_fetch(hospital["schema"], "SELECT old_value, new_value FROM audit_logs WHERE resource_id = :i ORDER BY timestamp",
                          i=str(person["id"])))
    assert [(c["old_value"]["extra_roles"], c["new_value"]["extra_roles"]) for c in changes] == [
        (["billing_officer"], []), ([], ["nurse"]), (["nurse"], [])]


def test_nobody_gives_themselves_a_role(hospital):
    person = _staff(hospital, "receptionist", "billing_officer")
    doctor = _staff(hospital, "doctor", "hospital_admin")               # written past the API

    @_with(hospital, person, hospital["admin"], doctor)
    async def _(me, admin, doc):
        await me("PATCH", f"/users/{person['id']}", 403, json={"extra_roles": ["hospital_admin"]})
        for role in ("super_admin", "doctor", "field_staff", "patient", "auditor", "made_up"):
            await admin("PATCH", f"/users/{person['id']}", 422, json={"extra_roles": [role]})
        await admin("PATCH", f"/users/{doctor['id']}", 400, json={"extra_roles": ["nurse"]})
        await admin("PATCH", f"/users/{hospital['b']['admin']['id']}", 404, json={"extra_roles": ["nurse"]})
        base = {"phone": f"+9197{uuid.uuid4().int % 10**8:08d}", "full_name": "Test Staff", "send_via": "none"}
        await admin("POST", "/users", 422, json={**base, "role": "field_staff", "extra_roles": ["nurse"]})
        made = await admin("POST", "/users", 201, json={**base, "role": "nurse", "extra_roles": ["receptionist", "nurse"]})
        assert made["extra_roles"] == ["receptionist"]
        # the extra role in the database does nothing for a doctor
        assert decode_token(doc.tokens["access_token"])["extra_roles"] == []
        await doc("GET", "/users", 403)
        # a token that claims more than the database gives (an old one, for example) gets only what both have
        claims = {k: v for k, v in decode_token(me.tokens["access_token"]).items() if k not in ("sub", "exp", "iat", "type")}
        me.tokens = {"access_token": create_access_token(str(person["id"]), {
            **claims, "extra_roles": ["hospital_admin", "super_admin", "billing_officer"],
            "held_roles": ["hospital_admin"], "allowed_roles": ["hospital_admin"]})}
        await me("GET", "/users", 403)
        await me("POST", f"/billing/{uuid.uuid4()}/credit-notes", 404, json={"reason": "no such bill"})


def test_one_person_with_both_roles_never_decides_their_own_request(hospital):
    """Discounts and cancellations: the person is compared, not the role."""
    clerk = _staff(hospital, "receptionist")
    both = _staff(hospital, "receptionist", "billing_officer")
    boss = _staff(hospital, "billing_officer", "hospital_admin")

    @_with(hospital, clerk, both, boss, hospital["admin"])
    async def _(desk, pair, chief, admin):
        token = await _token(desk, hospital)
        bill = await desk("GET", f"/billing/visit/{token['visit_id']}")
        request = await pair("POST", f"/billing/{bill['id']}/discount-requests", 201, json={"amount": 100, "reason": "hardship"})
        assert request["status"] == "PENDING"
        await admin("PATCH", f"/users/{both['id']}", json={"extra_roles": ["billing_officer", "hospital_admin"]})
        pair.tokens = (await _login(pair.client, both["username"])).json()
        await pair("POST", f"/billing/approval-requests/{request['id']}/approve", 403, json={})
        done = await chief("POST", f"/billing/approval-requests/{request['id']}/approve", json={"note": "ok"})
        assert (done["status"], done["decided_role"]) == ("APPROVED", "hospital_admin")
        # an administrator's other role does not slow them down: cancelled at once, as administrator
        assert (await chief("POST", f"/billing/{bill['id']}/cancel", json={"reason": "wrong patient"}))["status"] == "cancelled"

    assert _requests(boss)["cancel"] == "hospital_admin"


def test_the_discount_limit_is_the_best_of_the_persons_roles(hospital, monkeypatch):
    limits = {"receptionist": billing_controls.Limit(5, 50), "billing_officer": billing_controls.Limit(20, 500)}

    async def limit(session, role):
        return limits[role]
    monkeypatch.setattr(billing_controls, "discount_limit", limit)

    def ask(person, amount, percent):
        return asyncio.run(billing_controls.within_limit(None, person, amount, percent)), person["role"]
    assert ask(_person("receptionist", "billing_officer"), 40, 4) == (True, "receptionist")
    assert ask(_person("receptionist", "billing_officer"), 400, 15) == (True, "billing_officer")
    assert ask(_person("receptionist", "billing_officer"), 600, 15) == (False, "receptionist")
    assert ask(_person("receptionist"), 400, 15) == (False, "receptionist")


def test_smaller_lists_apply_only_when_every_role_has_one(hospital):
    nurse = _staff(hospital, "nurse")
    both = _staff(hospital, "nurse", "receptionist")
    technician = _staff(hospital, "nurse", "lab_technician")
    for person in (nurse, both, technician):
        _run(_exec(hospital["schema"], "INSERT INTO nurse_departments (id, user_id, department_id, assigned_by) VALUES (:i, :u, :d, :u)",
                   i=uuid.uuid4(), u=person["id"], d=hospital["other_dept"]))
    ops, ops_billing, ops_admin = (_staff(hospital, "operations_manager", *more) for more in ((), ("billing_officer",), ("hospital_admin",)))

    @_with(hospital, nurse, both, technician, ops, ops_billing, ops_admin)
    async def _(n, nr, nl, o, ob, oa):
        token = await _token(nr, hospital)
        order = uuid.uuid4()
        await _exec(hospital["schema"], "INSERT INTO lab_orders (id, visit_id, facility_id, uhid, tests, status, ordered_at)"
                                        " SELECT CAST(:o AS uuid), v.id, v.facility_id, p.uhid, '[]', 'ordered', now()"
                                        " FROM visits v JOIN patients p ON p.id = v.patient_id WHERE v.id = :v",
                    o=order, v=uuid.UUID(token["visit_id"]))
        assert token["visit_id"] not in [v["id"] for v in await n("GET", "/visits")]
        assert token["visit_id"] in [v["id"] for v in await nr("GET", "/visits")]
        rows = [next(r for r in await who("GET", "/lab") if r["id"] == str(order)) for who in (n, nr, nl)]
        assert ["samples" in r for r in rows] == [False, False, True] and rows[0].keys() == rows[1].keys()
        assert [(await who("GET", "/admin/stats"))["revenue_today"] is None for who in (o, ob, oa)] == [True, True, False]
        steps = await nr("GET", "/routing/steps", params={"tab": "waiting"})
        assert isinstance(steps, list)


def test_a_department_sees_the_routing_steps_of_all_its_roles():
    from app.services.patient_routing import allowed_actions, authorize_destination
    pair = ["pharmacist", "lab_technician"]
    assert [allowed_actions(pair, d, "PRESENTED") for d in ("PHARMACY", "LAB", "BILLING")] == [["start"], ["start"], []]
    person = _person(*pair)
    authorize_destination(person, "LAB", operation="start")
    assert person["role"] == "lab_technician"
    with pytest.raises(HTTPException):
        authorize_destination(_person(*pair), "BILLING", operation="start")


def test_people_are_found_by_any_of_their_roles(hospital):
    person = _staff(hospital, "receptionist", "nurse", "pharmacist")
    plain = _staff(hospital, "receptionist")

    @_with(hospital, hospital["admin"], person)
    async def _(admin, me):
        nurses = [u["id"] for u in await admin("GET", "/users", params={"role": "nurse"})]
        assert str(person["id"]) in nurses and str(plain["id"]) not in nurses
        assert "PHARMACY_DISPENSE_START" not in (await me("GET", "/pharmacy-dashboard/capabilities"))["permissions"]
        assert "PHARMACY_REPORT_VIEW" in (await me("GET", "/pharmacy-dashboard/capabilities"))["permissions"]
        reports = await me("GET", "/pharmacy-dashboard/reports")
        assert reports and "audit" not in reports                       # reception adds nothing to a pharmacist's reports
        roster = {"department_id": str(hospital["dept"]), "roster_date": "2031-01-06", "shift": "morning"}
        await admin("POST", "/nurse-roster", 201, json={**roster, "user_id": str(person["id"])})
        await admin("POST", "/nurse-roster", 422, json={**roster, "user_id": str(plain["id"])})
        allowed = [await _staff_token_allows(me.tokens["access_token"], hospital["schema"], c)
                   for c in ("pharmacy:update", "queue:update", "lab:update")]
        assert allowed == [True, True, False]

    async def pharmacists():
        engine = _engine("public")
        async with engine.connect() as conn:
            found = {r.id for r in await conn.execute(select(User.id).where(roles.user_holds_sql(User, "pharmacist")))}
        await engine.dispose()
        return found
    assert person["id"] in _run(pharmacists()) and plain["id"] not in _run(pharmacists())


def test_everyone_keeps_one_role_until_an_admin_adds_another(hospital):
    [row] = _run(_fetch("public", "SELECT extra_roles FROM public.users WHERE id = :i", i=hospital["admin"]["id"]))
    assert row["extra_roles"] == []
