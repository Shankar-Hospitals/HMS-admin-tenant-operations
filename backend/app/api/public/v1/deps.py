"""Tenant, session and patient dependencies for ``/api/public/v1/{tenant_slug}/...`` (A-08).

The tenant comes from the slug in the path (an active tenant, else 404). A patient token
is only accepted for the tenant that issued it (403 otherwise). Every route using
:func:`public_tenant` is rate limited per client IP (fail open).
"""
from __future__ import annotations

import uuid
from typing import Annotated, AsyncGenerator

from fastapi import Depends, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.client_tokens import PATIENT, ClientTokenError, decode_client_token
from app.core.config import settings
from app.core.rate_limit import RateLimitUnavailable, client_ip, hit_rate_limit
from app.db.engine import AsyncSessionLocal, tenant_schema_var
from app.models.public.user import Tenant
from app.services.patient_auth import active_session
from app.worker.outbox_consumer import quoted_schema

_bearer = HTTPBearer(auto_error=False)


async def enforce_limit(scope: str, identity: str, limit: int, window_seconds: int, *, fail_open: bool) -> None:
    try:
        allowed = await hit_rate_limit(scope, identity, limit=limit, window_seconds=window_seconds,
                                       fail_open=fail_open)
    except RateLimitUnavailable:
        raise HTTPException(status_code=503, detail="Service temporarily unavailable; try again shortly") from None
    if not allowed:
        raise HTTPException(status_code=429, detail="Too many requests; try again later")


async def public_tenant(tenant_slug: str, request: Request) -> Tenant:
    await enforce_limit("public", client_ip(request), settings.PUBLIC_RATE_LIMIT_PER_MINUTE, 60, fail_open=True)
    async with AsyncSessionLocal() as session:
        await session.execute(text("SET search_path TO public"))
        tenant = (await session.execute(select(Tenant).where(
            Tenant.slug == tenant_slug.lower(), Tenant.is_active == True,  # noqa: E712
        ))).scalar_one_or_none()
    if tenant is None:
        raise HTTPException(status_code=404, detail="Hospital not found")
    return tenant


async def public_session(tenant: Annotated[Tenant, Depends(public_tenant)]) -> AsyncGenerator[AsyncSession, None]:
    # HMS-R047: a session goes back to this schema after each commit, and the hospital's day and time zone come from it.
    token = tenant_schema_var.set(tenant.schema_name)
    try:
        async with AsyncSessionLocal() as session:
            await session.execute(text(f"SET search_path TO {quoted_schema(tenant.schema_name)}, public"))
            yield session
    finally:
        tenant_schema_var.reset(token)


async def current_patient(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
    tenant: Annotated[Tenant, Depends(public_tenant)],
    session: Annotated[AsyncSession, Depends(public_session)],
) -> dict:
    """Payload of a valid patient access token for this tenant."""
    unauthorized = HTTPException(status_code=401, detail="Sign in required",
                                 headers={"WWW-Authenticate": "Bearer"})
    if credentials is None:
        raise unauthorized
    try:
        payload = decode_client_token(PATIENT, credentials.credentials, "access")
        session_id = uuid.UUID(str(payload["sub"]))
    except (ClientTokenError, KeyError, ValueError):
        raise unauthorized from None
    if payload.get("tenant_id") != str(tenant.id):
        raise HTTPException(status_code=403, detail="This sign-in belongs to another hospital")
    if await active_session(session, session_id) is None:
        raise unauthorized
    return payload
