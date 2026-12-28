"""HMS-R017: critical lab results are caught on the server, confirmed by the lab and acknowledged by a doctor (PostgreSQL)."""
import asyncio
import uuid
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.api.v1 import lab as lab_api
from app.api.v1 import lab_critical as critical_api
from app.api.v1.lab import enter_lab_results, list_lab_orders, verify_lab_results
from app.schemas.lab import LabResultCreate
from app.schemas.lab_critical import (
    CriticalAcknowledge, CriticalAlertSettings, CriticalInform, CriticalLimit, CriticalLimits, LabVerify,
)
from app.services import lab_critical
from app.services.lab_critical import bands_for, check, parse_range, parse_value
from tests.test_consultation_versions_a47 import _call, _staff
from tests.test_facilities_a06 import _alembic, _drop, _engine, _exec, _fetch, _register, _run
from tests.test_opd_record_safety_r001_r003 import _colleague, _refused, _visit, tenant  # noqa: F401
from tests.test_reception_payments_a29b import _allowed

TODAY = date(2026, 12, 28)
ADULT = SimpleNamespace(dob=None, age=40, gender="female", created_at=datetime(2026, 12, 28, tzinfo=timezone.utc))
HB = {"test_code": "HB", "test_name": "Haemoglobin", "unit": "g/dL", "reference_range": "12-16"}
LIMITS = [{"sex": None, "age_from": None, "age_to": None, "low": 7, "high": 20}]


# ── Reading values and choosing limits ───────────────────────────────────────

@pytest.mark.parametrize("raw,expected", [
    ("3.1", (3.1, "")), (3.1, (3.1, "")), (" 3.1 g/dl ", (3.1, "")), ("<5", (5, "<")), (">= 500", (500, ">")), ("≤0.5", (0.5, "<")),
    ("1,50,000", (150000, "")), ("12,000", (12000, "")), ("-2", (-2, "")), (".5", (0.5, "")),
    ("3.1 mmol/L", None), ("3,5", None), ("3.1 x 10^3", None), ("1:80", None), ("120/80", None), ("12-15", None),
    ("Positive", None), ("", None), (None, None),
])
def test_only_unambiguous_numbers_are_read(raw, expected):
    assert parse_value(raw, "g/dL") == expected


@pytest.mark.parametrize("text,expected", [
    ("12-16", (12, 16)), ("4.5 – 11.0", (4.5, 11)), ("70 to 110 mg/dL", (70, 110)), ("<5", (None, 5)), ("> 40", (40, None)),
    ("M: 13-17, F: 12-15", None), ("16-12", None), ("Negative", None), (None, None),
])
def test_only_plain_reference_ranges_are_read(text, expected):
    assert parse_range(text) == expected


@pytest.mark.parametrize("raw,level,direction", [
    ("3.1", "critical", "low"), ("<7", "critical", "low"), ("7", "abnormal", "low"), ("11.9", "abnormal", "low"), ("13", None, None),
    ("18", "abnormal", "high"), ("20.1", "critical", "high"), (">20", "critical", "high"), ("Haemolysed", "unchecked", None), (None, "unchecked", None),
])
def test_level_of_a_value(raw, level, direction):
    flag = check(raw, HB, LIMITS, ADULT, TODAY)
    assert (flag and (flag["level"], flag["direction"])) == (level and (level, direction))


def test_without_limits_a_value_is_abnormal_at_most_and_text_is_left_alone():
    assert check("3.1", HB, None, ADULT, TODAY)["level"] == "abnormal"
    assert check("Positive", HB, None, ADULT, TODAY) is None
    assert check("3.1", {"test_code": "X"}, None, ADULT, TODAY) is None   # no range either


def test_limits_by_sex_and_age():
    limits = [{"sex": "male", "age_from": 18, "age_to": None, "low": 8, "high": None},
              {"sex": "female", "age_from": 18, "age_to": None, "low": 7, "high": None},
              {"sex": None, "age_from": None, "age_to": 0.1, "low": 12, "high": None}]

    def lows(**patient):
        person = SimpleNamespace(**{"dob": None, "age": None, "gender": "other", "created_at": None, **patient})
        return [band["low"] for band in bands_for(limits, person, TODAY)]
    assert lows(gender="male", dob=date(1980, 1, 1)) == [8] and lows(gender="female", age=40) == [7]
    assert lows(gender="female", dob=TODAY - timedelta(days=5)) == [12]
    assert lows(gender="male", dob=date(2016, 1, 1)) == []           # a child: no limit was set
    assert lows(gender="other", age=40) == [8, 7]                    # unknown: whatever cannot be ruled out
    assert lows(gender="male") == [8, 12]
    registered = datetime(2020, 12, 28, tzinfo=timezone.utc)
    assert lows(gender="male", age=13, created_at=registered) == [8]   # 13 was written down six years ago
    assert [band["low"] for band in bands_for(limits, None, TODAY)] == [8, 7, 12]


