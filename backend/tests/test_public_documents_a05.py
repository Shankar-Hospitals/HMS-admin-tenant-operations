"""A-05 — signed, expiring document links and the rate-limited public download endpoint."""
import uuid
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
import jwt

from app.core.config import settings
from app.services import document_links
from app.services.document_links import DocumentLinkError, make_document_token, verify_document_token


def test_token_round_trip():
    doc_id = uuid.uuid4()
    token = make_document_token("hosp_a", doc_id, ttl=timedelta(hours=1))
    assert verify_document_token(token) == ("hosp_a", doc_id)


def test_expired_token_is_rejected():
    token = make_document_token("hosp_a", uuid.uuid4(), ttl=timedelta(seconds=-1))
    with pytest.raises(DocumentLinkError):
        verify_document_token(token)


def test_tampered_token_is_rejected():
    token = make_document_token("hosp_a", uuid.uuid4(), ttl=timedelta(hours=1))
    head, body, sig = token.split(".")
    with pytest.raises(DocumentLinkError):
        verify_document_token(f"{head}.{body}.{sig[:-2]}AA")


def test_staff_access_token_is_not_a_document_link_and_vice_versa():
    staff = jwt.encode({"sub": "u", "doc": str(uuid.uuid4()), "sch": "hosp_a", "typ": "doc_link"},
                       settings.SECRET_KEY, algorithm=settings.ALGORITHM)
    with pytest.raises(DocumentLinkError):
        verify_document_token(staff)          # signed with the staff key, not the document-link key

    from app.core.security import decode_token
    link = make_document_token("hosp_a", uuid.uuid4(), ttl=timedelta(hours=1))
    with pytest.raises(Exception):
        decode_token(link)                    # cannot be used as a staff token


def test_invalid_schema_in_token_is_rejected():
    with pytest.raises(ValueError):
        make_document_token("bad schema;", uuid.uuid4(), ttl=timedelta(hours=1))


def test_link_url_uses_public_base_url(monkeypatch):
    monkeypatch.setattr(settings, "PUBLIC_BASE_URL", "https://hms.example.test/")
    url = document_links.document_link_url("hosp_a", uuid.uuid4())
    assert url.startswith("https://hms.example.test/api/public/v1/documents/")


def test_link_url_requires_public_base_url(monkeypatch):
    monkeypatch.setattr(settings, "PUBLIC_BASE_URL", None)
    with pytest.raises(DocumentLinkError):
        document_links.document_link_url("hosp_a", uuid.uuid4())


# ── public endpoint ───────────────────────────────────────────────────────────

@pytest.fixture()
def client():
    from app.api.public.v1 import router as public_router

    app = FastAPI()
    app.include_router(public_router.public_router, prefix="/api/public/v1")
    return TestClient(app)


def _allow(allowed=True):
    return patch("app.api.public.v1.documents.hit_rate_limit", AsyncMock(return_value=allowed))


def test_download_returns_pdf_for_valid_link(client):
    doc_id = uuid.uuid4()
    token = make_document_token("hosp_a", doc_id, ttl=timedelta(hours=1))
    loader = AsyncMock(return_value=b"%PDF-1.4 test")
    with _allow(), patch("app.api.public.v1.documents.load_document_bytes", loader):
        response = client.get(f"/api/public/v1/documents/{token}")
    assert response.status_code == 200
    assert response.content == b"%PDF-1.4 test"
    assert response.headers["content-type"] == "application/pdf"
    assert response.headers["cache-control"] == "no-store"
    loader.assert_awaited_once_with("hosp_a", doc_id)


def test_download_rejects_bad_link_with_404(client):
    loader = AsyncMock()
    with _allow(), patch("app.api.public.v1.documents.load_document_bytes", loader):
        response = client.get("/api/public/v1/documents/not-a-token")
    assert response.status_code == 404
    loader.assert_not_awaited()


def test_download_missing_document_is_404(client):
    token = make_document_token("hosp_a", uuid.uuid4(), ttl=timedelta(hours=1))
    with _allow(), patch("app.api.public.v1.documents.load_document_bytes", AsyncMock(return_value=None)):
        response = client.get(f"/api/public/v1/documents/{token}")
    assert response.status_code == 404


def test_download_is_rate_limited(client):
    token = make_document_token("hosp_a", uuid.uuid4(), ttl=timedelta(hours=1))
    loader = AsyncMock()
    with _allow(False), patch("app.api.public.v1.documents.load_document_bytes", loader):
        response = client.get(f"/api/public/v1/documents/{token}")
    assert response.status_code == 429
    loader.assert_not_awaited()


# ── rate limiter ──────────────────────────────────────────────────────────────

class _FakeRedis:
    def __init__(self):
        self.counts = {}

    async def incr(self, key):
        self.counts[key] = self.counts.get(key, 0) + 1
        return self.counts[key]

    async def expire(self, key, seconds):
        return True


@pytest.mark.asyncio
async def test_rate_limit_allows_up_to_limit_then_blocks():
    from app.core import rate_limit

    fake = _FakeRedis()
    with patch.object(rate_limit, "get_redis", return_value=fake):
        results = [await rate_limit.hit_rate_limit("docs", "1.2.3.4", limit=3, window_seconds=60) for _ in range(4)]
        other = await rate_limit.hit_rate_limit("docs", "5.6.7.8", limit=3, window_seconds=60)
    assert results == [True, True, True, False]
    assert other is True


@pytest.mark.asyncio
async def test_rate_limit_fails_open_when_redis_is_down():
    from app.core import rate_limit

    broken = SimpleNamespace(incr=AsyncMock(side_effect=ConnectionError("down")), expire=AsyncMock())
    with patch.object(rate_limit, "get_redis", return_value=broken):
        assert await rate_limit.hit_rate_limit("docs", "1.2.3.4", limit=1, window_seconds=60) is True


def test_client_ip_prefers_real_ip_only_from_local_proxy():
    from app.core.rate_limit import client_ip

    proxied = SimpleNamespace(client=SimpleNamespace(host="127.0.0.1"), headers={"x-real-ip": "203.0.113.9"})
    direct = SimpleNamespace(client=SimpleNamespace(host="198.51.100.7"), headers={"x-real-ip": "203.0.113.9"})
    assert client_ip(proxied) == "203.0.113.9"
    assert client_ip(direct) == "198.51.100.7"


def test_public_documents_route_is_mounted_in_the_app():
    from app.main import app

    paths = {getattr(route, "path", "") for route in app.routes}
    assert "/api/public/v1/documents/{token}" in paths
