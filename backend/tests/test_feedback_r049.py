"""HMS-R049: asking patients how the visit was, by a link in a message, and the hospital's results."""
import asyncio
import uuid
from datetime import datetime, time, timedelta, timezone

import pytest

from app.services import feedback
from app.services.appointment_links import make_token
from tests.test_facilities_a06 import _exec, _fetch, _run
from tests.test_online_booking_r047 import IST, _doctor, _ok, _phone, _scenario, _url, h, hospitals  # noqa: F401
from tests.test_public_field_api_a08 import _add_patient, _add_user, _bearer, _staff_login

NOON = datetime.combine(datetime.now(IST).date(), time(12), IST).astimezone(timezone.utc)


@pytest.fixture
def on(h):  # noqa: F811
    _switch(h["schema"], True)
    yield h
    _run(_exec(h["schema"], "DELETE FROM feedback"))
    _run(_exec(h["schema"], "UPDATE visits SET closed_at = now() - interval '90 days'"))
    _switch(h["schema"], False)


def _switch(schema, value):
    _run(_exec(schema, "INSERT INTO hospital_settings (key, value) VALUES ('feedback_requests', CAST(:v AS jsonb))"
                       " ON CONFLICT (key) DO UPDATE SET value = excluded.value", v=str(value).lower()))


def _visit(schema, closed, *, patient=None, status="CLOSED", doctor=None):
    visit, patient = uuid.uuid4(), patient or _add_patient(schema, "Asked", _phone())
    _run(_exec(schema, "INSERT INTO visits (id, facility_id, patient_id, uhid, doctor_id, status, registered_at, closed_at) VALUES (:v,"
                       " (SELECT id FROM facilities WHERE is_default), :p, (SELECT uhid FROM patients WHERE id = :p), :d, :s, :c, :c)",
               v=visit, p=patient, d=doctor or _doctor(schema), s=status, c=closed))
    return visit


def _ask(schema, now=NOON):
    async def go():
        from app.db.engine import AsyncSessionLocal, engine
        try:
            return await feedback.FeedbackRequestJob(AsyncSessionLocal).run(schema, now)
        finally:
            await engine.dispose()
    return _run(go())


def _asked(schema):
    return {r["v"] for r in _run(_fetch(schema, "SELECT variables->>'visit_id' AS v FROM notifications WHERE template_key = 'feedback_request'"))}


def test_a_finished_visit_is_asked_once_and_only_where_wanted(on):
    schema, hours = on["schema"], lambda n: NOON - timedelta(hours=n)
    due = _visit(schema, hours(3))
    same = _add_patient(schema, "Twice", _phone())
    first, second = _visit(schema, hours(6), patient=same), _visit(schema, hours(4), patient=same)
    others = [_visit(schema, hours(1)), _visit(schema, hours(60)), _visit(schema, hours(3), status="CANCELLED")]
    gone = _add_patient(schema, "Inactive", _phone())
    _run(_exec(schema, "UPDATE patients SET is_active = false WHERE id = :p", p=gone))
    others.append(_visit(schema, hours(3), patient=gone))

    _switch(schema, False)
    assert _ask(schema) == 0
    _switch(schema, True)
    night = NOON.astimezone(IST).replace(hour=21).astimezone(timezone.utc)
    assert _ask(schema, night) == 0
    assert _ask(schema) == 2 and _ask(schema) == 0 and _ask(schema, NOON + timedelta(minutes=10)) == 0
    asked = _asked(schema)
    assert {str(due), str(first)} <= asked and not {str(v) for v in [second, *others]} & asked


