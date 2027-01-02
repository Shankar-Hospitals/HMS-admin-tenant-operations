"""HMS-R055: the web app's refresh token is in a cookie that scripts cannot read (PostgreSQL)."""
import uuid

import pytest
from httpx import ASGITransport, AsyncClient

from app.core import session_cookie
from tests.test_refresh_token_versioning_phase1_final import _get_app, _me_probe, app_client, monkeypatch_module  # noqa: F401

pytestmark = pytest.mark.asyncio(loop_scope="module")
AUTH = "/api/v1/auth"
ASK = {"X-Session-Cookie": "1"}


def _browser(base="https://hms.test"):
    return AsyncClient(transport=ASGITransport(app=_get_app()), base_url=base)


async def _sign_in(browser, email, password="Passw0rd!"):
    answer = await browser.post(f"{AUTH}/login", json={"login_id": email, "password": password}, headers=ASK)
    assert answer.status_code == 200, answer.text
    return answer


async def _renew(browser, user_id):
    return await browser.post(f"{AUTH}/refresh", json={"user_id": str(user_id)})


async def test_the_browser_gets_the_refresh_token_only_as_a_cookie(app_client):  # noqa: F811
    async with _browser() as browser:
        answer = await _sign_in(browser, app_client["staff_email"])
        assert answer.json()["refresh_token"] is None and answer.json()["access_token"]
        cookie = answer.headers["set-cookie"]
        token = browser.cookies[session_cookie.NAME]
        assert token and token not in answer.text
        for part in ("HttpOnly", "Secure", "SameSite=strict", f"Path={AUTH}", "Max-Age=604800"):
            assert part in cookie
        renewed = await _renew(browser, app_client["staff_id"])
        assert renewed.status_code == 200 and renewed.json()["refresh_token"] is None
        assert "HttpOnly" in renewed.headers["set-cookie"] and renewed.headers["cache-control"] == "no-store"
        assert (await _me_probe(browser, renewed.json()["access_token"])).status_code == 200


async def test_without_https_the_cookie_still_works(app_client):  # noqa: F811
    async with _browser("http://hms.test") as browser:
        assert "Secure" not in (await _sign_in(browser, app_client["staff_email"])).headers["set-cookie"]
        assert (await _renew(browser, app_client["staff_id"])).status_code == 200


async def test_other_clients_keep_the_token_in_the_answer(app_client):  # noqa: F811
    async with _browser() as client:
        answer = await client.post(f"{AUTH}/login", json={"login_id": app_client["staff_email"], "password": "Passw0rd!"})
        assert "set-cookie" not in answer.headers
        renewed = await client.post(f"{AUTH}/refresh", json={"refresh_token": answer.json()["refresh_token"]})
        assert renewed.json()["refresh_token"] and "set-cookie" not in renewed.headers


async def test_the_cookie_is_not_used_for_someone_else(app_client):  # noqa: F811
    async with _browser() as browser:
        assert (await _renew(browser, app_client["staff_id"])).status_code == 401                  # no cookie
        await _sign_in(browser, app_client["staff_email"])
        assert (await _renew(browser, app_client["admin_id"])).status_code == 401
        assert (await _renew(browser, uuid.uuid4())).status_code == 401
        assert (await browser.post(f"{AUTH}/refresh", json={})).status_code == 401                 # the page must say who it is
        other = _browser()
        other.cookies.set(session_cookie.NAME, "nonsense", domain="hms.test", path=AUTH)
        assert (await _renew(other, app_client["staff_id"])).status_code == 401
        await other.aclose()


async def test_signing_out_ends_the_session_and_removes_the_cookie(app_client):  # noqa: F811
    async with _browser() as browser:
        await _sign_in(browser, app_client["staff_email"])
        stolen = browser.cookies[session_cookie.NAME]
        answer = await browser.post(f"{AUTH}/logout", json={"user_id": str(app_client["staff_id"])})
        assert answer.status_code == 204 and "Max-Age=0" in answer.headers["set-cookie"]
        assert session_cookie.NAME not in browser.cookies
        assert (await browser.post(f"{AUTH}/refresh", json={"refresh_token": stolen})).status_code == 401


async def test_signing_out_does_not_sign_out_the_person_in_the_other_tab(app_client):  # noqa: F811
    async with _browser() as browser:
        first = (await _sign_in(browser, app_client["staff_email"])).json()["access_token"]
        await _sign_in(browser, app_client["admin_email"])                                         # another tab
        answer = await browser.post(f"{AUTH}/logout", json={"user_id": str(app_client["staff_id"])}, headers={"Authorization": f"Bearer {first}"})
        assert answer.status_code == 204 and "set-cookie" not in answer.headers
        assert (await _me_probe(browser, first)).status_code == 401                                # the first person's session has ended
        assert (await _renew(browser, app_client["admin_id"])).status_code == 200


async def test_changing_the_password_replaces_the_cookie(app_client):  # noqa: F811
    async with _browser() as browser:
        access = (await _sign_in(browser, app_client["super_admin_email"])).json()["access_token"]
        before = browser.cookies[session_cookie.NAME]
        answer = await browser.post(f"{AUTH}/change-password", json={"current_password": "Passw0rd!", "new_password": "NewPassw0rd!"},
                                    headers={**ASK, "Authorization": f"Bearer {access}"})
        assert answer.status_code == 200 and answer.json()["refresh_token"] is None
        assert browser.cookies[session_cookie.NAME] != before
        assert (await _renew(browser, app_client["super_admin_id"])).status_code == 200
        assert (await browser.post(f"{AUTH}/refresh", json={"refresh_token": before})).status_code == 401
