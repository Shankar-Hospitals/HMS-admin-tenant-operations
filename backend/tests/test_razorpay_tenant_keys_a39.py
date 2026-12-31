"""A-39: payments use each hospital's own Razorpay connection.

Most of A-39 landed with the paid-registration fix (``tests/test_paid_registration_billing.py``). This file
covers the rest: two hospitals get their own key IDs, ``/api/v1/billing/config`` is staff-only, and payment
endpoints answer 409 when the hospital has no Razorpay connection.
"""
import uuid

import httpx
import pytest
from fastapi import HTTPException

from app.api.v1 import billing as billing_api
from app.services import razorpay_keys
from app.services.tenant_provisioning import run_tenant_migrations_sync
from tests.test_facilities_a06 import _drop, _exec, _register, _run
from tests.test_paid_registration_billing import (  # noqa: F401  (pytest fixtures)
    KEYS, _doctor, _one, _user, _walkin, gateway, tenant,
)
from tests.test_walkins_a09 import _with_session

_INSERT_CONNECTION = (
    "INSERT INTO public.tenant_provider_connections (id, tenant_id, provider, capability, environment,"
    " status, credential_version, public_configuration, endpoint_id, created_at, updated_at)"
    " VALUES (:i, :t, 'razorpay', 'payment', 'LIVE', 'LIVE', 1, '{}'::jsonb, :ep, now(), now())"
)


@pytest.fixture(scope="module")
def two_hospitals():
    hospitals = []
    try:
        for _ in range(2):
            schema = f"rzk_{uuid.uuid4().hex[:8]}"
            tenant_id = _run(_register(schema))
            hospitals.append((schema, tenant_id))
            run_tenant_migrations_sync(schema)
            _run(_exec(schema, _INSERT_CONNECTION, i=uuid.uuid4(), t=tenant_id, ep=uuid.uuid4().hex))
        yield hospitals
    finally:
        for schema, tenant_id in hospitals:
            _run(_exec(schema, "DELETE FROM public.tenant_provider_connections WHERE tenant_id = :t", t=tenant_id))
            _run(_drop(schema))


def test_each_hospital_gets_its_own_key_id(two_hospitals, monkeypatch):
    async def _credentials(*, session, tenant_id, environment, provider="razorpay"):
        return f"rzp_live_{str(tenant_id)[:8]}", {"key_secret": f"secret-{tenant_id}"}, None
    monkeypatch.setattr(razorpay_keys, "get_razorpay_credentials", _credentials)

    seen = {}
    for schema, tenant_id in two_hospitals:
        for endpoint in (billing_api.public_billing_config, billing_api.billing_config):
            out = _run(_with_session(schema, lambda s, e=endpoint, sc=schema: e(session=s, current_user=_user(sc))))
            assert out == {"razorpay_key_id": f"rzp_live_{str(tenant_id)[:8]}"}
        seen[schema] = out["razorpay_key_id"]
    assert len(set(seen.values())) == 2


@pytest.mark.asyncio
async def test_billing_config_requires_staff_auth():
    from app.main import app
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        response = await client.get("/api/v1/billing/config")
    assert response.status_code == 401


def _invoice_with_order(schema, gateway):
    token = _walkin(schema, _doctor(schema, 250))
    invoice = _one(schema, "SELECT id, razorpay_order_id FROM invoices WHERE visit_id = :v", v=token.visit_id)
    assert invoice["razorpay_order_id"]
    gateway["keys"] = None   # the hospital's Razorpay connection is removed afterwards
    return invoice["id"]


def test_resend_pos_without_connection_answers_409(tenant, gateway):
    schema, _ = tenant
    invoice_id = _invoice_with_order(schema, gateway)
    with pytest.raises(HTTPException) as exc:
        _run(_with_session(schema, lambda s: billing_api.resend_pos_request(
            invoice_id, session=s, current_user=_user(schema))))
    assert exc.value.status_code == 409
    assert "not configured" in exc.value.detail


def test_sync_payment_without_connection_answers_409(tenant, gateway):
    schema, _ = tenant
    invoice_id = _invoice_with_order(schema, gateway)
    with pytest.raises(HTTPException) as exc:
        _run(_with_session(schema, lambda s: billing_api.sync_razorpay_payment(
            invoice_id, session=s, current_user=_user(schema))))
    assert exc.value.status_code == 409
    assert "not configured" in exc.value.detail
