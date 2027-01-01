"""HMS-R047 (A-24): online booking through the real app on PostgreSQL."""
import asyncio
import uuid
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

from app.models.tenant.outbox_event import OutboxEvent  # noqa: F401  (mapper)
from app.services.appointment_links import AppointmentLinkError, make_token, read_token
from app.services.tenant_provisioning import run_tenant_migrations_sync
from tests.test_facilities_a06 import _drop, _exec, _fetch, _run
from tests.test_public_field_api_a08 import _add_patient, _add_user, _bearer, _client, _create_tenant, _set_slug, _sign_in, _staff_login

IST = ZoneInfo("Asia/Kolkata")


def _phone():
    return f"9{uuid.uuid4().int % 10**9:09d}"


def _day(ahead=2) -> date:
    return datetime.now(IST).date() + timedelta(days=ahead)


def _at(day: date, hour: int, minute: int = 0) -> str:
    return datetime.combine(day, time(hour, minute), IST).astimezone(timezone.utc).isoformat()


def _doctor(schema, *, capacity=1, start="09:00", end="12:00", fee=500, name="Online Doctor") -> uuid.UUID:
    doctor, dept = uuid.uuid4(), uuid.uuid4()
    _run(_exec(schema, "INSERT INTO departments (id, name, is_active) VALUES (:d, :n, true)", d=dept, n=f"Dept {dept.hex[:6]}"))
    _run(_exec(schema, "INSERT INTO doctors (id, user_id, full_name, specialization, department_id, consultation_fee, is_active)"
                       " VALUES (:i, :u, :n, 'General', :d, :f, true)", i=doctor, u=uuid.uuid4(), n=name, d=dept, f=fee))
    for weekday in range(7):
        _run(_exec(schema, "INSERT INTO doctor_schedules (id, doctor_id, weekday, start_time, end_time, slot_duration_minutes, capacity,"
                           f" is_active, facility_id) VALUES (:i, :d, :w, '{start}', '{end}', 30, :c, true,"
                           " (SELECT id FROM facilities WHERE is_default))", i=uuid.uuid4(), d=doctor, w=weekday, c=capacity))
    return doctor


def _rules(schema, **rules):
    import json
    value = json.dumps({"enabled": True} | rules)
    _run(_exec(schema, "INSERT INTO hospital_settings (key, value) VALUES ('online_booking', CAST(:v AS jsonb))"
                       " ON CONFLICT (key) DO UPDATE SET value = excluded.value", v=value))


@pytest.fixture(scope="module")
def hospitals():
    made = [_run(_create_tenant("book")), _run(_create_tenant("other"))]
    try:
        for t in made:
            run_tenant_migrations_sync(t["schema"])
            _run(_set_slug(t))
            _run(_exec("public", "INSERT INTO tenant_features (id, tenant_id, feature, enabled) VALUES (:i, :t, 'appointments', true)"
                                 " ON CONFLICT DO NOTHING", i=uuid.uuid4(), t=t["id"]))
            _rules(t["schema"])
        made[0]["admin"] = _run(_add_user(made[0], "hospital_admin"))
        made[0]["desk"] = _run(_add_user(made[0], "receptionist"))
        yield made
    finally:
        for t in made:
            _run(_exec("public", "DELETE FROM public.users WHERE tenant_id = :t", t=t["id"]))
            _run(_drop(t["schema"]))


@pytest.fixture
def h(hospitals):
    _rules(hospitals[0]["schema"])
    return hospitals[0]


def _url(tenant, path):
    return f"/api/public/v1/{tenant['slug']}/{path}"


async def _ok(response, status=200):
    assert response.status_code == status, response.text
    return response.json()


async def _hold(client, h, auth, patient, doctor, slot):
    return await client.post(_url(h, "me/appointments/holds"), headers=auth,
                             json={"patient_id": str(patient), "doctor_id": str(doctor), "slot_time": slot})


async def _book(client, h, auth, patient, doctor, slot):
    held = await _ok(await _hold(client, h, auth, patient, doctor, slot), 201)
    return await _ok(await client.post(_url(h, f"me/appointments/{held['id']}/confirm"), headers=auth))


