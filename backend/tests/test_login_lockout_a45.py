"""
A-45 — Staff login lockout (S-1) and server-side "must change password" (S-2).

Through the real ASGI app on PostgreSQL, with a fake Redis for the lockout store:
  * 5 wrong passwords lock the account; the 6th attempt with the right password gets 423;
  * a successful login clears the failure counter; email and username share one counter;
  * an unknown login id gets 401 and creates no lockout entry;
  * hospital_admin unlock clears the lock and is audited; another hospital's admin cannot unlock;
  * super_admin unlock is recorded in the platform audit log;
  * with Redis down, login still works (fail open);
  * a user with must_change_password gets 403 on normal routes and 200 on change-password,
    and the token returned by change-password works on the normal route.
"""
import uuid
from contextlib import asynccontextmanager
from unittest.mock import patch

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text

from app.core.security import hash_password
from app.services.tenant_provisioning import run_tenant_migrations_sync
from tests.test_facilities_a06 import _drop, _engine, _fetch, _run
from tests.test_public_field_api_a08 import _create_tenant, _set_slug

PASSWORD = "Passw0rd!x"
NEW_PASSWORD = "N3wPassw0rd!x"


class FakeRedis:
    """Enough of redis.asyncio for the lockout store."""

    def __init__(self):
        self.values = {}
        self.ttls = {}

    async def incr(self, key):
        self.values[key] = int(self.values.get(key, 0)) + 1
        return self.values[key]

    async def expire(self, key, seconds):
        self.ttls[key] = seconds
        return True

    async def set(self, key, value, ex=None):
        self.values[key] = value
        self.ttls[key] = ex
        return True

    async def exists(self, key):
        return 1 if key in self.values else 0

    async def delete(self, *keys):
        removed = 0
        for key in keys:
            if key in self.values:
                del self.values[key]
                removed += 1
        return removed


class BrokenRedis:
    def __getattr__(self, name):
        async def _fail(*args, **kwargs):
            raise ConnectionError("redis down")
        return _fail


async def _add_user(tenant: dict | None, role: str, *, must_change: bool = False) -> dict:
    user_id = uuid.uuid4()
    username = f"{role[:5]}{user_id.hex[:8]}"
    email = f"{username}@example.test"
    engine = _engine("public")
    async with engine.begin() as conn:
        await conn.execute(text(
            "INSERT INTO public.users (id, tenant_id, tenant_name, username, email, hashed_password, full_name,"
            " role, is_active, must_change_password, created_at, updated_at)"
            " VALUES (:id, :t, :tn, :u, :e, :h, :n, :r, true, :m, now(), now())"),
            {"id": user_id, "t": tenant["id"] if tenant else None, "tn": tenant["schema"] if tenant else None,
             "u": username, "e": email, "h": hash_password(PASSWORD), "n": f"{role} user", "r": role,
             "m": must_change})
    await engine.dispose()
    return {"id": user_id, "username": username, "email": email}


@pytest.fixture(scope="module")
def hospitals():
    a, b = _run(_create_tenant("lka")), _run(_create_tenant("lkb"))
    created_users = []
    try:
        for tenant in (a, b):
            run_tenant_migrations_sync(tenant["schema"])
            _run(_set_slug(tenant))
        a["admin"] = _run(_add_user(a, "hospital_admin"))
        b["admin"] = _run(_add_user(b, "hospital_admin"))
        super_admin = _run(_add_user(None, "super_admin"))
        created_users.append(super_admin["id"])
        yield {"a": a, "b": b, "super": super_admin}
    finally:
        async def _cleanup():
            engine = _engine("public")
            async with engine.begin() as conn:
                for tenant in (a, b):
                    await conn.execute(text("DELETE FROM public.platform_audit_log WHERE tenant_id = :t"),
                                       {"t": tenant["id"]})
                    await conn.execute(text("DELETE FROM public.users WHERE tenant_id = :t"), {"t": tenant["id"]})
                for user_id in created_users:
                    await conn.execute(text("DELETE FROM public.users WHERE id = :u"), {"u": user_id})
            await engine.dispose()
        _run(_cleanup())
        for tenant in (a, b):
            _run(_drop(tenant["schema"]))


