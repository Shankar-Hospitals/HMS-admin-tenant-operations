import logging
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, Field
from sqlalchemy import or_, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import roles as user_roles
from app.core.config import settings
from app.db.engine import get_session
from app.core import login_lockout, session_cookie
from app.core.dependencies import get_current_user
from app.core.security import verify_password, hash_password, create_access_token, create_refresh_token, decode_token
from app.core.redis_client import block_token, is_token_blocked, set_cached_features, get_tenant_forced_logout_time
from app.models.public.platform_audit_log import PlatformAuditLog
from app.models.public.user import User, Tenant
from app.models.public.tenant_feature import TenantFeature
from app.schemas.auth import LoginRequest, TokenResponse, RefreshRequest, ChangePasswordRequest

router = APIRouter()
logger = logging.getLogger(__name__)

# Roles that never receive staff tokens (A-08); see app.api.field.v1.
CLIENT_ONLY_ROLES = frozenset({"field_staff", "patient"})


def _refresh_token_claims(extra_claims: dict) -> dict:
    """
    Subset of the access-token claims that a refresh token must also carry so
    that refresh rotation and session/tenant invalidation can be enforced
    without trusting anything the client supplies. Values always come from
    the database-derived extra_claims dict built for the access token in the
    same request — never from request headers or client input.
    """
    keys = ("role", "tenant_id", "tenant_schema", "session_version", "tenant_session_version")
    return {k: extra_claims[k] for k in keys if k in extra_claims}


def _further_roles(user: User) -> dict:
    """HMS-R069: the claim for further roles; someone with one role gets the same token as before."""
    extras = user_roles.valid_extras(user.role, getattr(user, "extra_roles", None))
    return {"extra_roles": extras} if extras else {}


async def _load_enabled_features(tenant_id, session: AsyncSession) -> list[str]:
    """
    Return the list of feature keys that are enabled for this tenant.
    Called by both login and refresh so the JWT and Redis cache are always consistent.
    """
    rows = await session.execute(
        select(TenantFeature.feature)
        .where(TenantFeature.tenant_id == tenant_id, TenantFeature.enabled == True)  # noqa: E712
    )
    features = [row[0] for row in rows.fetchall()]
    # Warm the Redis feature cache so require_feature reads from Redis, not the JWT
    await set_cached_features(tenant_id, features)
    return features


async def _load_login_facility(tenant: Tenant, session: AsyncSession) -> str | None:
    """The facility for the token: the only active pharmacy facility if unambiguous, else the
    tenant's default facility (A-10a; check-in needs a facility)."""
    schema = tenant.schema_name
    if not schema.replace("_", "").isalnum():
        return None
    rows = await session.execute(
        text(
            f'SELECT DISTINCT facility_id FROM "{schema}".pharmacy_locations '
            "WHERE tenant_id = :tenant_id AND location_type = 'PHARMACY' AND active = true "
            "ORDER BY facility_id LIMIT 2"
        ),
        {"tenant_id": tenant.id},
    )
    facility_ids = [row[0] for row in rows]
    if len(facility_ids) == 1:
        return str(facility_ids[0])
    default = await session.scalar(text(
        f'SELECT id FROM "{schema}".facilities WHERE is_default AND is_active LIMIT 1'
    ))
    return str(default) if default else None


ACCOUNT_LOCKED_DETAIL = "Account temporarily locked after repeated failed sign-ins. Try again later or ask an administrator."


async def _audit_lockout(session: AsyncSession, user: User) -> None:
    """Record a lockout. Only ids are stored: never the typed login id or a password."""
    logger.warning("staff account locked after failed sign-ins user_id=%s", user.id)
    if not user.tenant_id:
        return  # platform accounts have no tenant; the WARNING log above is the record
    from app.services.audit_service import get_audit_request_context
    request_id, source_ip = get_audit_request_context()
    session.add(PlatformAuditLog(
        actor_user_id=user.id,
        actor_role="system",
        tenant_id=user.tenant_id,
        target_user_id=user.id,
        action="STAFF_LOGIN_LOCKED",
        reason=f"{settings.LOGIN_MAX_FAILED_ATTEMPTS} failed sign-ins",
        request_id=request_id,
        source_ip=source_ip,
    ))
    try:
        await session.commit()
    except Exception:
        await session.rollback()
        logger.error("could not record staff lockout audit event user_id=%s", user.id)