async def _free(client, h, doctor, day):
    days = await _ok(await client.get(_url(h, f"doctors/{doctor}/slots"), params={"from": day.isoformat(), "days": 1}))
    return [datetime.fromisoformat(s.replace("Z", "+00:00")).isoformat() for d in days for s in d["slots"]]


def _scenario(fn, **kw):
    async def go():
        async with _client(**kw) as client:
            await fn(client)
    _run(go())


# ── acceptance: from the website to the front desk ───────────────────────────

def test_a_new_patient_books_and_the_desk_sees_it(h):
    doctor, day = _doctor(h["schema"]), _day()
    slot, phone = _at(day, 10), _phone()

    async def go(client):
        info = await _ok(await client.get(_url(h, "booking")))
        assert info["open"] is True and info["hospital_name"] == "Hospital book"
        offered = {d["id"]: d for d in await _ok(await client.get(_url(h, "doctors")))}
        assert offered[str(doctor)]["consultation_fee"] == "500.00" and "user_id" not in offered[str(doctor)]
        assert slot in await _free(client, h, doctor, day)

        signed_in = await _sign_in(client, h, phone)
        assert signed_in["patients"] == []
        auth = _bearer(signed_in["access_token"])
        patient = await _ok(await client.post(_url(h, "me/patients"), headers=auth,
                                              json={"first_name": " Web  Patient ", "gender": "female", "age": 30}), 201)
        again = await client.post(_url(h, "me/patients"), headers=auth, json={"first_name": "web patient", "gender": "female", "age": 31})
        assert again.status_code == 409

        held = await _ok(await _hold(client, h, auth, patient["id"], doctor, slot), 201)
        assert held["status"] == "held" and held["hold_expires_at"] and held["hold_seconds_left"] > 60
        assert slot not in await _free(client, h, doctor, day)
        assert await _fetch(h["schema"], "SELECT 1 FROM notifications WHERE appointment_id = :a", a=uuid.UUID(held["id"])) == []
        for _ in range(2):                                                   # a second press books once
            booked = await _ok(await client.post(_url(h, f"me/appointments/{held['id']}/confirm"), headers=auth))
            assert booked["status"] == "scheduled" and booked["can_change"] is True and booked["hold_seconds_left"] is None
        sent = await _fetch(h["schema"], "SELECT template_key FROM notifications WHERE appointment_id = :a", a=uuid.UUID(held["id"]))
        assert [n["template_key"] for n in sent] == ["appt_confirmed"]

        staff = _bearer(await _staff_login(client, h["desk"]))
        [row] = [a for a in await _ok(await client.get("/api/v1/appointments", headers=staff, params={"date": day.isoformat()}))
                 if a["id"] == held["id"]]
        assert (row["status"], row["channel"], row["type"], row["patient_name"]) == ("scheduled", "web", "online", "Web Patient")
        mine = await _ok(await client.get(_url(h, "me/appointments"), headers=auth))
        assert [a["id"] for a in mine["upcoming"]] == [held["id"]] and "notes" not in mine["upcoming"][0]
        [audit] = await _fetch(h["schema"], "SELECT role, user_id, patient_id FROM audit_logs WHERE action = 'BOOKED_ONLINE'"
                                            " AND resource_id = :a", a=held["id"])
        assert audit["role"] == "patient" and audit["user_id"] is None and str(audit["patient_id"]) == patient["id"]
    _scenario(go)


# ── moving and cancelling, within the hospital's rules ───────────────────────

