"""
Super Admin — Tenant Management API.

All endpoints require role=super_admin.
Allows viewing, configuring, suspending, and managing feature entitlements
for every tenant hospital in the system.
"""
import re
import sys
import uuid
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile, status
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import delete as sa_delete, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import login_lockout
from app.core.dependencies import get_current_user, require_role
from app.core.features import ALL_FEATURES, PLAN_FEATURES
from app.core.redis_client import (
    allow_tenant_admin_password_reset,
    invalidate_feature_cache,
    invalidate_tenant_status_cache,
)
from app.core.security import hash_password, generate_temp_password
from app.db.engine import get_session
from app.models.public.platform_audit_log import PlatformAuditLog
from app.models.public.tenant_feature import TenantFeature
from app.models.public.user import Tenant, User
from app.services.icd10_standard import load_standard_icd10
from app.services.logo_service import save_tenant_logo
from app.services.tenant_provisioning import migrate_tenant_schema

router = APIRouter(dependencies=[Depends(require_role("super_admin"))])


# ── Pydantic schemas ──────────────────────────────────────────────────────────

class TenantListItem(BaseModel):
    id: uuid.UUID
    hospital_name: str
    schema_name: str
    contact_email: str
    contact_phone: str | None
    logo_url: str | None
    primary_color: str | None
    secondary_color: str | None
    plan: str
    is_active: bool
    enabled_features: list[str]
    feature_count: int

    model_config = {"from_attributes": True}


class TenantDetail(BaseModel):
    id: uuid.UUID
    hospital_name: str
    schema_name: str
    contact_email: str
    contact_phone: str | None
    logo_url: str | None
    primary_color: str | None
    secondary_color: str | None
    plan: str
    is_active: bool
    features: dict[str, bool]   # {feature_key: enabled}
    admin_username: str | None = None
    admin_email: str | None = None

    model_config = {"from_attributes": True}


class TenantUpdate(BaseModel):
    hospital_name: str | None = None
    contact_email: str | None = None
    contact_phone: str | None = None
    plan: str | None = None
    is_active: bool | None = None
    logo_url: str | None = None
    primary_color: str | None = None
    secondary_color: str | None = None


class FeatureBulkSet(BaseModel):
    enabled_features: list[str]     # keys that should be enabled; rest are disabled


class TenantLogoUploadResponse(BaseModel):
    logo_url: str
    primary_color: str
    secondary_color: str


class FeatureToggle(BaseModel):
    enabled: bool


class TenantAdminPasswordResetRequest(BaseModel):
    reason: str = Field(..., min_length=5, max_length=500)

    @field_validator("reason")
    @classmethod
    def normalize_reason(cls, value: str) -> str:
        value = value.strip()
        if not 5 <= len(value) <= 500:
            raise ValueError("reason must be between 5 and 500 characters")
        return value


class TenantAdminPasswordResetResponse(BaseModel):
    message: str
    tenant_id: uuid.UUID
    user_id: uuid.UUID
    username: str
    email: str | None
    temporary_password: str
    must_change_password: bool


class CreateTenantRequest(BaseModel):
    hospital_name: str
    schema_name: str        # lowercase, alphanumeric + underscore
    contact_email: str
    contact_phone: str | None = None
    plan: str = "starter"
    logo_url: str | None = None
    primary_color: str | None = None
    secondary_color: str | None = None


class CreateTenantResponse(BaseModel):
    id: uuid.UUID
    hospital_name: str
    schema_name: str
    contact_email: str
    contact_phone: str | None
    logo_url: str | None
    primary_color: str | None
    secondary_color: str | None
    plan: str
    username: str
    default_password: str


# ── Helpers ───────────────────────────────────────────────────────────────────

async def _get_tenant_or_404(tenant_id: uuid.UUID, session: AsyncSession) -> Tenant:
    tenant = await session.get(Tenant, tenant_id)
    if not tenant:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Tenant not found")
    return tenant