@router.post("/login", response_model=TokenResponse)
async def login(payload: LoginRequest, session: AsyncSession = Depends(get_session), request: Request = None, response: Response = None):
    # Login accepts either email or username
    result = await session.execute(
        select(User).where(
            or_(User.email == payload.login_id, User.username == payload.login_id),
            User.is_active == True,  # noqa: E712
        )
    )
    user = result.scalar_one_or_none()

    invalid_credentials = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Invalid email/username or password",
    )
    if not user:
        raise invalid_credentials
    # A-45 (S-1): a locked account is refused even with the right password.
    if await login_lockout.is_locked(user.id):
        raise HTTPException(status_code=status.HTTP_423_LOCKED, detail=ACCOUNT_LOCKED_DETAIL)
    if not verify_password(payload.password, user.hashed_password):
        if await login_lockout.register_failure(user.id):
            await _audit_lockout(session, user)
        raise invalid_credentials
    await login_lockout.clear(user.id)
    if user.role in CLIENT_ONLY_ROLES:
        # A-08: field staff sign in on the field app (/api/field/v1) and never get a staff token.
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN,
                            detail="This account signs in on the field app")

    # super_admin is a platform operator — not bound to any hospital tenant.
    if user.role == "super_admin":
        extra_claims = {
            "role": "super_admin",
            "tenant_schema": "",
            "hospital_name": "",
            "full_name": user.full_name,
            "features": [],
            "must_change_password": user.must_change_password,
            "session_version": getattr(user, "session_version", 0),
        }
    else:
        # Fetch the hospital tenant and enforce it must be active.
        tenant_result = await session.execute(
            select(Tenant).where(Tenant.id == user.tenant_id)
        )
        tenant = tenant_result.scalar_one_or_none()
        if not tenant or not tenant.is_active:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Hospital account is inactive",
            )
        facility_id = await _load_login_facility(tenant, session)
        extra_claims = {
            "role": user.role,
            **_further_roles(user),
            "tenant_id": str(user.tenant_id),
            "tenant_schema": tenant.schema_name,
            "hospital_name": tenant.hospital_name,
            "timezone": getattr(tenant, "timezone", None) or "Asia/Kolkata",
            "logo_url": getattr(tenant, "logo_url", None),
            "primary_color": getattr(tenant, "primary_color", None),
            "secondary_color": getattr(tenant, "secondary_color", None),
            "full_name": user.full_name,
            "features": await _load_enabled_features(user.tenant_id, session),
            "must_change_password": bool(user.must_change_password),
            "session_version": getattr(user, "session_version", 0),
            "tenant_session_version": getattr(tenant, "session_version", 0),
        }
        if facility_id:
            extra_claims["facility_id"] = facility_id

    access_token = create_access_token(subject=str(user.id), extra_claims=extra_claims)
    refresh_token = create_refresh_token(subject=str(user.id), extra_claims=_refresh_token_claims(extra_claims))

    tokens = TokenResponse(
        access_token=access_token,
        refresh_token=refresh_token,
            must_change_password=bool(user.must_change_password),
        logo_url=extra_claims.get("logo_url"),
        primary_color=extra_claims.get("primary_color"),
        secondary_color=extra_claims.get("secondary_color"),
    )
    return session_cookie.deliver(tokens, request, response) if session_cookie.asked(request) else tokens