def test_move_and_cancel_until_the_limit(h):
    phone, day = _phone(), _day()
    doctor, patient = _doctor(h["schema"]), _add_patient(h["schema"], "Mover", phone)

    async def go(client):
        auth = _bearer((await _sign_in(client, h, phone))["access_token"])
        booked = await _book(client, h, auth, patient, doctor, _at(day, 10))
        moved = await _ok(await client.post(_url(h, f"me/appointments/{booked['id']}/move"), headers=auth, json={"slot_time": _at(day, 11)}))
        assert datetime.fromisoformat(moved["slot_time"]) == datetime.fromisoformat(_at(day, 11))
        assert _at(day, 10) in await _free(client, h, doctor, day) and _at(day, 11) not in await _free(client, h, doctor, day)
        soon = (datetime.now(timezone.utc) + timedelta(minutes=90)).isoformat()
        await _exec(h["schema"], "UPDATE appointments SET slot_time = :s WHERE id = :a", s=datetime.fromisoformat(soon), a=uuid.UUID(booked["id"]))
        for action, body in (("move", {"slot_time": _at(day, 10)}), ("cancel", {})):
            late = await client.post(_url(h, f"me/appointments/{booked['id']}/{action}"), headers=auth, json=body)
            assert late.status_code == 409 and "too late" in late.json()["detail"]
        await _exec(h["schema"], "UPDATE appointments SET slot_time = :s WHERE id = :a", s=datetime.fromisoformat(_at(day, 11)), a=uuid.UUID(booked["id"]))
        gone = await _ok(await client.post(_url(h, f"me/appointments/{booked['id']}/cancel"), headers=auth, json={"reason": "Feeling better"}))
        assert gone["status"] == "cancelled" and gone["can_change"] is False
        [row] = await _fetch(h["schema"], "SELECT cancel_reason FROM appointments WHERE id = :a", a=uuid.UUID(booked["id"]))
        assert row["cancel_reason"] == "cancelled online by the patient: Feeling better"
        mine = await _ok(await client.get(_url(h, "me/appointments"), headers=auth))
        assert mine["upcoming"] == [] and [a["status"] for a in mine["past"]] == ["cancelled"]
    _scenario(go)


def test_the_hospitals_rules_limit_what_can_be_booked(h):
    phone = _phone()
    doctor, hidden = _doctor(h["schema"], start="00:00", end="23:30"), _doctor(h["schema"])
    patient = _add_patient(h["schema"], "Ruler", phone)
    _rules(h["schema"], days_ahead=3, min_notice_minutes=2880, hidden_doctor_ids=[str(hidden)])

    async def go(client):
        auth = _bearer((await _sign_in(client, h, phone))["access_token"])
        assert str(hidden) not in {d["id"] for d in await _ok(await client.get(_url(h, "doctors")))}
        assert (await client.get(_url(h, f"doctors/{hidden}/slots"))).status_code == 404
        assert (await _hold(client, h, auth, patient, hidden, _at(_day(3), 10))).status_code == 404
        assert await _free(client, h, doctor, _day(1)) == [] and await _free(client, h, doctor, _day(4)) == []
        assert len(await _free(client, h, doctor, _day(3))) > 0
        for day in (_day(1), _day(4)):
            assert (await _hold(client, h, auth, patient, doctor, _at(day, 10))).status_code == 409
        assert (await _hold(client, h, auth, patient, doctor, _at(_day(3), 10, 7))).status_code == 409    # no such slot
    _scenario(go)


def test_turned_off_nothing_can_be_booked_or_changed(h):
    phone = _phone()
    doctor, patient = _doctor(h["schema"]), _add_patient(h["schema"], "Closed", phone)

    async def go(client):
        auth = _bearer((await _sign_in(client, h, phone))["access_token"])
        booked = await _book(client, h, auth, patient, doctor, _at(_day(), 10))
        for turn_off, turn_on in (
                ("UPDATE {s}.hospital_settings SET value = '{{\"enabled\": false}}' WHERE key = 'online_booking'",
                 "UPDATE {s}.hospital_settings SET value = '{{\"enabled\": true}}' WHERE key = 'online_booking'"),
                ("UPDATE public.tenant_features SET enabled = false WHERE tenant_id = '{t}' AND feature = 'appointments'",
                 "UPDATE public.tenant_features SET enabled = true WHERE tenant_id = '{t}' AND feature = 'appointments'")):
            await _forget(h)
            await _exec("public", turn_off.format(s=h["schema"], t=h["id"]))
            assert (await _ok(await client.get(_url(h, "booking"))))["open"] is False
            assert await _ok(await client.get(_url(h, "doctors"))) == []
            assert (await _hold(client, h, auth, patient, doctor, _at(_day(), 11))).status_code == 409
            assert (await client.post(_url(h, f"me/appointments/{booked['id']}/cancel"), headers=auth, json={})).status_code == 409
            [mine] = (await _ok(await client.get(_url(h, "me/appointments"), headers=auth)))["upcoming"]
            assert mine["can_change"] is False
            await _forget(h)
            await _exec("public", turn_on.format(s=h["schema"], t=h["id"]))
    _scenario(go)