def _validate_schema_name(schema_name: str) -> None:
    if not re.match(r'^[a-z][a-z0-9_]{1,62}$', schema_name):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="schema_name must start with a lowercase letter, contain only lowercase letters, digits, and underscores, and be 2–63 characters.",
        )
    if schema_name in {"public", "information_schema", "pg_catalog", "pg_toast"}:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Schema name '{schema_name}' is reserved.",
        )


def _validate_color(value: str | None, field: str) -> str | None:
    if value is None or value == "":
        return None
    color = value.strip()
    if not re.match(r"^#[0-9a-fA-F]{6}$", color):
        raise HTTPException(status_code=422, detail=f"{field} must be a 6-digit hex color such as #2563eb.")
    return color.lower()
async def _generate_admin_username(session: AsyncSession) -> str:
    """Return 'hospitalAdmin', 'hospitalAdmin2', … — first globally available."""
    base = "hospitalAdmin"
    candidate = base
    for i in range(2, 1000):
        exists = (await session.execute(
            select(User.id).where(User.username == candidate)
        )).scalar_one_or_none()
        if not exists:
            return candidate
        candidate = f"{base}{i}"
    raise RuntimeError("Could not generate unique admin username")


async def _get_feature_map(tenant_id: uuid.UUID, session: AsyncSession) -> dict[str, bool]:
    """Return {feature_key: enabled} for all known features for this tenant."""
    rows = await session.execute(
        select(TenantFeature.feature, TenantFeature.enabled).where(
            TenantFeature.tenant_id == tenant_id
        )
    )
    db_map = {row[0]: row[1] for row in rows.fetchall()}
    # Fill in any features not yet in DB as disabled
    return {f: db_map.get(f, False) for f in ALL_FEATURES}


async def _upsert_features(
    tenant_id: uuid.UUID,
    feature_map: dict[str, bool],
    session: AsyncSession,
) -> None:
    """Upsert TenantFeature rows according to the provided feature_map."""
    existing_rows = (await session.execute(
        select(TenantFeature).where(TenantFeature.tenant_id == tenant_id)
    )).scalars().all()
    existing = {row.feature: row for row in existing_rows}

    for feature, enabled in feature_map.items():
        if feature in existing:
            existing[feature].enabled = enabled
        else:
            session.add(TenantFeature(tenant_id=tenant_id, feature=feature, enabled=enabled))
    await session.commit()


# ── Endpoints ─────────────────────────────────────────────────────────────────

@router.get("/features", response_model=list[str])
async def list_features() -> list[str]:
    """Return the canonical list of all known feature keys."""
    return ALL_FEATURES


@router.get("/hospitals", response_model=list[TenantListItem])
async def list_tenants(
    session: AsyncSession = Depends(get_session),
) -> list[dict[str, Any]]:
    """List all tenant hospitals with plan, status, and enabled feature summary."""
    tenants = (await session.execute(
        select(Tenant).order_by(Tenant.hospital_name)
    )).scalars().all()

    result = []
    for tenant in tenants:
        feature_map = await _get_feature_map(tenant.id, session)
        enabled = [k for k, v in feature_map.items() if v]
        result.append(TenantListItem(
            id=tenant.id,
            hospital_name=tenant.hospital_name,
            schema_name=tenant.schema_name,
            contact_email=tenant.contact_email,
            contact_phone=tenant.contact_phone,
            logo_url=tenant.logo_url,
            primary_color=tenant.primary_color,
            secondary_color=tenant.secondary_color,
            plan=tenant.plan,
            is_active=tenant.is_active,
            enabled_features=enabled,
            feature_count=len(enabled),
        ))
    return result


