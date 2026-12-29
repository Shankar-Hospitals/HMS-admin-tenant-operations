"""
A-08 — Public and field API foundation.

Acceptance criteria (all through the real ASGI app on PostgreSQL):
  * OTP flow with mocked MSG91 (send → worker delivers via MSG91 → verify → tokens, family list,
    refresh rotation, replay revokes, logout);
  * rate-limit lockout (send per phone / per IP, verify per phone, fail-closed without Redis);
  * cross-route token rejection (patient/field tokens on /api/v1, staff tokens on public/field routes,
    patient/field refresh tokens on the staff refresh endpoint, field staff on the staff login);
  * tenant slug isolation (unknown slug, token of another tenant, challenge of another tenant).

Also: field-staff device binding (first login registers, other device refused, admin release),
migration 0102 (slug back-fill, tables, downgrade).
"""
import uuid
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text

from app.core.security import hash_password
from app.services.tenant_provisioning import run_tenant_migrations_sync
from tests.test_facilities_a06 import _alembic, _columns, _drop, _engine, _exec, _fetch, _run

PASSWORD = "Passw0rd!x"


# ── fakes ─────────────────────────────────────────────────────────────────────

class FakeRedis:
    def __init__(self):
        self.counts = {}

    async def incr(self, key):
        self.counts[key] = self.counts.get(key, 0) + 1
        return self.counts[key]

    async def expire(self, key, seconds):
        return True


class FakeMsg91:
    def __init__(self):
        self.sent = []

    async def send_otp(self, *, to, otp, expiry_minutes=None, otp_length=6):
        self.sent.append({"to": to, "otp": otp, "expiry_minutes": expiry_minutes})
        return {"type": "success"}


# ── fixtures ──────────────────────────────────────────────────────────────────

async def _create_tenant(name: str) -> dict:
    schema = f"a08{name}_{uuid.uuid4().hex[:6]}"
    tenant_id = uuid.uuid4()
    engine = _engine("public")
    async with engine.begin() as conn:
        await conn.execute(text(f'CREATE SCHEMA "{schema}"'))
        await conn.execute(text(
            "INSERT INTO public.tenants (id, schema_name, hospital_name, contact_email, is_active,"
            " display_token, timezone, created_at, updated_at)"
            " VALUES (:i, :s, :h, :e, true, :d, 'Asia/Kolkata', now(), now())"),
            {"i": tenant_id, "s": schema, "h": f"Hospital {name}",
             "e": f"{schema}@example.test", "d": uuid.uuid4().hex})
    await engine.dispose()
    return {"id": tenant_id, "schema": schema, "slug": schema.replace("_", "-")}


async def _set_slug(tenant: dict) -> None:
    """After migrating: earlier tests may leave the public schema below head (``slug`` added in 0102)."""
    await _exec("public", "UPDATE public.tenants SET slug = :slug WHERE id = :i", slug=tenant["slug"], i=tenant["id"])


async def _add_user(tenant: dict, role: str, must_change: bool = False) -> dict:
    user_id = uuid.uuid4()
    username = f"{role[:5]}{user_id.hex[:8]}"
    engine = _engine("public")
    async with engine.begin() as conn:
        await conn.execute(text(
            "INSERT INTO public.users (id, tenant_id, tenant_name, username, hashed_password, full_name, role,"
            " is_active, must_change_password, created_at, updated_at)"
            " VALUES (:id, :t, :tn, :u, :h, :n, :r, true, :m, now(), now())"),
            {"id": user_id, "t": tenant["id"], "tn": tenant["schema"], "u": username,
             "h": hash_password(PASSWORD), "n": f"{role} user", "r": role, "m": must_change})
    await engine.dispose()
    return {"id": user_id, "username": username}


def _add_patient(schema: str, first_name: str, phone: str) -> uuid.UUID:
    patient_id = uuid.uuid4()
    _run(_exec(schema, "INSERT INTO patients (id, uhid, first_name, last_name, gender, phone)"
                       " VALUES (:p, :u, :f, 'Test', 'female', :ph)",
               p=patient_id, u=f"A8-{uuid.uuid4().hex[:8]}", f=first_name, ph=phone))
    return patient_id


