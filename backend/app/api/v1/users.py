"""
Users API — list, create, and manage tenant staff users (hospital_admin only).
Doctors are excluded; use POST /doctors/onboard instead.
"""
import asyncio
import uuid as _uuid
from datetime import datetime, timezone
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, EmailStr, Field, field_validator
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import login_lockout
from app.core import roles as user_roles
from app.core.dependencies import require_role
from app.core.security import hash_password, generate_temp_password
from app.core.sms import send_staff_credentials
from app.core.username import generate_username
from app.db.engine import get_session
from app.models.public.user import Tenant, User
from app.services.audit_service import record_audit

router = APIRouter()

# Roles that hospital_admin can create/manage (doctors go via /doctors/onboard)
MANAGEABLE_ROLES = {"receptionist", "nurse", "billing_officer", "hospital_admin", "lab_technician", "pharmacist", "store_manager",
                    "operations_manager",  # monitors operations; no clinical content, billing or revenue
                    "auditor",             # HMS-R046: reads the audit log and the Pharmacy oversight screens; never next to another role
                    "field_staff"}   # A-08: field staff sign in only on /api/field/v1


def _checked_extras(role: str, extras: List[str]) -> List[str]:
    """HMS-R069: the further roles as stored, or 422 with what cannot be combined."""
    wrong = sorted({r for r in extras if r not in user_roles.COMBINABLE_ROLES})
    if extras and role not in user_roles.COMBINABLE_ROLES:
        wrong = [role]
    if wrong:
        raise HTTPException(status_code=422, detail=f"These roles cannot be combined with another: {', '.join(wrong)}")
    return user_roles.valid_extras(role, extras)


class UserCreate(BaseModel):
    email: Optional[EmailStr] = None
    phone: str = Field(..., pattern=r"^\+?[1-9]\d{9,14}$")
    password: Optional[str] = Field(
        None,
        min_length=8,
        description="Auto-generated if omitted. Will be sent via SMS.",
    )
    username: Optional[str] = Field(
        None, min_length=3, max_length=50, pattern=r"^[a-z0-9_]+$"
    )
    full_name: str = Field(..., min_length=1, max_length=255)
    role: str
    extra_roles: List[str] = Field(default_factory=list, max_length=10)
    gender: Optional[str] = Field(None, pattern=r"^(male|female)$")
    send_via: str = Field("whatsapp", pattern=r"^(sms|whatsapp|none)$")   # none: shown once to the admin only

    @field_validator("role")
    @classmethod
    def role_must_be_manageable(cls, v: str) -> str:
        if v not in MANAGEABLE_ROLES:
            raise ValueError(f"Role must be one of: {', '.join(sorted(MANAGEABLE_ROLES))}")
        return v

    @field_validator("username", mode="before")
    @classmethod
    def empty_str_to_none(cls, v: object) -> object:
        if isinstance(v, str) and v.strip() == "":
            return None
        return v

    @field_validator("email", mode="before")
    @classmethod
    def empty_email_to_none(cls, v: object) -> object:
        if isinstance(v, str) and v.strip() == "":
            return None
        return v


class UserUpdate(BaseModel):
    full_name: Optional[str] = Field(None, min_length=1, max_length=255)
    is_active: Optional[bool] = None
    role: Optional[str] = None
    extra_roles: Optional[List[str]] = Field(None, max_length=10)   # the whole list; [] takes them all away


class PasswordResetRequest(BaseModel):
    send_via: str = Field("sms", pattern=r"^(sms|whatsapp|none)$")


async def _hand_over(*, send_via: str, **message) -> str:
    """Send sign-in details and say what happened (HMS-R023). ``message`` holds a password: never log it."""
    if send_via == "none":
        return "not_requested"
    return await asyncio.to_thread(send_staff_credentials, send_via=send_via, **message)


def _row_to_dict(r: User) -> dict:
    return {
        "id": str(r.id),
        "full_name": r.full_name,
        "email": r.email,
        "username": r.username,
        "phone": r.phone,
        "role": r.role,
        "extra_roles": user_roles.valid_extras(r.role, r.extra_roles),
        "is_active": r.is_active,
        "tenant_name": r.tenant_name,
    }


@router.get("", response_model=List[dict])
async def list_users(
    role: Optional[str] = None,
    include_inactive: bool = False,
    session: AsyncSession = Depends(get_session),
    current_user: dict = Depends(require_role("operations_manager", "hospital_admin", "super_admin")),
):
    """Returns all non-doctor users belonging to the caller's tenant."""
    tenant_schema: str = current_user.get("tenant_schema", "")
    tenant = (await session.execute(
        select(Tenant).where(Tenant.schema_name == tenant_schema)
    )).scalar_one_or_none()
    if not tenant:
        return []

    stmt = (
        select(User)
        .where(
            User.tenant_id == tenant.id,
            User.role != "doctor",
            User.role != "super_admin",   # super_admin is platform-level, not hospital staff
        )
        .order_by(User.full_name)
    )
    if not include_inactive:
        stmt = stmt.where(User.is_active == True)  # noqa: E712
    if role:
        stmt = stmt.where(user_roles.user_holds_sql(User, role))

    rows = (await session.execute(stmt)).scalars().all()
    return [_row_to_dict(r) for r in rows]