async def _forget(h):
    from app.core.redis_client import get_redis
    await get_redis().delete(f"tenant:features:{h['id']}")


# ── whose appointment it is ──────────────────────────────────────────────────

def test_only_ones_own_appointments_and_hospital(h, hospitals):
    mine, theirs = _phone(), _phone()
    doctor = _doctor(h["schema"])
    me, them = _add_patient(h["schema"], "Mine", mine), _add_patient(h["schema"], "Theirs", theirs)

    async def go(client):
        auth, other = [_bearer((await _sign_in(client, h, p))["access_token"]) for p in (mine, theirs)]
        booked = await _book(client, h, other, them, doctor, _at(_day(), 10))
        assert (await _hold(client, h, auth, them, doctor, _at(_day(), 11))).status_code == 404
        for action, body in (("confirm", None), ("move", {"slot_time": _at(_day(), 11)}), ("cancel", {})):
            assert (await client.post(_url(h, f"me/appointments/{booked['id']}/{action}"), headers=auth, json=body)).status_code == 404
        assert (await _ok(await client.get(_url(h, "me/appointments"), headers=auth)))["upcoming"] == []
        assert (await client.get(_url(hospitals[1], "me/appointments"), headers=auth)).status_code == 403
        assert (await client.get(_url(h, "me/appointments"))).status_code == 401
        staff = _bearer(await _staff_login(client, h["desk"]))
        assert (await client.get(_url(h, "me/appointments"), headers=staff)).status_code == 403
        await _exec(h["schema"], "UPDATE patients SET is_active = false WHERE id = :p", p=me)
        assert (await _hold(client, h, auth, me, doctor, _at(_day(), 11))).status_code == 404
    _scenario(go)


# ── limits against blocking a doctor's day ───────────────────────────────────

def test_one_hold_one_visit_a_day_and_a_ceiling_per_phone(h, monkeypatch):
    from app.core.config import settings
    monkeypatch.setattr(settings, "BOOKING_MAX_OPEN_PER_PHONE", 2)
    phone = _phone()
    doctor, second = _doctor(h["schema"]), _doctor(h["schema"])
    patient, child = _add_patient(h["schema"], "Parent", phone), _add_patient(h["schema"], "Child", phone)

    async def go(client):
        auth = _bearer((await _sign_in(client, h, phone))["access_token"])
        first = await _ok(await _hold(client, h, auth, patient, doctor, _at(_day(), 9)), 201)
        await _ok(await _hold(client, h, auth, patient, doctor, _at(_day(), 10)), 201)          # frees 09:00
        assert _at(_day(), 9) in await _free(client, h, doctor, _day())
        assert (await client.post(_url(h, f"me/appointments/{first['id']}/confirm"), headers=auth)).status_code == 409
        await _book(client, h, auth, patient, doctor, _at(_day(), 10, 30))
        assert (await _hold(client, h, auth, patient, doctor, _at(_day(), 11))).status_code == 409   # same doctor, same day
        await _book(client, h, auth, child, doctor, _at(_day(), 11))
        full = await _hold(client, h, auth, patient, second, _at(_day(), 11))
        assert full.status_code == 409 and "already has 2 appointments" in full.json()["detail"]
        mine = await _ok(await client.get(_url(h, "me/appointments"), headers=auth))
        assert len(mine["upcoming"]) == 2 and mine["past"] == []                               # no trace of the freed holds
    _scenario(go)


def test_rate_limits_and_no_writing_without_redis(h, monkeypatch):
    from app.core.config import settings
    monkeypatch.setattr(settings, "BOOKING_LIMIT_PER_PHONE", 2)
    phone = _phone()
    doctor, patient = _doctor(h["schema"]), _add_patient(h["schema"], "Limited", phone)
    tokens = {}

    async def go(client):
        tokens["auth"] = auth = _bearer((await _sign_in(client, h, phone))["access_token"])
        codes = [(await _hold(client, h, auth, patient, doctor, _at(_day(), 9 + n))).status_code for n in range(3)]
        assert codes == [201, 201, 429]
    _scenario(go)

    from types import SimpleNamespace
    from unittest.mock import AsyncMock
    down = SimpleNamespace(incr=AsyncMock(side_effect=ConnectionError("down")), expire=AsyncMock())

    async def without_redis(client):
        assert (await client.get(_url(h, "doctors"))).status_code == 200
        assert (await _hold(client, h, tokens["auth"], patient, doctor, _at(_day(), 10))).status_code == 503
    _scenario(without_redis, redis=down)