@router.get("/hospitals/{tenant_id}", response_model=TenantDetail)
async def get_tenant(
    tenant_id: uuid.UUID,
    session: AsyncSession = Depends(get_session),
) -> TenantDetail:
    """Get a single tenant with all feature toggle states."""
    tenant = await _get_tenant_or_404(tenant_id, session)
    feature_map = await _get_feature_map(tenant.id, session)
    admins = (await session.execute(
        select(User.username, User.email).where(
            User.tenant_id == tenant.id,
            User.role == "hospital_admin",
            User.is_active == True,  # noqa: E712
        )
    )).all()
    admin_username, admin_email = admins[0] if len(admins) == 1 else (None, None)
    return TenantDetail(
        id=tenant.id,
        hospital_name=tenant.hospital_name,
        schema_name=tenant.schema_name,
        contact_email=tenant.contact_email,
        contact_phone=tenant.contact_phone,
        logo_url=tenant.logo_url,
        primary_color=tenant.primary_color,
        secondary_color=tenant.secondary_color,
        plan=tenant.plan,
        is_active=tenant.is_active,
        features=feature_map,
        admin_username=admin_username,
        admin_email=admin_email,
    )


@router.post("/hospitals/{tenant_id}/logo", response_model=TenantLogoUploadResponse)
async def upload_tenant_logo(
    tenant_id: uuid.UUID,
    file: UploadFile = File(...),
    session: AsyncSession = Depends(get_session),
) -> TenantLogoUploadResponse:
    """Upload a tenant's logo image and auto-derive its brand colors from it."""
    tenant = await _get_tenant_or_404(tenant_id, session)
    logo_url, primary_color, secondary_color = await save_tenant_logo(tenant.id, file)
    tenant.logo_url = logo_url
    tenant.primary_color = primary_color
    tenant.secondary_color = secondary_color
    await session.commit()
    return TenantLogoUploadResponse(logo_url=logo_url, primary_color=primary_color, secondary_color=secondary_color)


@router.post(
    "/tenants/{tenant_id}/admin/reset-password",
    response_model=TenantAdminPasswordResetResponse,
)
async def reset_tenant_admin_password(
    tenant_id: uuid.UUID,
    body: TenantAdminPasswordResetRequest,
    request: Request,
    session: AsyncSession = Depends(get_session),
    current_user: dict = Depends(require_role("super_admin")),
) -> TenantAdminPasswordResetResponse:
    """Reset exactly one active tenant hospital_admin and return its secret once."""
    tenant = await session.get(Tenant, tenant_id)
    if not tenant or not tenant.is_active:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Active tenant not found")

    try:
        allowed = await allow_tenant_admin_password_reset(current_user["sub"], tenant_id)
    except Exception:
        # Redis is not part of the durable security boundary; DB versioning below
        # still revokes every existing access and refresh token.
        allowed = True
    if not allowed:
        raise HTTPException(status_code=status.HTTP_429_TOO_MANY_REQUESTS, detail="Password reset rate limit exceeded")

    admins = (await session.execute(
        select(User)
        .where(User.tenant_id == tenant_id, User.role == "hospital_admin", User.is_active == True)  # noqa: E712
        .with_for_update()
    )).scalars().all()
    if not admins:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Active tenant administrator not found")
    if len(admins) != 1:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Tenant has multiple active administrators")

    admin = admins[0]
    temporary_password = generate_temp_password()
    admin.hashed_password = hash_password(temporary_password)
    admin.must_change_password = True
    admin.password_changed_at = None
    admin.session_version = getattr(admin, "session_version", 0) + 1
    admin.tokens_valid_after = datetime.now(timezone.utc)

    from app.services.audit_service import get_audit_request_context
    request_id, source_ip = get_audit_request_context()
    session.add(PlatformAuditLog(
        actor_user_id=uuid.UUID(current_user["sub"]),
        actor_role="super_admin",
        tenant_id=tenant.id,
        target_user_id=admin.id,
        action="TENANT_ADMIN_PASSWORD_RESET",
        reason=body.reason,
        request_id=request_id,
        source_ip=source_ip or (request.client.host if request.client else None),
    ))
    await session.commit()

    try:
        await invalidate_tenant_status_cache(tenant.id)
    except Exception:
        pass

    return TenantAdminPasswordResetResponse(
        message="Tenant administrator password reset successfully",
        tenant_id=tenant.id,
        user_id=admin.id,
        username=admin.username,
        email=admin.email,
        temporary_password=temporary_password,
        must_change_password=True,
    )