@pytest.fixture(scope="module")
def tenants():
    a, b = _run(_create_tenant("a")), _run(_create_tenant("b"))
    try:
        for tenant in (a, b):
            run_tenant_migrations_sync(tenant["schema"])
            _run(_set_slug(tenant))
        a["family"] = [_add_patient(a["schema"], "Asha", "+91 98765 43210"),
                       _add_patient(a["schema"], "Ravi", "9876543210")]
        a["other"] = _add_patient(a["schema"], "Other", "9123456780")
        b["patient"] = _add_patient(b["schema"], "Bina", "9876543210")     # same phone, other hospital
        a["admin"] = _run(_add_user(a, "hospital_admin"))
        a["field"] = _run(_add_user(a, "field_staff"))
        b["field"] = _run(_add_user(b, "field_staff"))
        yield {"a": a, "b": b}
    finally:
        async def _cleanup():
            engine = _engine("public")
            async with engine.begin() as conn:
                for tenant in (a, b):
                    await conn.execute(text("DELETE FROM public.users WHERE tenant_id = :t"), {"t": tenant["id"]})
            await engine.dispose()
        _run(_cleanup())
        for tenant in (a, b):
            _run(_drop(tenant["schema"]))


@asynccontextmanager
async def _client(redis=None):
    """The real app (middleware, routers) with a fake rate-limit store."""
    import app.core.redis_client as redis_client
    from app.core import rate_limit
    from app.db.engine import engine as app_engine
    from app.main import app

    redis_client._client = None
    await app_engine.dispose()
    with patch.object(rate_limit, "get_redis", return_value=redis or FakeRedis()):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            yield client
    await app_engine.dispose()
    redis_client._client = None