@router.post("", response_model=dict, status_code=status.HTTP_201_CREATED)
async def create_user(
    payload: UserCreate,
    session: AsyncSession = Depends(get_session),
    current_user: dict = Depends(require_role("hospital_admin")),
):
    """Create a new staff user (non-doctor). Sends credentials via SMS."""
    extra_roles = _checked_extras(payload.role, payload.extra_roles)
    tenant_schema: str = current_user.get("tenant_schema", "")
    tenant = (await session.execute(
        select(Tenant).where(Tenant.schema_name == tenant_schema)
    )).scalar_one_or_none()
    if not tenant:
        raise HTTPException(status_code=400, detail="Tenant not found")

    if payload.email and (await session.execute(select(User).where(User.email == payload.email))).scalar_one_or_none():
        raise HTTPException(status_code=409, detail="A user with this email already exists")

    temp_password = payload.password or generate_temp_password()
    username = payload.username or await generate_username(payload.full_name, session)
    if payload.username:
        if (await session.execute(select(User).where(User.username == username))).scalar_one_or_none():
            raise HTTPException(status_code=409, detail=f"Username '{username}' is already taken")

    new_user = User(
        id=_uuid.uuid4(),
        tenant_id=tenant.id,
        tenant_name=tenant_schema,
        email=payload.email,
        username=username,
        phone=payload.phone,
        hashed_password=hash_password(temp_password),
        full_name=payload.full_name,
        role=payload.role,
        extra_roles=extra_roles,
        must_change_password=True,
        password_changed_at=None,
    )
    session.add(new_user)
    await session.flush()
    record_audit(
        session,
        current_user=current_user,
        action="CREATE",
        resource_type="user",
        resource_id=new_user.id,
        new_value={"role": new_user.role, "extra_roles": new_user.extra_roles, "is_active": new_user.is_active, "username": new_user.username},
    )
    await session.commit()

    delivery = await _hand_over(
        to_phone=payload.phone,
        full_name=payload.full_name,
        username=username,
        password=temp_password,
        hospital_name=tenant.hospital_name,
        role=payload.role,
        gender=payload.gender or "",
        is_new=True,
        send_via=payload.send_via,
    )

    # Shown once to the admin who created the account; it must be changed at the first sign-in.
    return {**_row_to_dict(new_user), "temp_password": temp_password, "delivery_status": delivery}


@router.patch("/{user_id}", response_model=dict)
async def update_user(
    user_id: _uuid.UUID,
    payload: UserUpdate,
    session: AsyncSession = Depends(get_session),
    current_user: dict = Depends(require_role("hospital_admin")),
):
    """Update a staff user's name, active status or roles.

    A new main role signs the person out. A further role taken away stops working at once; one given works from the next
    sign-in or token refresh.
    """
    tenant_schema: str = current_user.get("tenant_schema", "")
    tenant = (await session.execute(
        select(Tenant).where(Tenant.schema_name == tenant_schema)
    )).scalar_one_or_none()
    if not tenant:
        raise HTTPException(status_code=400, detail="Tenant not found")

    user = (await session.execute(
        select(User).where(User.id == user_id, User.tenant_id == tenant.id)
    )).scalar_one_or_none()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    if user.role == "doctor":
        raise HTTPException(status_code=400, detail="Use /doctors endpoints to manage doctors")

    old_user_value = {"full_name": user.full_name, "is_active": user.is_active, "role": user.role,
                      "extra_roles": user_roles.valid_extras(user.role, user.extra_roles)}
    if payload.full_name is not None:
        user.full_name = payload.full_name
    if payload.is_active is not None:
        user.is_active = payload.is_active
        user.session_version += 1
        user.tokens_valid_after = datetime.now(timezone.utc)
    if payload.role is not None:
        if payload.role not in MANAGEABLE_ROLES:
            raise HTTPException(status_code=422, detail="Role is not manageable by hospital admin")
        if payload.role != user.role:
            user.role = payload.role
            user.session_version += 1
            user.tokens_valid_after = datetime.now(timezone.utc)
            user.extra_roles = user_roles.valid_extras(user.role, user.extra_roles)
    if payload.extra_roles is not None:
        user.extra_roles = _checked_extras(user.role, payload.extra_roles)

    record_audit(
        session,
        current_user=current_user,
        action="UPDATE",
        resource_type="user",
        resource_id=user.id,
        old_value=old_user_value,
        new_value={"full_name": payload.full_name if payload.full_name is not None else user.full_name,
               "is_active": payload.is_active if payload.is_active is not None else user.is_active,
               "role": user.role, "extra_roles": user_roles.valid_extras(user.role, user.extra_roles)},
    )
    await session.commit()
    return _row_to_dict(user)