@router.post("/tenants/{tenant_id}/users/{user_id}/unlock", response_model=dict)
async def unlock_tenant_user(
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    body: TenantAdminPasswordResetRequest,
    request: Request,
    session: AsyncSession = Depends(get_session),
    current_user: dict = Depends(require_role("super_admin")),
) -> dict:
    """A-45: lift a sign-in lockout for a user of one hospital (e.g. its locked-out administrator)."""
    user = (await session.execute(
        select(User).where(User.id == user_id, User.tenant_id == tenant_id)
    )).scalar_one_or_none()
    if not user:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")
    try:
        was_locked = await login_lockout.unlock(user.id)
    except Exception:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                            detail="Unlock is unavailable right now. Try again shortly.")

    from app.services.audit_service import get_audit_request_context
    request_id, source_ip = get_audit_request_context()
    session.add(PlatformAuditLog(
        actor_user_id=uuid.UUID(current_user["sub"]),
        actor_role="super_admin",
        tenant_id=tenant_id,
        target_user_id=user.id,
        action="STAFF_LOGIN_UNLOCKED",
        reason=body.reason,
        request_id=request_id,
        source_ip=source_ip or (request.client.host if request.client else None),
    ))
    await session.commit()
    return {"detail": "Account unlocked." if was_locked else "Account was not locked.", "was_locked": was_locked}


@router.patch("/hospitals/{tenant_id}", response_model=TenantDetail)
async def update_tenant(
    tenant_id: uuid.UUID,
    body: TenantUpdate,
    session: AsyncSession = Depends(get_session),
) -> TenantDetail:
    """Update a tenant's hospital_name, plan, or is_active status."""
    tenant = await _get_tenant_or_404(tenant_id, session)

    if body.hospital_name is not None:
        name = body.hospital_name.strip()
        if not name:
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="hospital_name cannot be empty.")
        tenant.hospital_name = name

    if body.contact_email is not None:
        email = body.contact_email.strip()
        if not email:
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="contact_email cannot be empty.")
        tenant.contact_email = email

    if body.contact_phone is not None:
        tenant.contact_phone = body.contact_phone.strip() or None

    if body.plan is not None:
        if body.plan not in PLAN_FEATURES:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"Invalid plan '{body.plan}'. Must be one of: {list(PLAN_FEATURES.keys())}",
            )
        tenant.plan = body.plan

    if body.is_active is not None:
        tenant.is_active = body.is_active
        tenant.session_version += 1
        tenant.tokens_valid_after = datetime.now(timezone.utc)

    if body.logo_url is not None:
        tenant.logo_url = body.logo_url.strip() or None
    if body.primary_color is not None:
        tenant.primary_color = _validate_color(body.primary_color, "primary_color")
    if body.secondary_color is not None:
        tenant.secondary_color = _validate_color(body.secondary_color, "secondary_color")

    await session.commit()
    await session.refresh(tenant)

    if body.is_active is not None:
        # Deactivating (or reactivating) a tenant must take effect immediately —
        # invalidate the tenant-status cache used by TenantMiddleware and force
        # all existing sessions for this tenant to re-authenticate.
        await invalidate_tenant_status_cache(tenant.id)
        await invalidate_feature_cache(tenant.id)

    feature_map = await _get_feature_map(tenant.id, session)
    return TenantDetail(
        id=tenant.id,
        hospital_name=tenant.hospital_name,
        schema_name=tenant.schema_name,
        contact_email=tenant.contact_email,
        contact_phone=tenant.contact_phone,
        logo_url=tenant.logo_url,
        primary_color=tenant.primary_color,
        secondary_color=tenant.secondary_color,
        plan=tenant.plan,
        is_active=tenant.is_active,
        features=feature_map,
    )