def _bearer(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


async def _deliver_otps(schema: str, msg91: FakeMsg91) -> None:
    """Run the worker handler for pending OTP events (MSG91 mocked)."""
    from app.services.patient_otp_delivery import PatientOtpDelivery
    from app.worker.outbox_consumer import OutboxMessage

    rows = await _fetch(schema, "SELECT id, event_type, aggregate_type, aggregate_id, payload, attempts, created_at"
                                " FROM outbox_events WHERE event_type = 'patient.otp_requested' AND status = 'pending'"
                                " ORDER BY created_at")

    async def resolve(tenant_schema, channel):
        assert (tenant_schema, channel) == (schema, "sms")
        return msg91

    delivery = PatientOtpDelivery(resolve_client=resolve)
    for row in rows:
        await delivery.handle(OutboxMessage(tenant_schema=schema, **row))
        await _exec(schema, "UPDATE outbox_events SET status = 'done' WHERE id = :i", i=row["id"])


async def _sign_in(client, tenant, phone="9876543210", msg91=None) -> dict:
    msg91 = msg91 or FakeMsg91()
    sent = await client.post(f"/api/public/v1/{tenant['slug']}/auth/otp/send", json={"phone": phone})
    assert sent.status_code == 202, sent.text
    await _deliver_otps(tenant["schema"], msg91)
    verified = await client.post(f"/api/public/v1/{tenant['slug']}/auth/otp/verify",
                                 json={"challenge_id": sent.json()["challenge_id"], "otp": msg91.sent[-1]["otp"]})
    assert verified.status_code == 200, verified.text
    return verified.json()


async def _staff_login(client, user) -> str:
    response = await client.post("/api/v1/auth/login", json={"login_id": user["username"], "password": PASSWORD})
    assert response.status_code == 200, response.text
    return response.json()["access_token"]


async def _field_login(client, user, device="device-0001"):
    return await client.post("/api/field/v1/auth/login",
                             json={"login_id": user["username"], "password": PASSWORD, "device_id": device})


# ── acceptance: OTP flow (MSG91 mocked) ───────────────────────────────────────

def test_otp_flow_issues_patient_tokens_for_the_family(tenants):
    a = tenants["a"]

    async def scenario():
        msg91 = FakeMsg91()
        async with _client() as client:
            sent = await client.post(f"/api/public/v1/{a['slug']}/auth/otp/send", json={"phone": "+91 98765-43210"})
            assert sent.status_code == 202
            challenge_id = sent.json()["challenge_id"]

            # the request only queued an outbox event: nothing sent yet, no code in the payload
            [event] = await _fetch(a["schema"], "SELECT payload FROM outbox_events WHERE aggregate_id = :c",
                                   c=uuid.UUID(challenge_id))
            assert event["payload"] == {"challenge_id": challenge_id}
            [row] = await _fetch(a["schema"], "SELECT phone, code_hash, code_ciphertext, sent_at"
                                              " FROM patient_otp_challenges WHERE id = :c", c=uuid.UUID(challenge_id))
            assert row["phone"] == "9876543210" and row["sent_at"] is None and row["code_ciphertext"]

            await _deliver_otps(a["schema"], msg91)
            [message] = msg91.sent
            assert message["to"] == "9876543210" and len(message["otp"]) == 6 and message["expiry_minutes"] >= 1
            [row] = await _fetch(a["schema"], "SELECT code_hash, code_ciphertext, sent_at FROM patient_otp_challenges"
                                              " WHERE id = :c", c=uuid.UUID(challenge_id))
            assert row["code_ciphertext"] is None and row["sent_at"] is not None
            assert message["otp"] not in row["code_hash"]
            await _deliver_otps(a["schema"], msg91)                     # never sent twice
            assert len(msg91.sent) == 1

            wrong = "000000" if message["otp"] != "000000" else "111111"
            bad = await client.post(f"/api/public/v1/{a['slug']}/auth/otp/verify",
                                    json={"challenge_id": challenge_id, "otp": wrong})
            assert bad.status_code == 400
            good = await client.post(f"/api/public/v1/{a['slug']}/auth/otp/verify",
                                     json={"challenge_id": challenge_id, "otp": message["otp"]})
            assert good.status_code == 200, good.text
            body = good.json()
            assert {p["id"] for p in body["patients"]} == {str(i) for i in a["family"]}   # not a["other"]
            assert {p["first_name"] for p in body["patients"]} == {"Asha", "Ravi"}
            again = await client.post(f"/api/public/v1/{a['slug']}/auth/otp/verify",
                                      json={"challenge_id": challenge_id, "otp": message["otp"]})
            assert again.status_code == 400                             # a code works once

            me = await client.get(f"/api/public/v1/{a['slug']}/me", headers=_bearer(body["access_token"]))
            assert me.status_code == 200 and [p["first_name"] for p in me.json()["patients"]] == ["Asha", "Ravi"]

            rotated = await client.post(f"/api/public/v1/{a['slug']}/auth/refresh",
                                        json={"refresh_token": body["refresh_token"]})
            assert rotated.status_code == 200
            replay = await client.post(f"/api/public/v1/{a['slug']}/auth/refresh",
                                       json={"refresh_token": body["refresh_token"]})
            assert replay.status_code == 401                            # old refresh token replayed …
            after = await client.post(f"/api/public/v1/{a['slug']}/auth/refresh",
                                      json={"refresh_token": rotated.json()["refresh_token"]})
            assert after.status_code == 401                             # … so the whole session ended
            me = await client.get(f"/api/public/v1/{a['slug']}/me", headers=_bearer(rotated.json()["access_token"]))
            assert me.status_code == 401

            second = await _sign_in(client, a)
            out = await client.post(f"/api/public/v1/{a['slug']}/auth/logout",
                                    json={"refresh_token": second["refresh_token"]})
            assert out.status_code == 204
            me = await client.get(f"/api/public/v1/{a['slug']}/me", headers=_bearer(second["access_token"]))
            assert me.status_code == 401

    _run(scenario())


def test_unknown_phone_gets_the_same_answer_and_an_empty_patient_list(tenants):
    a = tenants["a"]

    async def scenario():
        async with _client() as client:
            body = await _sign_in(client, a, phone="9000011111")
            assert body["patients"] == []

    _run(scenario())


@pytest.mark.parametrize("phone", ["12345", "5876543210", "98765432101", "abcdefghij"])
def test_invalid_phone_is_rejected(tenants, phone):
    a = tenants["a"]

    async def scenario():
        async with _client() as client:
            response = await client.post(f"/api/public/v1/{a['slug']}/auth/otp/send", json={"phone": phone})
            assert response.status_code == 422

    _run(scenario())


def test_unconfigured_msg91_records_the_failure_without_the_code(tenants):
    from app.services.patient_otp_delivery import PatientOtpDelivery
    from app.worker.outbox_consumer import OutboxMessage

    a = tenants["a"]

    async def scenario():
        async with _client() as client:
            sent = await client.post(f"/api/public/v1/{a['slug']}/auth/otp/send", json={"phone": "9000022222"})
        challenge_id = sent.json()["challenge_id"]
        [row] = await _fetch(a["schema"], "SELECT id, event_type, aggregate_type, aggregate_id, payload, attempts,"
                                          " created_at FROM outbox_events WHERE aggregate_id = :c",
                             c=uuid.UUID(challenge_id))

        async def no_client(schema, channel):
            return None

        await PatientOtpDelivery(resolve_client=no_client).handle(OutboxMessage(tenant_schema=a["schema"], **row))
        [challenge] = await _fetch(a["schema"], "SELECT send_error, sent_at, code_ciphertext"
                                                " FROM patient_otp_challenges WHERE id = :c", c=uuid.UUID(challenge_id))
        assert challenge == {"send_error": "SMS is not configured", "sent_at": None, "code_ciphertext": None}

    _run(scenario())


# ── acceptance: rate-limit lockout ────────────────────────────────────────────

def test_otp_send_is_limited_per_phone_and_per_ip(tenants, monkeypatch):
    from app.core.config import settings

    a = tenants["a"]
    monkeypatch.setattr(settings, "OTP_SEND_LIMIT_PER_PHONE", 2)
    monkeypatch.setattr(settings, "OTP_SEND_LIMIT_PER_IP", 3)

    async def scenario():
        async with _client() as client:
            url = f"/api/public/v1/{a['slug']}/auth/otp/send"
            codes = [(await client.post(url, json={"phone": "9000033333"})).status_code for _ in range(3)]
            assert codes == [202, 202, 429]                              # per phone
            assert (await client.post(url, json={"phone": "9000044444"})).status_code == 429   # per IP (4th)

    _run(scenario())


def test_verify_attempts_lock_out_the_code_and_the_phone(tenants, monkeypatch):
    from app.core.config import settings

    a = tenants["a"]
    monkeypatch.setattr(settings, "OTP_MAX_VERIFY_ATTEMPTS", 3)
    monkeypatch.setattr(settings, "OTP_VERIFY_LIMIT_PER_PHONE", 5)

    async def scenario():
        msg91 = FakeMsg91()
        async with _client() as client:
            base = f"/api/public/v1/{a['slug']}/auth/otp"
            first = (await client.post(f"{base}/send", json={"phone": "9000055555"})).json()["challenge_id"]
            await _deliver_otps(a["schema"], msg91)
            code = msg91.sent[-1]["otp"]
            wrong = "000000" if code != "000000" else "111111"
            for _ in range(3):
                assert (await client.post(f"{base}/verify", json={"challenge_id": first, "otp": wrong})).status_code == 400
            # the code is now locked even with the right digits
            assert (await client.post(f"{base}/verify", json={"challenge_id": first, "otp": code})).status_code == 400

            second = (await client.post(f"{base}/send", json={"phone": "9000055555"})).json()["challenge_id"]
            await _deliver_otps(a["schema"], msg91)
            # 4 attempts used on this phone; the 5th is allowed, the 6th is locked out (429)
            assert (await client.post(f"{base}/verify", json={"challenge_id": second, "otp": wrong})).status_code == 400
            locked = await client.post(f"{base}/verify", json={"challenge_id": second, "otp": msg91.sent[-1]["otp"]})
            assert locked.status_code == 429

    _run(scenario())


def test_otp_endpoints_fail_closed_without_redis_but_other_public_routes_stay_open(tenants):
    a = tenants["a"]
    broken = SimpleNamespace(incr=AsyncMock(side_effect=ConnectionError("down")), expire=AsyncMock())

    async def scenario():
        async with _client(redis=broken) as client:
            sent = await client.post(f"/api/public/v1/{a['slug']}/auth/otp/send", json={"phone": "9000066666"})
            assert sent.status_code == 503
            verify = await client.post(f"/api/public/v1/{a['slug']}/auth/otp/verify",
                                       json={"challenge_id": str(uuid.uuid4()), "otp": "123456"})
            assert verify.status_code == 503
            login = await _field_login(client, a["field"])
            assert login.status_code == 503
            me = await client.get(f"/api/public/v1/{a['slug']}/me")    # general limit fails open → 401, not 503
            assert me.status_code == 401
        assert await _fetch(a["schema"], "SELECT id FROM patient_otp_challenges WHERE phone = '9000066666'") == []

    _run(scenario())


def test_public_routes_have_a_per_ip_limit(tenants, monkeypatch):
    from app.core.config import settings

    a = tenants["a"]
    monkeypatch.setattr(settings, "PUBLIC_RATE_LIMIT_PER_MINUTE", 2)

    async def scenario():
        async with _client() as client:
            codes = [(await client.get(f"/api/public/v1/{a['slug']}/me")).status_code for _ in range(3)]
            assert codes == [401, 401, 429]

    _run(scenario())


# ── acceptance: cross-route token rejection ───────────────────────────────────

def test_tokens_only_work_on_their_own_route_group(tenants):
    a = tenants["a"]

    async def scenario():
        async with _client() as client:
            patient = await _sign_in(client, a)
            field = (await _field_login(client, a["field"], device="device-cross")).json()
            staff = await _staff_login(client, a["admin"])

            for token in (patient["access_token"], field["access_token"]):
                for path in ("/api/v1/patients", "/api/v1/appointments", "/api/v1/auth/me"):
                    response = await client.get(path, headers=_bearer(token))
                    assert response.status_code == 403, (path, response.status_code)
            assert (await client.get(f"/api/public/v1/{a['slug']}/me", headers=_bearer(staff))).status_code == 403
            assert (await client.get(f"/api/public/v1/{a['slug']}/me",
                                     headers=_bearer(field["access_token"]))).status_code == 403
            assert (await client.get("/api/field/v1/me", headers=_bearer(staff))).status_code == 403
            assert (await client.get("/api/field/v1/me",
                                     headers=_bearer(patient["access_token"]))).status_code == 403

            # each kind still works where it belongs
            assert (await client.get("/api/v1/users", headers=_bearer(staff))).status_code == 200
            assert (await client.get("/api/field/v1/me", headers=_bearer(field["access_token"]))).status_code == 200
            assert (await client.get(f"/api/public/v1/{a['slug']}/me",
                                     headers=_bearer(patient["access_token"]))).status_code == 200

            # refresh tokens: patient/field refresh tokens never mint staff tokens, and vice versa
            for refresh_token in (patient["refresh_token"], field["refresh_token"]):
                response = await client.post("/api/v1/auth/refresh", json={"refresh_token": refresh_token})
                assert response.status_code == 401
            staff_refresh = (await client.post("/api/v1/auth/login", json={
                "login_id": a["admin"]["username"], "password": PASSWORD})).json()["refresh_token"]
            assert (await client.post("/api/field/v1/auth/refresh",
                                      json={"refresh_token": staff_refresh})).status_code == 401
            assert (await client.post(f"/api/public/v1/{a['slug']}/auth/refresh",
                                      json={"refresh_token": staff_refresh})).status_code == 401

            # field staff cannot sign in on the staff app; staff cannot sign in on the field app
            staff_login = await client.post("/api/v1/auth/login", json={
                "login_id": a["field"]["username"], "password": PASSWORD})
            assert staff_login.status_code == 403
            assert (await _field_login(client, a["admin"])).status_code == 403

    _run(scenario())


def test_client_tokens_cannot_be_decoded_as_staff_tokens():
    from datetime import timedelta

    from jwt import PyJWTError

    from app.core.client_tokens import FIELD, PATIENT, encode_client_token
    from app.core.security import decode_token

    for audience in (PATIENT, FIELD):
        token, _ = encode_client_token(audience, str(uuid.uuid4()), "access", timedelta(minutes=5),
                                       {"role": "hospital_admin", "tenant_id": str(uuid.uuid4())})
        with pytest.raises(PyJWTError):
            decode_token(token)


# ── acceptance: tenant slug isolation ─────────────────────────────────────────

def test_tenant_slug_isolation(tenants):
    a, b = tenants["a"], tenants["b"]

    async def scenario():
        msg91 = FakeMsg91()
        async with _client() as client:
            assert (await client.post("/api/public/v1/no-such-hospital/auth/otp/send",
                                      json={"phone": "9876543210"})).status_code == 404

            token_a = await _sign_in(client, a, msg91=msg91)
            token_b = await _sign_in(client, b, msg91=msg91)
            assert [p["first_name"] for p in token_a["patients"]] == ["Asha", "Ravi"]
            assert [p["first_name"] for p in token_b["patients"]] == ["Bina"]      # same phone, own hospital

            other = await client.get(f"/api/public/v1/{b['slug']}/me", headers=_bearer(token_a["access_token"]))
            assert other.status_code == 403
            assert (await client.post(f"/api/public/v1/{b['slug']}/auth/refresh",
                                      json={"refresh_token": token_a["refresh_token"]})).status_code == 401

            # a challenge of hospital A cannot be verified through hospital B
            sent = await client.post(f"/api/public/v1/{a['slug']}/auth/otp/send", json={"phone": "9876543210"})
            await _deliver_otps(a["schema"], msg91)
            cross = await client.post(f"/api/public/v1/{b['slug']}/auth/otp/verify",
                                      json={"challenge_id": sent.json()["challenge_id"], "otp": msg91.sent[-1]["otp"]})
            assert cross.status_code == 400

            # an inactive hospital is not reachable
            await _exec("public", "UPDATE public.tenants SET is_active = false WHERE id = :t", t=b["id"])
            try:
                assert (await client.post(f"/api/public/v1/{b['slug']}/auth/otp/send",
                                          json={"phone": "9876543210"})).status_code == 404
            finally:
                await _exec("public", "UPDATE public.tenants SET is_active = true WHERE id = :t", t=b["id"])

    _run(scenario())


# ── field staff: device binding ───────────────────────────────────────────────

def test_field_staff_device_binding_and_admin_release(tenants):
    b = tenants["b"]
    a = tenants["a"]

    async def scenario():
        async with _client() as client:
            first = await _field_login(client, b["field"], device="phone-one-1234")
            assert first.status_code == 200 and first.json()["device_registered"] is True
            same = await _field_login(client, b["field"], device="phone-one-1234")
            assert same.status_code == 200 and same.json()["device_registered"] is False
            other = await _field_login(client, b["field"], device="phone-two-5678")
            assert other.status_code == 403
            bad_password = await client.post("/api/field/v1/auth/login", json={
                "login_id": b["field"]["username"], "password": "wrong-pass", "device_id": "phone-one-1234"})
            assert bad_password.status_code == 401

            me = await client.get("/api/field/v1/me", headers=_bearer(same.json()["access_token"]))
            assert me.status_code == 200 and me.json()["role"] == "field_staff"
            refreshed = await client.post("/api/field/v1/auth/refresh",
                                          json={"refresh_token": same.json()["refresh_token"]})
            assert refreshed.status_code == 200

            # hospital admin of another tenant cannot release it; field user's own tenant admin can
            admin_a = await _staff_login(client, a["admin"])
            cross = await client.post(f"/api/v1/users/{b['field']['id']}/field-device/release",
                                      headers=_bearer(admin_a))
            assert cross.status_code == 404
            admin_b = await _add_user(b, "hospital_admin")
            released = await client.post(f"/api/v1/users/{b['field']['id']}/field-device/release",
                                         headers=_bearer(await _staff_login(client, admin_b)))
            assert released.status_code == 200 and released.json()["released"] is True

            # old sessions end; the new device can register
            assert (await client.get("/api/field/v1/me",
                                     headers=_bearer(refreshed.json()["access_token"]))).status_code == 401
            assert (await client.post("/api/field/v1/auth/refresh",
                                      json={"refresh_token": refreshed.json()["refresh_token"]})).status_code == 401
            new_device = await _field_login(client, b["field"], device="phone-two-5678")
            assert new_device.status_code == 200 and new_device.json()["device_registered"] is True
        rows = await _fetch(b["schema"], "SELECT device_hash, released_at FROM field_staff_devices WHERE user_id = :u"
                                         " ORDER BY registered_at", u=b["field"]["id"])
        assert [r["released_at"] is None for r in rows] == [False, True]
        assert all("phone" not in r["device_hash"] for r in rows)          # only a hash is stored

    _run(scenario())


def test_field_staff_must_change_a_temporary_password(tenants):
    a = tenants["a"]

    async def scenario():
        user = await _add_user(a, "field_staff", must_change=True)
        async with _client() as client:
            login = await _field_login(client, user, device="temp-device-1")
            assert login.status_code == 200 and login.json()["must_change_password"] is True
            token = login.json()["access_token"]
            changed = await client.post("/api/field/v1/auth/change-password", headers=_bearer(token),
                                        json={"current_password": PASSWORD, "new_password": "N3w-Passw0rd"})
            assert changed.status_code == 200 and changed.json()["must_change_password"] is False
            assert (await client.get("/api/field/v1/me", headers=_bearer(token))).status_code == 401   # old session
            assert (await client.get("/api/field/v1/me",
                                     headers=_bearer(changed.json()["access_token"]))).status_code == 200

    _run(scenario())


def test_field_staff_is_a_role_hospital_admins_can_create():
    from app.api.v1.users import MANAGEABLE_ROLES

    assert "field_staff" in MANAGEABLE_ROLES


# ── migration ─────────────────────────────────────────────────────────────────

def test_migration_backfills_slugs_and_creates_tables():
    schema = f"a08m_{uuid.uuid4().hex[:6]}"
    tenant_id = uuid.uuid4()

    async def register():
        engine = _engine("public")
        async with engine.begin() as conn:
            await conn.execute(text(f'CREATE SCHEMA "{schema}"'))
            await conn.execute(text(
                "INSERT INTO public.tenants (id, schema_name, hospital_name, contact_email, is_active, display_token,"
                " timezone, created_at, updated_at) VALUES (:i, :s, 'M', :e, true, :d, 'Asia/Kolkata', now(), now())"),
                {"i": tenant_id, "s": schema, "e": f"{schema}@example.test", "d": uuid.uuid4().hex})
        await engine.dispose()

    _run(register())
    try:
        _alembic(schema, "upgrade", "head")
        assert {"patient_otp_challenges", "patient_sessions", "field_staff_devices"} <= set(
            r["table_name"] for r in _run(_fetch(schema, "SELECT table_name FROM information_schema.tables"
                                                         " WHERE table_schema = :s", s=schema)))
        # the public migration back-filled existing tenants; a tenant without a slug can get one
        _run(_exec("public", "UPDATE public.tenants SET slug = :slug WHERE id = :i",
                   slug=schema.replace("_", "-"), i=tenant_id))
        with pytest.raises(Exception):
            _run(_exec("public", "UPDATE public.tenants SET slug = 'Bad Slug!' WHERE id = :i", i=tenant_id))
        assert not [r for r in _run(_fetch("public", "SELECT slug FROM public.tenants WHERE slug IS NOT NULL"))
                    if r["slug"] != r["slug"].lower() or "_" in r["slug"]]

        _alembic(schema, "downgrade", "0101")
        assert not _run(_columns(schema, "patient_otp_challenges"))
        assert "slug" not in _run(_columns("public", "tenants"))
        _alembic(schema, "upgrade", "head")
        rows = _run(_fetch("public", "SELECT slug, schema_name FROM public.tenants WHERE id = :i", i=tenant_id))
        assert rows == [{"slug": schema.replace("_", "-"), "schema_name": schema}]      # back-filled again
    finally:
        _run(_drop(schema))


def test_orm_created_tenants_get_a_slug_from_their_schema():
    from app.models.public.user import slug_from_schema

    assert slug_from_schema("city_care") == "city-care"
    assert slug_from_schema("_x") is None