@router.post("/refresh", response_model=TokenResponse)
async def refresh(payload: RefreshRequest, session: AsyncSession = Depends(get_session), request: Request = None, response: Response = None):
    from jwt import PyJWTError
    try:
        in_cookie = not payload.refresh_token
        token_data = decode_token(payload.refresh_token or session_cookie.read(request, payload.user_id) or "")
        if token_data.get("type") != "refresh":
            raise ValueError
    except (PyJWTError, ValueError):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid refresh token")

    # Blocklist check — reject logged-out tokens immediately
    jti = token_data.get("jti")
    try:
        blocked = bool(jti and await is_token_blocked(jti))
    except Exception:
        blocked = False
    if blocked:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Token has been revoked")

    result = await session.execute(
        select(User).where(User.id == token_data["sub"], User.is_active == True)  # noqa: E712
    )
    user = result.scalar_one_or_none()
    if not user or user.role in CLIENT_ONLY_ROLES:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="User not found")
    token_iat = token_data.get("iat")
    if token_data.get("session_version", 0) != user.session_version:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Your session has been invalidated. Please log in again.")
    if user.tokens_valid_after and token_iat is not None and token_iat < int(user.tokens_valid_after.timestamp()):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Your session has been invalidated. Please log in again.")

    # Forced-logout check — reject refresh tokens issued before a feature-toggle event
    if user.role != "super_admin" and user.tenant_id:
        tenant_check = await session.get(Tenant, user.tenant_id)
        if not tenant_check or not tenant_check.is_active:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Hospital account is inactive")
        if token_data.get("tenant_session_version", 0) != tenant_check.session_version:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Your session has been invalidated. Please log in again.")
        if tenant_check.tokens_valid_after and token_iat is not None and token_iat < int(tenant_check.tokens_valid_after.timestamp()):
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Your session has been invalidated. Please log in again.")
        try:
            forced_logout_time = await get_tenant_forced_logout_time(str(user.tenant_id))
        except Exception:
            forced_logout_time = None
        if forced_logout_time is not None:
            token_iat = token_data.get("iat")
            if token_iat is not None and token_iat < int(forced_logout_time):
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail="Your session has been invalidated. Please log in again.",
                )

    if user.role == "super_admin":
        extra_claims = {
            "role": "super_admin",
            "tenant_schema": "",
            "hospital_name": "",
            "full_name": user.full_name,
            "features": [],
                "must_change_password": user.must_change_password,
            "session_version": getattr(user, "session_version", 0),
        }
    else:
        tenant_result = await session.execute(select(Tenant).where(Tenant.id == user.tenant_id))
        tenant = tenant_result.scalar_one_or_none()
        if not tenant or not tenant.is_active:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Hospital account is inactive")
        facility_id = await _load_login_facility(tenant, session)
        extra_claims = {
            "role": user.role,
            **_further_roles(user),
            "tenant_id": str(user.tenant_id),
            "tenant_schema": tenant.schema_name,
            "hospital_name": tenant.hospital_name,
            "timezone": getattr(tenant, "timezone", None) or "Asia/Kolkata",
            "logo_url": getattr(tenant, "logo_url", None),
            "primary_color": getattr(tenant, "primary_color", None),
            "secondary_color": getattr(tenant, "secondary_color", None),
            "full_name": user.full_name,
            "features": await _load_enabled_features(user.tenant_id, session),
            "must_change_password": bool(user.must_change_password),
            "session_version": getattr(user, "session_version", 0),
            "tenant_session_version": getattr(tenant, "session_version", 0),
        }
        if facility_id:
            extra_claims["facility_id"] = facility_id

    access_token = create_access_token(subject=str(user.id), extra_claims=extra_claims)
    new_refresh = create_refresh_token(subject=str(user.id), extra_claims=_refresh_token_claims(extra_claims))
    tokens = TokenResponse(
        access_token=access_token,
        refresh_token=new_refresh,
            must_change_password=bool(user.must_change_password),
        logo_url=extra_claims.get("logo_url"),
        primary_color=extra_claims.get("primary_color"),
        secondary_color=extra_claims.get("secondary_color"),
    )
    return session_cookie.deliver(tokens, request, response) if in_cookie else tokens