def test_an_expired_hold_is_not_booked(h):
    phone = _phone()
    doctor, patient = _doctor(h["schema"]), _add_patient(h["schema"], "Slow", phone)

    async def go(client):
        auth = _bearer((await _sign_in(client, h, phone))["access_token"])
        held = await _ok(await _hold(client, h, auth, patient, doctor, _at(_day(), 9)), 201)
        await _exec(h["schema"], "UPDATE appointments SET hold_expires_at = now() - interval '1 second' WHERE id = :a", a=uuid.UUID(held["id"]))
        late = await client.post(_url(h, f"me/appointments/{held['id']}/confirm"), headers=auth)
        assert late.status_code == 409 and "expired" in late.json()["detail"]
        assert await _fetch(h["schema"], "SELECT 1 FROM audit_logs WHERE action = 'BOOKED_ONLINE' AND resource_id = :a", a=held["id"]) == []
    _scenario(go)


# ── several at once (PostgreSQL) ─────────────────────────────────────────────

def test_the_last_place_goes_to_one_phone(h):
    doctor, phones = _doctor(h["schema"]), [_phone() for _ in range(4)]
    patients = [_add_patient(h["schema"], "Racer", p) for p in phones]

    async def go(client):
        auths = [_bearer((await _sign_in(client, h, p))["access_token"]) for p in phones]
        answers = await asyncio.gather(*(_hold(client, h, a, p, doctor, _at(_day(), 9)) for a, p in zip(auths, patients)))
        assert sorted(r.status_code for r in answers) == [201, 409, 409, 409]
    _scenario(go)


def test_two_requests_of_one_phone_keep_one_hold(h):
    phone = _phone()
    doctor, patient = _doctor(h["schema"]), _add_patient(h["schema"], "Double", phone)

    async def go(client):
        auth = _bearer((await _sign_in(client, h, phone))["access_token"])
        answers = await asyncio.gather(*(_hold(client, h, auth, patient, doctor, _at(_day(), 9 + n)) for n in range(3)))
        assert [r.status_code for r in answers] == [201, 201, 201]
        live = await _fetch(h["schema"], "SELECT id FROM appointments WHERE patient_id = :p AND status = 'held'", p=patient)
        assert len(live) == 1
    _scenario(go)


# ── privacy notice ───────────────────────────────────────────────────────────

def test_the_privacy_notice_is_answered_first(hospitals):
    h = hospitals[1]
    _run(_exec(h["schema"], "INSERT INTO privacy_notices (id, version, text_en) VALUES (:i, 1, 'How this hospital uses your data.')", i=uuid.uuid4()))
    phone = _phone()
    doctor, known = _doctor(h["schema"]), _add_patient(h["schema"], "Known", phone)
    answer = {"notice_version": 1, "purposes": {"treatment": True, "messaging": False, "research": False}}

    async def go(client):
        auth = _bearer((await _sign_in(client, h, phone))["access_token"])
        assert (await _hold(client, h, auth, known, doctor, _at(_day(), 9))).status_code == 409
        given = await _ok(await client.post(_url(h, "me/consents"), headers=auth, json={"patient_id": str(known), **answer}), 201)
        assert given["needs_consent"] is False
        await _ok(await _hold(client, h, auth, known, doctor, _at(_day(), 9)), 201)
        new = {"first_name": "Newly", "gender": "male", "dob": "2001-02-03"}
        assert (await client.post(_url(h, "me/patients"), headers=auth, json=new)).status_code == 409
        added = await _ok(await client.post(_url(h, "me/patients"), headers=auth, json={**new, "consent": answer}), 201)
        rows = await _fetch(h["schema"], "SELECT DISTINCT channel FROM patient_consents WHERE patient_id = :p", p=uuid.UUID(added["id"]))
        assert rows == [{"channel": "public"}]
        await _ok(await _hold(client, h, auth, added["id"], doctor, _at(_day(), 10)), 201)      # without signing in again
    _scenario(go)