def test_the_link_opens_one_question_and_is_answered_once(on, monkeypatch):
    from app.core.config import settings
    from app.services.notification_delivery import NotificationDelivery
    from app.worker.outbox_consumer import OutboxMessage
    monkeypatch.setattr(settings, "PUBLIC_BASE_URL", "https://hms.example.test")
    schema, sent = on["schema"], []
    visit = _visit(schema, NOON - timedelta(hours=3))
    assert _ask(schema) == 1
    _run(_exec(schema, "INSERT INTO notification_templates (id, template_key, channel, language, provider, provider_template_ref, variables,"
                       " buttons, has_document, is_active) VALUES (:i, 'feedback_request', 'sms', 'en', 'msg91', 'ref',"
                       " '[\"patient_name\", \"feedback_link\"]', '[]', false, true)", i=uuid.uuid4()))

    class Vendor:
        provider_name = "msg91"

        async def send_template(self, **kw):
            sent.append(kw["values"])
            return {"request_id": "r"}

    async def resolve(_schema, channel):
        return Vendor() if channel == "sms" else None

    async def go(client):
        [event] = await _fetch(schema, "SELECT e.id, event_type, aggregate_type, aggregate_id, payload, attempts, e.created_at FROM outbox_events e"
                                       " JOIN notifications n ON n.id = e.aggregate_id WHERE n.variables->>'visit_id' = :v", v=str(visit))
        await NotificationDelivery(resolve_client=resolve).handle_requested(OutboxMessage(tenant_schema=schema, **event))
        [[name, link]] = sent
        assert name == "Asked" and link.startswith(f"https://hms.example.test/book/{on['slug']}/feedback/") and len(link) < 140
        path = _url(on, f"visit-feedback/{link.rsplit('/', 1)[1]}")
        seen = await _ok(await client.get(path))
        assert set(seen) == {"doctor_name", "day", "answered"} and seen["answered"] is False           # nothing about the patient
        admin = _bearer(await _staff_login(client, on["admin"]))
        assert await _ok(await client.get("/api/v1/feedback", headers=admin)) == []                     # asked is not answered
        assert (await client.get(f"/api/v1/feedback/visit/{visit}", headers=admin)).status_code == 404
        for wrong in ({"rating": 6}, {"rating": 0}, {}, {"rating": 3, "comments": "x" * 1001}, {"rating": 3, "visit_id": str(visit)}):
            assert (await client.post(path, json=wrong)).status_code == 422
        answers = await asyncio.gather(*(client.post(path, json={"rating": 2, "comments": " Long wait "}) for _ in range(3)))
        assert sorted(a.status_code for a in answers) == [204, 409, 409]
        assert (await _ok(await client.get(path)))["answered"] is True
        [row] = await _ok(await client.get("/api/v1/feedback", headers=admin))
        assert (row["rating"], row["comments"], row["channel"], row["doctor_name"]) == (2, "Long wait", "link", "Online Doctor")
        assert row["uhid"] and row["visit_day"] == NOON.astimezone(IST).date().isoformat()
    _scenario(go)


def test_other_links_and_hospitals_do_not_open_it(on, hospitals):  # noqa: F811
    visit, later = _visit(on["schema"], NOON - timedelta(hours=3)), datetime.now(timezone.utc) + timedelta(days=1)

    async def go(client):
        good = make_token(on["schema"], visit, later, feedback._PURPOSE)
        assert (await client.get(_url(on, f"visit-feedback/{good}"))).status_code == 200
        for token in (make_token(on["schema"], visit, later), make_token(on["schema"], visit, later - timedelta(days=2), feedback._PURPOSE),
                      make_token(on["schema"], uuid.uuid4(), later, feedback._PURPOSE), "wrong", good[:-2] + "AA"):
            assert (await client.get(_url(on, f"visit-feedback/{token}"))).status_code == 404
            assert (await client.post(_url(on, f"visit-feedback/{token}"), json={"rating": 5})).status_code == 404
        assert (await client.get(_url(hospitals[1], f"visit-feedback/{good}"))).status_code == 404
        assert (await client.get(_url(on, f"appointment-links/{good}"))).status_code == 404
    _scenario(go)


def test_results_filters_roles_and_the_switch(on):
    schema = on["schema"]
    mine, other = _doctor(schema, name="Dr Mine"), _doctor(schema, name="Dr Other")
    visits = [_visit(schema, NOON, doctor=mine), _visit(schema, NOON, doctor=other)]
    ops = _run(_add_user(on, "operations_manager"))

    async def go(client):
        admin, desk, manager = [_bearer(await _staff_login(client, u)) for u in (on["admin"], on["desk"], ops)]
        for visit, rating in zip(visits, (5, 1)):                                                      # the desk may still enter one
            body = {"visit_id": str(visit), "rating": rating}
            assert (await client.post("/api/v1/feedback", headers=desk, json=body)).status_code == 201
            assert (await client.post("/api/v1/feedback", headers=desk, json=body)).status_code == 409
        yesterday = datetime.combine(datetime.now(IST).date() - timedelta(days=1), time(23, 59), IST)
        await _exec(schema, "UPDATE feedback SET submitted_at = :t WHERE visit_id = :v", t=yesterday, v=visits[1])

        async def ratings(**params):
            return [r["rating"] for r in await _ok(await client.get("/api/v1/feedback", headers=admin, params=params))]
        today = datetime.now(IST).date()
        assert await ratings() == [5, 1] and await ratings(date_from=today.isoformat()) == [5]
        assert await ratings(date_to=(today - timedelta(days=1)).isoformat()) == [1] and await ratings(doctor_id=str(mine)) == [5]
        assert all(r["uhid"] is None for r in await _ok(await client.get("/api/v1/feedback", headers=manager)))
        assert (await client.get("/api/v1/feedback", headers=desk)).status_code == 403

        for who in (desk, manager):
            assert (await client.put("/api/v1/feedback/settings", headers=who, json={"enabled": False})).status_code == 403
        assert (await _ok(await client.put("/api/v1/feedback/settings", headers=admin, json={"enabled": False})))["enabled"] is False
        assert (await _ok(await client.get("/api/v1/feedback/settings", headers=admin))) == {"enabled": False, "link_ready": False}
    _scenario(go)
