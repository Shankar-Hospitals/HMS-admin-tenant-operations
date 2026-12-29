"""HMS-R069: one login, several roles.

A user has a main role (``users.role``) and may have further ones (``users.extra_roles``), set by the hospital admin.
``get_current_user`` puts the roles the user holds right now in the payload; ``role`` in it is the role the request is
made with. It starts as the main role and changes only to another held role, when that one is what allows the request,
so records and the audit log name the role that allowed the action.

For a user with one role every function here gives the same answer as comparing that role.

* A rule that *gives* something ("only an admin may reopen a shift"): ``acts_as``.
* A rule that *limits* a role ("a nurse sees their own departments"): ``confined_to``. It does not hold back a user whose
  other role may use the same endpoint without the limit.
* A two-person rule never looks at roles: it compares the user ids.
"""
from sqlalchemy import String, cast, or_

# The roles that may be combined. Not the doctor: the limits on a doctor (their own patients, HMS-R003) would clash with
# a second role on nearly every clinical screen. Never the platform operator or the field and patient apps.
COMBINABLE_ROLES = frozenset({"receptionist", "nurse", "billing_officer", "hospital_admin", "lab_technician", "pharmacist",
                              "store_manager", "operations_manager"})

HELD, ALLOWED = "held_roles", "allowed_roles"   # keys in the current_user payload, never read from the token


def valid_extras(role: str | None, extras) -> list[str]:
    """The further roles that count next to this main role."""
    if role not in COMBINABLE_ROLES or not isinstance(extras, (list, tuple)):
        return []
    return [r for r in dict.fromkeys(extras) if r in COMBINABLE_ROLES and r != role]


def held(current_user: dict) -> list[str]:
    """Every role the user holds, the main role first."""
    return current_user.get(HELD) or [current_user.get("role")]


def holds(current_user: dict, *roles: str) -> bool:
    return any(role in roles for role in held(current_user))


def acts_as(current_user: dict, *roles: str) -> bool:
    """True when the user holds one of ``roles``; the request is then made with it."""
    if current_user.get("role") in roles:
        return True
    role = next((r for r in held(current_user) if r in roles), None)
    if role is None:
        return False
    current_user["role"] = role
    return True


def admit(current_user: dict, *roles: str) -> bool:
    """The endpoint's own check: like ``acts_as``, and remembers which held roles may use the endpoint."""
    allowed = [r for r in held(current_user) if r in roles]
    if not allowed:
        return False
    if HELD in current_user:
        current_user[ALLOWED] = allowed
    current_user["role"] = allowed[0]
    return True


def confined_to(current_user: dict, *roles: str) -> bool:
    """True when every held role that may use this endpoint is one of ``roles``, so their limit applies."""
    free = [r for r in current_user.get(ALLOWED) or held(current_user) if r not in roles]
    if not free:
        return True
    if current_user.get("role") in roles:
        current_user["role"] = free[0]
    return False


def user_holds(user, role: str) -> bool:
    """The same question about a User row, for example a nurse on the roster."""
    return user.role == role or role in valid_extras(user.role, getattr(user, "extra_roles", None))


def user_holds_sql(model, role: str):
    """``user_holds`` as a query condition on the User model."""
    return or_(model.role == role, cast(model.extra_roles, String).contains(f'"{role}"', autoescape=True))