class LogoutRequest(RefreshRequest):
    pass


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
async def logout(payload: LogoutRequest, request: Request = None, response: Response = None):
    """
    Revoke a refresh token by adding its JTI to the Redis blocklist.
    The blocklist entry expires when the token itself would have expired,
    so Redis memory is self-managed.
    """
    from datetime import datetime, timezone
    from jwt import PyJWTError
    try:
        token = payload.refresh_token or session_cookie.read(request, payload.user_id)
        if token and not payload.refresh_token:
            session_cookie.forget(request, response)
        if not token and request is not None:
            # Someone else signed in from another tab and the cookie is theirs: end this page's own session by its access token.
            token = request.headers.get("authorization", "").removeprefix("Bearer ")
        token_data = decode_token(token or "")
    except PyJWTError:
        # Already invalid — treat as successfully logged out
        return

    jti = token_data.get("jti")
    exp = token_data.get("exp")
    if jti and exp:
        remaining = int(exp - datetime.now(timezone.utc).timestamp())
        if remaining > 0:
            try:
                await block_token(jti, remaining)
            except Exception:
                pass

    if token_data.get("sub"):
        from app.db.engine import AsyncSessionLocal
        async with AsyncSessionLocal() as session:
            user = await session.get(User, token_data["sub"])
            if user:
                user.session_version += 1
                user.tokens_valid_after = datetime.now(timezone.utc)
                await session.commit()


@router.post("/change-password", response_model=TokenResponse)
async def change_password(
    payload: ChangePasswordRequest,
    session: AsyncSession = Depends(get_session),
    current_user: dict = Depends(get_current_user),
    request: Request = None,
    response: Response = None,
):
    """Allow any authenticated user to change their own password and return refreshed tokens."""
    user_id: str = current_user.get("sub")
    user = (await session.execute(
        select(User).where(User.id == user_id, User.is_active == True)  # noqa: E712
    )).scalar_one_or_none()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    if not verify_password(payload.current_password, user.hashed_password):
        raise HTTPException(status_code=400, detail="Current password is incorrect")

    user.hashed_password = hash_password(payload.new_password)
    user.must_change_password = False
    user.password_changed_at = datetime.now(timezone.utc)
    user.session_version = getattr(user, "session_version", 0) + 1
    user.tokens_valid_after = datetime.now(timezone.utc)
    await session.commit()

    if user.role == "super_admin":
        extra_claims = {
            "role": "super_admin",
            "tenant_schema": "",
            "hospital_name": "",
            "full_name": user.full_name,
            "features": [],
            "must_change_password": False,
            "session_version": getattr(user, "session_version", 0),
        }
    else:
        tenant = (await session.execute(select(Tenant).where(Tenant.id == user.tenant_id))).scalar_one_or_none()
        if not tenant or not tenant.is_active:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Hospital account is inactive")
        facility_id = await _load_login_facility(tenant, session)
        extra_claims = {
            "role": user.role,
            **_further_roles(user),
            "tenant_id": str(user.tenant_id),
            "tenant_schema": tenant.schema_name,
            "hospital_name": tenant.hospital_name,
            "timezone": getattr(tenant, "timezone", None) or "Asia/Kolkata",
            "logo_url": getattr(tenant, "logo_url", None),
            "primary_color": getattr(tenant, "primary_color", None),
            "secondary_color": getattr(tenant, "secondary_color", None),
            "full_name": user.full_name,
            "features": await _load_enabled_features(user.tenant_id, session),
            "must_change_password": False,
            "session_version": getattr(user, "session_version", 0),
            "tenant_session_version": getattr(tenant, "session_version", 0),
        }
        if facility_id:
            extra_claims["facility_id"] = facility_id

    access_token = create_access_token(subject=str(user.id), extra_claims=extra_claims)
    refresh_token = create_refresh_token(subject=str(user.id), extra_claims=_refresh_token_claims(extra_claims))
    tokens = TokenResponse(access_token=access_token, refresh_token=refresh_token, must_change_password=False)
    return session_cookie.deliver(tokens, request, response) if session_cookie.asked(request) else tokens