@pytest.mark.parametrize("band", [{}, {"low": 5, "high": 5}, {"low": 9, "high": 5}, {"low": float("nan")}, {"low": 1, "sex": "other"},
                                  {"low": 1, "age_from": 5, "age_to": 5}, {"low": 1, "limit": 3}])
def test_bad_limits_are_refused(band):
    with pytest.raises(ValidationError):
        CriticalLimit(**band)


# ── Lab workflow ─────────────────────────────────────────────────────────────

@pytest.fixture(autouse=True)
def events(monkeypatch):
    sent = []

    async def _record(_tenant, channel, message):
        sent.append((channel, message))
    for module in (lab_api, critical_api):
        monkeypatch.setattr(module.ws_manager, "broadcast", _record)

    async def _no_invoice(*_a, **_k):
        return None
    monkeypatch.setattr("app.services.lab_billing_service.create_lab_invoice_if_needed", _no_invoice)
    return sent


@pytest.fixture
def lab(tenant):  # noqa: F811
    test_id = uuid.uuid4()
    code = f"HB{test_id.hex[:6].upper()}"
    _run(_exec(tenant["schema"], "INSERT INTO lab_test_master (id, code, name, price, unit, reference_range, is_active, created_at, updated_at)"
                                 " VALUES (:i, :c, 'Haemoglobin', 100, 'g/dL', '12-16', true, now(), now())", i=test_id, c=code))
    _run(_exec(tenant["schema"], "DELETE FROM lab_critical_alerts"))
    _run(_exec(tenant["schema"], "DELETE FROM hospital_settings WHERE key = 'lab_critical_alerts'"))
    t = SimpleNamespace(t=tenant, test=test_id, code=code, tech=_staff(tenant, "lab_technician", "Lab Tech"),
                        admin=_staff(tenant, "hospital_admin", "Hospital Admin"))
    _limits(t, CriticalLimit(low=7, high=20))
    return t


def _limits(lab, *limits):
    return _call(lab.t, lambda s: critical_api.put_critical_limits(
        lab.test, CriticalLimits(limits=list(limits)), session=s, current_user=lab.admin))


def _order(lab):
    visit_id, doctor = _visit(lab.t)
    order_id = uuid.uuid4()
    tests = f'[{{"test_id": "{lab.test}", "test_code": "{lab.code}", "test_name": "Haemoglobin", "unit": "g/dL", "reference_range": "12-16"}}]'
    _run(_exec(lab.t["schema"], "INSERT INTO lab_orders (id, visit_id, facility_id, uhid, tests, status, ordered_at)"
                                " SELECT :i, id, facility_id, uhid, CAST(:t AS jsonb), 'processing', now() FROM visits WHERE id = :v",
               i=order_id, v=visit_id, t=tests))
    return order_id, visit_id, doctor


def _enter(lab, order_id, value, **kw):
    return _call(lab.t, lambda s: enter_lab_results(order_id, LabResultCreate(results={lab.code: value}, **kw), session=s,
                                                    current_user=lab.tech, facility_id=lab.t["facility"]))


def _verify(lab, order_id, confirmed=None):
    payload = None if confirmed is None else LabVerify(critical_confirmed=confirmed)
    return _call(lab.t, lambda s: verify_lab_results(order_id, payload, session=s, current_user=lab.tech, facility_id=lab.t["facility"]))


def _alerts(lab, user):
    return _call(lab.t, lambda s: critical_api.list_critical_alerts(session=s, current_user=user, facility_id=lab.t["facility"]))


def _acknowledge(lab, alert_id, user, note=None):
    return _call(lab.t, lambda s: critical_api.acknowledge_critical_alert(
        alert_id, CriticalAcknowledge(note=note), session=s, current_user=user, facility_id=lab.t["facility"]))


def _critical(lab, value="3.1"):
    order_id, visit_id, doctor = _order(lab)
    _enter(lab, order_id, value)
    _verify(lab, order_id, confirmed=True)
    return order_id, visit_id, doctor


def _late(lab, order_id, minutes=31):
    _run(_exec(lab.t["schema"], "UPDATE lab_critical_alerts SET created_at = now() - make_interval(mins => :m) WHERE lab_order_id = :o",
               m=minutes, o=order_id))