@router.put("/hospitals/{tenant_id}/features", response_model=TenantDetail)
async def bulk_set_features(
    tenant_id: uuid.UUID,
    body: FeatureBulkSet,
    session: AsyncSession = Depends(get_session),
) -> TenantDetail:
    """
    Bulk-set all features for a tenant.
    Features in enabled_features → enabled=True; all others → enabled=False.
    Typically called when changing a tenant's plan.
    """
    tenant = await _get_tenant_or_404(tenant_id, session)

    # Validate keys
    invalid = [f for f in body.enabled_features if f not in ALL_FEATURES]
    if invalid:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Unknown feature keys: {invalid}",
        )

    feature_map = {f: (f in body.enabled_features) for f in ALL_FEATURES}
    await _upsert_features(tenant.id, feature_map, session)
    await invalidate_feature_cache(tenant.id)

    # Refresh and return
    updated_map = await _get_feature_map(tenant.id, session)
    return TenantDetail(
        id=tenant.id,
        hospital_name=tenant.hospital_name,
        schema_name=tenant.schema_name,
        contact_email=tenant.contact_email,
        contact_phone=tenant.contact_phone,
        logo_url=tenant.logo_url,
        primary_color=tenant.primary_color,
        secondary_color=tenant.secondary_color,
        plan=tenant.plan,
        is_active=tenant.is_active,
        features=updated_map,
    )


@router.patch("/hospitals/{tenant_id}/features/{feature}", response_model=TenantDetail)
async def toggle_feature(
    tenant_id: uuid.UUID,
    feature: str,
    body: FeatureToggle,
    session: AsyncSession = Depends(get_session),
) -> TenantDetail:
    """Toggle a single feature on or off for a tenant."""
    if feature not in ALL_FEATURES:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Unknown feature '{feature}'. Must be one of: {ALL_FEATURES}",
        )

    tenant = await _get_tenant_or_404(tenant_id, session)

    existing = (await session.execute(
        select(TenantFeature).where(
            TenantFeature.tenant_id == tenant_id,
            TenantFeature.feature == feature,
        )
    )).scalar_one_or_none()

    if existing:
        existing.enabled = body.enabled
    else:
        session.add(TenantFeature(tenant_id=tenant_id, feature=feature, enabled=body.enabled))

    await session.commit()
    await invalidate_feature_cache(tenant_id)

    feature_map = await _get_feature_map(tenant.id, session)
    return TenantDetail(
        id=tenant.id,
        hospital_name=tenant.hospital_name,
        schema_name=tenant.schema_name,
        contact_email=tenant.contact_email,
        contact_phone=tenant.contact_phone,
        logo_url=tenant.logo_url,
        primary_color=tenant.primary_color,
        secondary_color=tenant.secondary_color,
        plan=tenant.plan,
        is_active=tenant.is_active,
        features=feature_map,
    )