@pytest.mark.parametrize("bad", [{"first_name": "<b>x"}, {"first_name": "Call 99"}, {"first_name": " "}, {"age": None},
                                 {"dob": "2999-01-01"}, {"gender": "x"}, {"rate_plan_id": str(uuid.uuid4())}, {"phone": "9000000000"}])
def test_what_a_new_patient_may_send(h, bad):
    async def go(client):
        auth = _bearer((await _sign_in(client, h, _phone()))["access_token"])
        body = {"first_name": "Good", "gender": "male", "age": 20} | bad
        assert (await client.post(_url(h, "me/patients"), headers=auth, json=body)).status_code == 422
    _scenario(go)


# ── the link in a message ────────────────────────────────────────────────────

def test_the_link_opens_one_appointment_and_answers_an_absent_doctor(h, hospitals):
    phone = _phone()
    doctor, patient = _doctor(h["schema"]), _add_patient(h["schema"], "Linked", phone)

    async def go(client):
        auth = _bearer((await _sign_in(client, h, phone))["access_token"])
        booked = await _book(client, h, auth, patient, doctor, _at(_day(), 10))
        appt = uuid.UUID(booked["id"])
        token = make_token(h["schema"], appt, datetime.now(timezone.utc) + timedelta(days=3))
        staff = _bearer(await _staff_login(client, h["desk"]))
        away = await client.post("/api/v1/schedule-disruptions", headers=staff, json={
            "doctor_id": str(doctor), "disruption_type": "leave", "start_at": _at(_day(), 0), "end_at": _at(_day(3), 0)})
        assert away.status_code in (200, 201), away.text
        # even minutes before the slot, as it is the hospital that cannot keep the time
        seen = await _ok(await client.get(_url(h, f"appointment-links/{token}")))
        assert seen["doctor_unavailable"] is True and seen["can_change"] is True and seen["patient_first_name"] == "Linked"
        moved = await _ok(await client.post(_url(h, f"appointment-links/{token}/move"), json={"slot_time": _at(_day(3), 10)}))
        assert moved["doctor_unavailable"] is False
        [row] = await _fetch(h["schema"], "SELECT disruption_reply, status FROM appointments WHERE id = :a", a=appt)
        assert row == {"disruption_reply": "reschedule", "status": "scheduled"}
        assert (await _ok(await client.post(_url(h, f"appointment-links/{token}/cancel"), json={})))["status"] == "cancelled"
        expired = make_token(h["schema"], appt, datetime.now(timezone.utc) - timedelta(seconds=1))
        for bad in (expired, token[:-2] + ("AA" if token[-2:] != "AA" else "BB"), "x", token + "é"):
            assert (await client.get(_url(h, f"appointment-links/{bad}"))).status_code == 404
        assert (await client.get(_url(hospitals[1], f"appointment-links/{token}"))).status_code == 404
    _scenario(go)
    with pytest.raises(AppointmentLinkError):
        read_token("another", make_token(h["schema"], uuid.uuid4(), datetime.now(timezone.utc) + timedelta(days=1)))