def test_critical_value_needs_confirmation_then_alerts_the_doctor(lab, events):
    order_id, visit_id, doctor = _order(lab)
    result = _enter(lab, order_id, "3.1")   # the review's example, saved and verified silently before
    assert result.flags[lab.code] == {"level": "critical", "direction": "low", "limit": 7.0, "source": "limits"}
    assert result.critical_flags == {lab.code: True}
    for confirmed in (None, False):
        detail = _refused(409, lambda: _verify(lab, order_id, confirmed))
        assert detail["code"] == "CRITICAL_CONFIRMATION_REQUIRED" and detail["critical"][0]["value"] == "3.1"
    assert _run(_fetch(lab.t["schema"], "SELECT status FROM lab_orders WHERE id = :o", o=order_id)) == [{"status": "result_ready"}]
    assert _alerts(lab, doctor) == []

    events.clear()
    order = _verify(lab, order_id, confirmed=True)
    assert order.status == "verified" and order.critical_alert.acknowledged_at is None
    assert ("lab:update", {"event": "lab_critical_alert", "order_id": str(order_id), "visit_id": str(visit_id)}) in events
    [alert] = _alerts(lab, doctor)   # stored, so a doctor who was offline finds it later
    assert alert["is_mine"] and alert["can_acknowledge"] and not alert["escalated"]
    assert alert["values"][0] | {"key": None} == {"key": None, "test_name": "Haemoglobin", "value": "3.1", "unit": "g/dL",
                                                  "direction": "low", "limit": 7.0, "source": "limits"}


def test_acknowledgement_is_recorded_once_and_shown_with_the_order(lab):
    order_id, visit_id, doctor = _critical(lab)
    [alert] = _alerts(lab, doctor)
    _acknowledge(lab, alert["id"], doctor)
    assert _alerts(lab, doctor) == [] and _alerts(lab, lab.tech) == []
    _late(lab, order_id)
    again = _acknowledge(lab, alert["id"], lab.admin, note="Second")   # the first one stands
    assert again.acknowledged_by_name == "Dr Original" and again.acknowledgement_note is None
    [order] = _call(lab.t, lambda s: list_lab_orders(status_filter=None, visit_id=visit_id, session=s, current_user=lab.tech,
                                                     facility_id=lab.t["facility"]))
    assert order.critical_alert.acknowledged_by_name == "Dr Original" and order.critical_alert.acknowledged_at
    [audit] = _run(_fetch(lab.t["schema"], "SELECT user_id, visit_id FROM audit_logs WHERE action = 'ACKNOWLEDGE' AND resource_id = :a",
                          a=str(alert["id"])))
    assert str(audit["user_id"]) == doctor["sub"] and audit["visit_id"] == visit_id


def test_unanswered_alert_reaches_the_department_and_the_admin(lab):
    order_id, _, doctor = _critical(lab)
    colleague, stranger = _colleague(lab.t), _colleague(lab.t, "other_department")
    [alert] = _alerts(lab, lab.tech)
    assert _alerts(lab, colleague) == [] and _alerts(lab, lab.admin) == []
    _refused(404, lambda: _acknowledge(lab, alert["id"], colleague, note="Too early"))
    _late(lab, order_id)
    for user in (colleague, lab.admin):
        [seen] = _alerts(lab, user)
        assert seen["escalated"] and not seen["is_mine"]
        _refused(422, lambda: _acknowledge(lab, alert["id"], user))   # must say what was done
    assert _alerts(lab, stranger) == []
    _refused(404, lambda: _acknowledge(lab, alert["id"], stranger, note="Not my department"))
    assert _acknowledge(lab, alert["id"], colleague, note="Called the patient back").acknowledged_by_name == "Dr Colleague"
    assert _alerts(lab, doctor) == []


def test_alert_follows_a_hand_over_and_a_visit_without_doctor_escalates_at_once(lab):
    _, visit_id, doctor = _critical(lab)
    colleague = _colleague(lab.t)
    _run(_exec(lab.t["schema"], "UPDATE visits SET doctor_id = (SELECT id FROM doctors WHERE user_id = :u) WHERE id = :v",
               u=uuid.UUID(colleague["sub"]), v=visit_id))
    assert _alerts(lab, doctor) == [] and _alerts(lab, colleague)[0]["is_mine"]
    _run(_exec(lab.t["schema"], "UPDATE visits SET doctor_id = NULL WHERE id = :v", v=visit_id))
    assert _alerts(lab, colleague)[0]["escalated"] and _alerts(lab, lab.admin)


def test_lab_records_who_was_told_by_phone(lab):
    _, _, doctor = _critical(lab)
    [alert] = _alerts(lab, lab.tech)
    inform = lambda: _call(lab.t, lambda s: critical_api.record_critical_alert_informed(   # noqa: E731
        alert["id"], CriticalInform(name=" Dr Original "), session=s, current_user=lab.tech, facility_id=lab.t["facility"]))
    assert inform().informed_name == "Dr Original"
    [seen] = _alerts(lab, doctor)   # told is not the same as seen
    assert seen["informed_name"] == "Dr Original" and seen["informed_at"]
    _acknowledge(lab, alert["id"], doctor)
    _refused(409, inform)