@router.post("/hospitals", response_model=CreateTenantResponse, status_code=201)
async def create_tenant(
    body: CreateTenantRequest,
    session: AsyncSession = Depends(get_session),
) -> CreateTenantResponse:
    """
    Provision a new tenant hospital:
    1. Validate & create Tenant record
    2. Create PostgreSQL schema
    3. Seed plan features
    4. Run alembic upgrade head (provisions schema tables) and load the standard ICD-10 list
    5. Create default hospital_admin user (username=hospitalAdmin, password=securely generated, must change on first login)
    """
    _validate_schema_name(body.schema_name)

    if body.plan not in PLAN_FEATURES:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Invalid plan. Must be one of: {list(PLAN_FEATURES.keys())}",
        )

    primary_color = _validate_color(body.primary_color, "primary_color")
    secondary_color = _validate_color(body.secondary_color, "secondary_color")

    # Uniqueness check
    dup_schema = (await session.execute(
        select(Tenant.id).where(Tenant.schema_name == body.schema_name)
    )).scalar_one_or_none()
    if dup_schema:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=f"Schema '{body.schema_name}' is already in use.")

    dup_email = (await session.execute(
        select(Tenant.id).where(Tenant.contact_email == body.contact_email)
    )).scalar_one_or_none()
    if dup_email:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=f"A tenant with email '{body.contact_email}' already exists.")

    # 1. Create Tenant record
    tenant = Tenant(
        id=uuid.uuid4(),
        hospital_name=body.hospital_name,
        schema_name=body.schema_name,
        contact_email=body.contact_email,
        contact_phone=body.contact_phone,
        logo_url=body.logo_url.strip() if body.logo_url else None,
        primary_color=primary_color,
        secondary_color=secondary_color,
        plan=body.plan,
        is_active=True,
    )
    session.add(tenant)
    await session.flush()   # assigns tenant.id before commit

    # 2. Create PostgreSQL schema
    await session.execute(text("SET search_path TO public"))
    await session.execute(text(f'CREATE SCHEMA IF NOT EXISTS "{body.schema_name}"'))
    await session.commit()

    # 3. Seed plan features (run after commit so tenant.id is stable)
    plan_feature_map = {f: (f in PLAN_FEATURES[body.plan]) for f in ALL_FEATURES}
    await _upsert_features(tenant.id, plan_feature_map, session)

    # 4. Bring the new tenant schema to the Alembic head (shared with app.scripts.seed)
    tenant_id = tenant.id   # a rollback below expires the object
    try:
        await migrate_tenant_schema(body.schema_name)
        await load_standard_icd10(session, body.schema_name)   # HMS-R029
        await session.commit()
    except Exception as exc:
        await session.rollback()
        # Best-effort rollback: drop schema + delete tenant + features
        await session.execute(text(f'DROP SCHEMA IF EXISTS "{body.schema_name}" CASCADE'))
        await session.execute(sa_delete(TenantFeature).where(TenantFeature.tenant_id == tenant_id))
        stale = await session.get(Tenant, tenant_id)
        if stale:
            await session.delete(stale)
        await session.commit()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Schema migration failed — tenant rolled back. Details: {exc}",
        )

    # 5. Create default hospital_admin user
    username = await _generate_admin_username(session)
    # Unique, cryptographically random per tenant creation — never a fixed/predictable
    # value. Returned exactly once in this super_admin-only response as the approved
    # one-time credential handoff; the account must change it on first login.
    default_password = generate_temp_password()
    admin = User(
        id=uuid.uuid4(),
        tenant_id=tenant.id,
        tenant_name=body.schema_name,
        email=f"admin@{body.schema_name}.local",
        username=username,
        hashed_password=hash_password(default_password),
        full_name="Hospital Admin",
        role="hospital_admin",
        must_change_password=True,
        password_changed_at=None,
    )
    session.add(admin)
    await session.commit()

    return CreateTenantResponse(
        id=tenant.id,
        hospital_name=tenant.hospital_name,
        schema_name=tenant.schema_name,
        contact_email=tenant.contact_email,
        contact_phone=tenant.contact_phone,
        logo_url=tenant.logo_url,
        primary_color=tenant.primary_color,
        secondary_color=tenant.secondary_color,
        plan=tenant.plan,
        username=username,
        default_password=default_password,
    )


@router.delete("/hospitals/{tenant_id}", status_code=204)
async def delete_tenant(
    tenant_id: uuid.UUID,
    session: AsyncSession = Depends(get_session),
) -> None:
    """
    Permanently delete a tenant:
    1. Delete all TenantFeature rows
    2. Delete tenant users while preserving platform Super Admins
    3. Delete the Tenant record
    4. Drop the PostgreSQL schema (CASCADE — removes all tables)
    """
    tenant = await _get_tenant_or_404(tenant_id, session)
    schema_name = tenant.schema_name

    await session.execute(sa_delete(TenantFeature).where(TenantFeature.tenant_id == tenant_id))
    await session.execute(
        sa_delete(User).where(User.tenant_id == tenant_id, User.role != "super_admin")
    )
    await session.delete(tenant)
    await session.execute(text(f'DROP SCHEMA IF EXISTS "{schema_name}" CASCADE'))
    await session.commit()