def test_the_link_is_made_when_the_message_is_sent(h, monkeypatch):
    from app.core.config import settings
    from app.services.notification_delivery import NotificationDelivery
    from app.worker.outbox_consumer import OutboxMessage
    monkeypatch.setattr(settings, "PUBLIC_BASE_URL", "https://hms.example.test/")
    phone, sent = _phone(), []
    doctor, patient = _doctor(h["schema"]), _add_patient(h["schema"], "Messaged", phone)
    _run(_exec(h["schema"], "INSERT INTO notification_templates (id, template_key, channel, language, provider, provider_template_ref, variables,"
                            " buttons, has_document, is_active) VALUES (:i, 'appt_confirmed', 'sms', 'en', 'msg91', 'ref',"
                            " '[\"patient_name\", \"appointment_link\"]', '[]', false, true)", i=uuid.uuid4()))

    class Vendor:
        provider_name = "msg91"

        async def send_template(self, **kw):
            sent.append(kw["values"])
            return {"request_id": "r"}

    async def resolve(schema, channel):
        return Vendor() if channel == "sms" else None

    async def go(client):
        auth = _bearer((await _sign_in(client, h, phone))["access_token"])
        booked = await _book(client, h, auth, patient, doctor, _at(_day(), 10))
        [event] = await _fetch(h["schema"], "SELECT e.id, event_type, aggregate_type, aggregate_id, payload, attempts, e.created_at FROM outbox_events e"
                                            " JOIN notifications n ON n.id = e.aggregate_id WHERE n.appointment_id = :a", a=uuid.UUID(booked["id"]))
        await NotificationDelivery(resolve_client=resolve).handle_requested(OutboxMessage(tenant_schema=h["schema"], **event))
        [[name, link]] = sent
        assert name == "Messaged" and link.startswith(f"https://hms.example.test/book/{h['slug']}/appointment/") and len(link) < 140
        seen = await _ok(await client.get(_url(h, f"appointment-links/{link.rsplit('/', 1)[1]}")))
        assert seen["id"] == booked["id"]
        [row] = await _fetch(h["schema"], "SELECT variables::text AS v FROM notifications WHERE appointment_id = :a", a=uuid.UUID(booked["id"]))
        assert "book/" not in row["v"]
    _scenario(go)


# ── settings and cache ───────────────────────────────────────────────────────

def test_the_admin_sets_the_rules(h):
    doctor = _doctor(h["schema"])

    async def go(client):
        admin, desk = [_bearer(await _staff_login(client, h[r])) for r in ("admin", "desk")]
        url = "/api/v1/settings/online-booking"
        seen = await _ok(await client.get(url, headers=admin))
        keys = await _ok(await client.get("/api/v1/notification-templates/keys", headers=admin))
        assert {k["template_key"] for k in keys if "appointment_link" in k["description"]} == {
            "appt_confirmed", "appt_rescheduled", "appt_reminder", "doctor_unavailable"}
        assert seen["enabled"] is True and seen["page_path"] == f"/book/{h['slug']}" and seen["sms_ready"] is False
        for call in (client.get(url, headers=desk), client.put(url, headers=desk, json={})):
            assert (await call).status_code == 403
        new = {"enabled": True, "days_ahead": 14, "min_notice_minutes": 30, "change_until_hours": 4, "hidden_doctor_ids": [str(doctor)]}
        saved = await _ok(await client.put(url, headers=admin, json=new))
        assert {k: saved[k] for k in new} == new
        assert str(doctor) not in {d["id"] for d in await _ok(await client.get(_url(h, "doctors")))}
        for bad in ({"days_ahead": 0}, {"hidden_doctor_ids": [str(uuid.uuid4())]}, {"other": 1}):
            assert (await client.put(url, headers=admin, json=new | bad)).status_code == 422
    _scenario(go)


def test_a_booking_at_the_desk_reaches_the_page_through_the_worker(h):
    from app.services import booking_cache
    from app.worker.outbox_consumer import HandlerRegistry, OutboxMessage
    doctor, patient = _doctor(h["schema"]), _add_patient(h["schema"], "Desk", _phone())
    registry = HandlerRegistry()
    booking_cache.register(registry)

    async def go(client):
        slot, desk = _at(_day(), 10), _bearer(await _staff_login(client, h["desk"]))
        assert slot in await _free(client, h, doctor, _day())
        booked = await _ok(await client.post("/api/v1/appointments", headers=desk, json={
            "patient_id": str(patient), "doctor_id": str(doctor), "slot_time": slot, "channel": "phone"}), 201)
        [event] = await _fetch(h["schema"], "SELECT id, event_type, aggregate_type, aggregate_id, payload, attempts, created_at FROM outbox_events"
                                            " WHERE aggregate_id = :a AND event_type = 'appointment.booked'", a=uuid.UUID(booked["id"]))
        await registry.get("appointment.booked")(OutboxMessage(tenant_schema=h["schema"], **event))
        assert slot not in await _free(client, h, doctor, _day())
    _scenario(go)