@asynccontextmanager
async def _client(redis):
    import app.core.redis_client as redis_client
    from app.core import login_lockout
    from app.db.engine import engine as app_engine
    from app.main import app

    redis_client._client = None
    await app_engine.dispose()
    with patch.object(login_lockout, "get_redis", return_value=redis):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            yield client
    await app_engine.dispose()
    redis_client._client = None


async def _login(client, login_id, password=PASSWORD):
    return await client.post("/api/v1/auth/login", json={"login_id": login_id, "password": password})


def _bearer(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


# ── S-1: lockout ──────────────────────────────────────────────────────────────

def test_five_failures_lock_the_account_even_for_the_right_password(hospitals):
    user = _run(_add_user(hospitals["a"], "receptionist"))
    redis = FakeRedis()

    async def scenario():
        async with _client(redis) as client:
            for attempt in range(5):
                res = await _login(client, user["username"], "wrong-password")
                assert res.status_code == 401, attempt
            locked = await _login(client, user["username"])
            assert locked.status_code == 423
            assert "locked" in locked.json()["detail"].lower()
    _run(scenario())

    assert redis.ttls[f"login:lock:{user['id']}"] == 900
    rows = _run(_fetch("public", "SELECT action, actor_role, reason FROM public.platform_audit_log"
                                 " WHERE target_user_id = :u", u=user["id"]))
    assert [(r["action"], r["actor_role"]) for r in rows] == [("STAFF_LOGIN_LOCKED", "system")]
    assert "wrong-password" not in rows[0]["reason"] and user["username"] not in rows[0]["reason"]


def test_successful_login_clears_the_failure_counter(hospitals):
    user = _run(_add_user(hospitals["a"], "nurse"))
    redis = FakeRedis()

    async def scenario():
        async with _client(redis) as client:
            for _ in range(4):
                assert (await _login(client, user["username"], "wrong")).status_code == 401
            assert (await _login(client, user["username"])).status_code == 200
            assert f"login:fail:{user['id']}" not in redis.values
            for _ in range(4):
                assert (await _login(client, user["username"], "wrong")).status_code == 401
            assert (await _login(client, user["username"])).status_code == 200
    _run(scenario())


def test_email_and_username_share_one_counter(hospitals):
    user = _run(_add_user(hospitals["a"], "pharmacist"))
    redis = FakeRedis()

    async def scenario():
        async with _client(redis) as client:
            for login_id in (user["username"], user["email"], user["username"], user["email"], user["username"]):
                assert (await _login(client, login_id, "wrong")).status_code == 401
            assert (await _login(client, user["email"])).status_code == 423
    _run(scenario())


def test_unknown_login_id_gets_401_and_no_lockout_entry(hospitals):
    redis = FakeRedis()

    async def scenario():
        async with _client(redis) as client:
            for _ in range(6):
                res = await _login(client, f"nobody{uuid.uuid4().hex[:6]}", "wrong")
                assert res.status_code == 401
                assert res.json()["detail"] == "Invalid email/username or password"
    _run(scenario())
    assert redis.values == {}


def test_login_still_works_when_redis_is_down(hospitals):
    user = _run(_add_user(hospitals["a"], "doctor"))

    async def scenario():
        async with _client(BrokenRedis()) as client:
            assert (await _login(client, user["username"], "wrong")).status_code == 401
            assert (await _login(client, user["username"])).status_code == 200
    _run(scenario())


def test_hospital_admin_unlocks_own_user_and_is_audited(hospitals):
    a = hospitals["a"]
    user = _run(_add_user(a, "receptionist"))
    redis = FakeRedis()

    async def scenario():
        async with _client(redis) as client:
            for _ in range(5):
                await _login(client, user["username"], "wrong")
            assert (await _login(client, user["username"])).status_code == 423

            admin_token = (await _login(client, a["admin"]["username"])).json()["access_token"]
            res = await client.post(f"/api/v1/users/{user['id']}/unlock", headers=_bearer(admin_token))
            assert res.status_code == 200, res.text
            assert res.json()["was_locked"] is True
            assert (await _login(client, user["username"])).status_code == 200
    _run(scenario())

    rows = _run(_fetch(a["schema"], "SELECT action, role, new_value FROM audit_logs"
                                    " WHERE action = 'UNLOCK_LOGIN' AND resource_id = :u", u=str(user["id"])))
    assert len(rows) == 1 and rows[0]["role"] == "hospital_admin"
    assert rows[0]["new_value"] == {"was_locked": True}


def test_hospital_admin_cannot_unlock_another_hospitals_user(hospitals):
    user = _run(_add_user(hospitals["a"], "receptionist"))
    redis = FakeRedis()

    async def scenario():
        async with _client(redis) as client:
            for _ in range(5):
                await _login(client, user["username"], "wrong")
            other_admin = (await _login(client, hospitals["b"]["admin"]["username"])).json()["access_token"]
            res = await client.post(f"/api/v1/users/{user['id']}/unlock", headers=_bearer(other_admin))
            assert res.status_code == 404
            assert (await _login(client, user["username"])).status_code == 423
    _run(scenario())


def test_super_admin_unlock_is_recorded_in_platform_audit(hospitals):
    a = hospitals["a"]
    user = _run(_add_user(a, "hospital_admin"))
    redis = FakeRedis()

    async def scenario():
        async with _client(redis) as client:
            for _ in range(5):
                await _login(client, user["username"], "wrong")
            token = (await _login(client, hospitals["super"]["username"])).json()["access_token"]
            res = await client.post(f"/api/v1/super/tenants/{a['id']}/users/{user['id']}/unlock",
                                    headers=_bearer(token), json={"reason": "Called the help desk"})
            assert res.status_code == 200, res.text
            assert (await _login(client, user["username"])).status_code == 200
            # A user id from another hospital is not found under this tenant.
            other = await client.post(
                f"/api/v1/super/tenants/{hospitals['b']['id']}/users/{user['id']}/unlock",
                headers=_bearer(token), json={"reason": "Wrong hospital"})
            assert other.status_code == 404
    _run(scenario())

    rows = _run(_fetch("public", "SELECT action, actor_role, reason FROM public.platform_audit_log"
                                 " WHERE target_user_id = :u ORDER BY timestamp", u=user["id"]))
    assert [r["action"] for r in rows] == ["STAFF_LOGIN_LOCKED", "STAFF_LOGIN_UNLOCKED"]
    assert rows[1]["actor_role"] == "super_admin" and rows[1]["reason"] == "Called the help desk"


# ── S-2: must change password ─────────────────────────────────────────────────

def test_must_change_password_is_enforced_by_the_backend(hospitals):
    user = _run(_add_user(hospitals["a"], "hospital_admin", must_change=True))

    async def scenario():
        async with _client(FakeRedis()) as client:
            login = await _login(client, user["username"])
            assert login.status_code == 200
            assert login.json()["must_change_password"] is True
            token = login.json()["access_token"]

            blocked = await client.get("/api/v1/users", headers=_bearer(token))
            assert blocked.status_code == 403
            assert blocked.headers.get("x-password-change-required") == "true"

            branding = await client.get("/api/v1/tenants/branding", headers=_bearer(token))
            assert branding.status_code == 200

            changed = await client.post("/api/v1/auth/change-password", headers=_bearer(token),
                                        json={"current_password": PASSWORD, "new_password": NEW_PASSWORD})
            assert changed.status_code == 200, changed.text
            assert changed.json()["must_change_password"] is False

            ok = await client.get("/api/v1/users", headers=_bearer(changed.json()["access_token"]))
            assert ok.status_code == 200
    _run(scenario())


def test_admin_reset_flag_applies_to_an_already_issued_token(hospitals):
    """The check reads the database row, so a token issued before the flag was set is held to it."""
    user = _run(_add_user(hospitals["a"], "hospital_admin"))

    async def scenario():
        async with _client(FakeRedis()) as client:
            token = (await _login(client, user["username"])).json()["access_token"]
            assert (await client.get("/api/v1/users", headers=_bearer(token))).status_code == 200
            engine = _engine("public")
            async with engine.begin() as conn:
                await conn.execute(text("UPDATE public.users SET must_change_password = true WHERE id = :u"),
                                   {"u": user["id"]})
            await engine.dispose()
            assert (await client.get("/api/v1/users", headers=_bearer(token))).status_code == 403
    _run(scenario())