def test_result_marked_by_the_lab_is_critical_even_as_text(lab):
    order_id, _, doctor = _order(lab)
    result = _enter(lab, order_id, "Blast cells seen", critical_flags={lab.code: True})
    assert result.flags[lab.code]["source"] == "staff"
    _refused(409, lambda: _verify(lab, order_id))
    _verify(lab, order_id, confirmed=True)
    assert _alerts(lab, doctor)[0]["values"][0]["direction"] is None


def test_normal_text_and_unlimited_results_verify_as_before(lab):
    for value, level in (("13", None), ("11", "abnormal"), ("Haemolysed", "unchecked")):
        order_id, _, doctor = _order(lab)
        assert (_enter(lab, order_id, value).flags.get(lab.code) or {}).get("level") == level
        assert _verify(lab, order_id).critical_alert is None and _alerts(lab, doctor) == []
    _limits(lab)   # none
    order_id, _, _ = _order(lab)
    assert _enter(lab, order_id, "3.1").flags[lab.code]["level"] == "abnormal"
    assert _verify(lab, order_id).status == "verified"


def test_limits_changed_between_entry_and_verification_apply(lab):
    _limits(lab)
    order_id, _, _ = _order(lab)
    _enter(lab, order_id, "3.1")
    _limits(lab, CriticalLimit(low=7))
    _refused(409, lambda: _verify(lab, order_id))
    _limits(lab, CriticalLimit(low=2))
    assert _verify(lab, order_id).critical_alert is None


def test_hospital_can_turn_alerts_off(lab):
    save = lambda **kw: _call(lab.t, lambda s: critical_api.put_critical_settings(   # noqa: E731
        CriticalAlertSettings(**kw), session=s, current_user=lab.admin))
    save(enabled=False, escalation_minutes=30)
    order_id, _, doctor = _order(lab)
    _enter(lab, order_id, "3.1")
    order = _verify(lab, order_id)
    assert order.result.critical_flags == {lab.code: True} and _alerts(lab, doctor) == []   # still marked on the result
    save(enabled=True, escalation_minutes=5)
    order_id, _, _ = _critical(lab)
    _late(lab, order_id, minutes=6)
    assert [a["lab_order_id"] for a in _alerts(lab, lab.admin)] == [order_id]
    with pytest.raises(ValidationError):
        CriticalAlertSettings(enabled=True, escalation_minutes=0)


def test_two_doctors_acknowledging_together_leave_one_record(lab):
    order_id, _, doctor = _critical(lab)
    colleague = _colleague(lab.t)
    _late(lab, order_id)
    [alert] = _alerts(lab, doctor)

    async def go():
        engine = _engine(lab.t["schema"])
        maker = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

        async def one(user):
            async with maker() as session:
                done = await lab_critical.acknowledge(session, alert["id"], note="Seen", current_user=user,
                                                      facility_id=lab.t["facility"])
                await session.commit()
                return done.acknowledged_by_name
        try:
            return await asyncio.gather(one(doctor), one(colleague))
        finally:
            await engine.dispose()
    assert len(set(_run(go()))) == 1
    assert len(_run(_fetch(lab.t["schema"], "SELECT 1 FROM audit_logs WHERE action = 'ACKNOWLEDGE' AND resource_id = :a",
                           a=str(alert["id"])))) == 1


@pytest.mark.parametrize("method,path,roles", [
    ("GET", "/api/v1/lab/critical-alerts", {"doctor", "lab_technician", "hospital_admin"}),
    ("POST", "/api/v1/lab/critical-alerts/{alert_id}/acknowledge", {"doctor", "hospital_admin"}),
    ("POST", "/api/v1/lab/critical-alerts/{alert_id}/inform", {"lab_technician", "hospital_admin"}),
    ("PUT", "/api/v1/lab/critical-settings", {"hospital_admin"}),
    ("PUT", "/api/v1/lab/tests/{test_id}/critical-limits", {"hospital_admin"}),
])
def test_roles(method, path, roles):
    everyone = ("doctor", "lab_technician", "hospital_admin", "nurse", "receptionist", "pharmacist", "billing_officer")
    assert {role for role in everyone if _allowed(method, path, role)} == roles


def test_migration_0131_is_reversible():
    schema = f"r017m_{uuid.uuid4().hex[:8]}"
    _run(_register(schema))
    columns = ("SELECT table_name, column_name FROM information_schema.columns WHERE table_schema = :s AND (table_name, column_name)"
               " IN (('lab_test_master', 'critical_limits'), ('lab_results', 'flags'), ('lab_critical_alerts', 'id'))")
    try:
        for command, target, count in (("upgrade", "0130", 0), ("upgrade", "0131", 3), ("downgrade", "0130", 0), ("upgrade", "head", 3)):
            _alembic(schema, command, target)
            assert len(_run(_fetch(schema, columns, s=schema))) == count
    finally:
        _run(_drop(schema))