@router.post("/{user_id}/unlock", response_model=dict)
async def unlock_user(
    user_id: _uuid.UUID,
    session: AsyncSession = Depends(get_session),
    current_user: dict = Depends(require_role("hospital_admin")),
):
    """A-45: lift a sign-in lockout for a staff user of this hospital (doctors included)."""
    tenant_schema: str = current_user.get("tenant_schema", "")
    tenant = (await session.execute(
        select(Tenant).where(Tenant.schema_name == tenant_schema)
    )).scalar_one_or_none()
    if not tenant:
        raise HTTPException(status_code=400, detail="Tenant not found")
    user = (await session.execute(
        select(User).where(User.id == user_id, User.tenant_id == tenant.id)
    )).scalar_one_or_none()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    try:
        was_locked = await login_lockout.unlock(user.id)
    except Exception:
        raise HTTPException(status_code=503, detail="Unlock is unavailable right now. Try again shortly.")
    record_audit(
        session,
        current_user=current_user,
        action="UNLOCK_LOGIN",
        resource_type="user",
        resource_id=user.id,
        new_value={"was_locked": was_locked},
    )
    await session.commit()
    return {"detail": "Account unlocked." if was_locked else "Account was not locked.", "was_locked": was_locked}


@router.post("/{user_id}/reset-password", response_model=dict)
async def reset_user_password(
    user_id: _uuid.UUID,
    payload: PasswordResetRequest = PasswordResetRequest(),
    session: AsyncSession = Depends(get_session),
    current_user: dict = Depends(require_role("hospital_admin")),
):
    """Give a staff user a new random password. It is sent as asked and returned once, so an admin can hand it over in
    person when the message was not sent (HMS-R023). ``delivery_status``: sent (accepted by the provider), failed,
    not_configured, no_phone or not_requested."""
    tenant_schema: str = current_user.get("tenant_schema", "")
    tenant = (await session.execute(
        select(Tenant).where(Tenant.schema_name == tenant_schema)
    )).scalar_one_or_none()
    if not tenant:
        raise HTTPException(status_code=400, detail="Tenant not found")

    user = (await session.execute(
        select(User).where(User.id == user_id, User.tenant_id == tenant.id)
    )).scalar_one_or_none()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    if user.role == "doctor":
        raise HTTPException(status_code=400, detail="Use /doctors endpoints to manage doctors")
    new_password = generate_temp_password()
    user.hashed_password = hash_password(new_password)
    user.must_change_password = True
    user.password_changed_at = None
    user.session_version += 1
    user.tokens_valid_after = datetime.now(timezone.utc)
    record_audit(
        session,
        current_user=current_user,
        action="RESET_PASSWORD",
        resource_type="user",
        resource_id=user.id,
        new_value={"must_change_password": True, "send_via": payload.send_via},
    )
    await session.commit()

    delivery = await _hand_over(
        send_via=payload.send_via,
        to_phone=user.phone,
        full_name=user.full_name,
        username=user.username,
        password=new_password,
        hospital_name=tenant.hospital_name,
        role=user.role,
        is_new=False,
    )

    return {"detail": "Password reset.", "phone": user.phone, "username": user.username,
            "temporary_password": new_password, "delivery_status": delivery}


@router.post("/{user_id}/field-device/release", response_model=dict)
async def release_field_device(
    user_id: _uuid.UUID,
    session: AsyncSession = Depends(get_session),
    current_user: dict = Depends(require_role("hospital_admin")),
):
    """A-08: release a field-staff user's registered device so they can sign in on a new one.

    Ends the user's current field sessions. The next successful login registers its device.
    """
    from app.services.field_auth import FIELD_ROLE, release_device

    tenant = (await session.execute(
        select(Tenant).where(Tenant.schema_name == current_user.get("tenant_schema", ""))
    )).scalar_one_or_none()
    if not tenant:
        raise HTTPException(status_code=400, detail="Tenant not found")
    user = (await session.execute(
        select(User).where(User.id == user_id, User.tenant_id == tenant.id)
    )).scalar_one_or_none()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    if user.role != FIELD_ROLE:
        raise HTTPException(status_code=400, detail="Only field-staff users have a registered device")
    actor = None
    try:
        actor = _uuid.UUID(str(current_user.get("sub")))
    except (TypeError, ValueError):
        pass
    released = await release_device(session, user, actor)
    record_audit(
        session,
        current_user=current_user,
        action="RELEASE_FIELD_DEVICE",
        resource_type="user",
        resource_id=user.id,
        new_value={"device_released": released},
    )
    await session.commit()
    return {"detail": "Device released" if released else "No device was registered", "released": released}
