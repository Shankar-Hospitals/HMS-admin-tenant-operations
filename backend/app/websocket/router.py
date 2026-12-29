"""
WebSocket HTTP upgrade endpoints.

Clients connect to:
  /ws/{tenant_schema}/{channel}?token=<credential>

(Browsers cannot send an Authorization header on a WebSocket, hence the query param.)

Accepted credentials (A-01), checked in this order:
  1. Kiosk device credential ``hmsk_...`` — per-device, revocable, stored hashed in
     the tenant's ``kiosk_devices`` table; only for the channels the device was
     granted (``pos:payment`` and/or ``queue:update``).
  2. Staff access token (JWT) — validated exactly like REST requests
     (``get_current_user``: access type only, user/tenant active, session version,
     forced logout), bound to the tenant in the URL, and limited to the channels
     of the user's role (``STAFF_CHANNEL_ROLES``). Refresh tokens are refused.
  3. Tenant display token — ``queue:update`` only (PII-free TV display boards);
     per-tenant, rotatable by hospital_admin (see app.api.v1.tenants), never
     accepted by any REST endpoint.
There is no shared/static kiosk token.
"""
import secrets

from fastapi import APIRouter, HTTPException, Query, WebSocket, WebSocketDisconnect
from fastapi.security import HTTPAuthorizationCredentials
from jwt import PyJWTError
from sqlalchemy import select

from app.core import roles as user_roles
from app.core.security import decode_token
from app.services.kiosk_devices import is_kiosk_credential, kiosk_device_allows
from app.websocket.manager import ALLOWED_EVENT_CHANNELS, STAFF_CHANNEL_ROLES, ws_manager

ws_router = APIRouter()

_ALLOWED_CHANNELS = ALLOWED_EVENT_CHANNELS

# Close codes
_CLOSE_UNAUTHENTICATED = 4001
_CLOSE_FORBIDDEN = 4003
_CLOSE_BAD_CHANNEL = 4004
_CLOSE_BAD_TENANT = 4005

_DISPLAY_CHANNEL = "queue:update"


async def _staff_token_allows(token: str, tenant_schema: str, channel: str) -> bool:
    """Validate a staff JWT with the same checks as REST, bind it to the tenant and to its role's channels."""
    from app.core.dependencies import get_current_user
    from app.db.engine import AsyncSessionLocal

    async with AsyncSessionLocal() as session:
        try:
            payload = await get_current_user(
                HTTPAuthorizationCredentials(scheme="Bearer", credentials=token), session
            )
        except HTTPException:
            return False
    if not payload.get("tenant_schema") or payload.get("tenant_schema") != tenant_schema:
        return False
    return user_roles.holds(payload, *STAFF_CHANNEL_ROLES.get(channel, ()))


def _looks_like_jwt(token: str) -> bool:
    try:
        decode_token(token)
    except PyJWTError:
        return False
    return True


async def _tenant_display_token(tenant_schema: str) -> str | None:
    """Look up the current revocable display credential for a tenant schema."""
    from app.db.engine import AsyncSessionLocal
    from app.models.public.user import Tenant

    async with AsyncSessionLocal() as session:
        row = (
            await session.execute(
                select(Tenant.display_token).where(
                    Tenant.schema_name == tenant_schema, Tenant.is_active == True  # noqa: E712
                )
            )
        ).first()
    return row[0] if row else None


@ws_router.websocket("/ws/{tenant_schema}/{channel}")
async def websocket_endpoint(
    websocket: WebSocket,
    tenant_schema: str,
    channel: str,
    token: str = Query(...),
):
    # Sanitise tenant_schema first
    if not tenant_schema.replace("_", "").isalnum():
        await websocket.close(code=_CLOSE_BAD_TENANT)
        return

    # Validate channel name
    if channel not in _ALLOWED_CHANNELS:
        await websocket.close(code=_CLOSE_BAD_CHANNEL)
        return

    if is_kiosk_credential(token):
        allowed = await kiosk_device_allows(tenant_schema, token, channel)
        close_code = _CLOSE_FORBIDDEN
    elif _looks_like_jwt(token):
        allowed = await _staff_token_allows(token, tenant_schema, channel)
        close_code = _CLOSE_FORBIDDEN
    else:
        stored_display_token = (
            await _tenant_display_token(tenant_schema) if channel == _DISPLAY_CHANNEL else None
        )
        allowed = stored_display_token is not None and secrets.compare_digest(token, stored_display_token)
        close_code = _CLOSE_UNAUTHENTICATED

    if not allowed:
        await websocket.close(code=close_code)
        return

    await ws_manager.connect(websocket, tenant_schema, channel)
    try:
        while True:
            # Keep connection alive; clients send periodic pings
            await websocket.receive_text()
    except WebSocketDisconnect:
        await ws_manager.disconnect(websocket, tenant_schema, channel)
