"""Per-account staff login lockout (A-45, security finding S-1).

Failed staff logins are counted in Redis per account (the user id, so the email and the
username of one account share a counter). After ``LOGIN_MAX_FAILED_ATTEMPTS`` failures
within ``LOGIN_FAILURE_WINDOW_SECONDS`` the account is locked for ``LOGIN_LOCKOUT_SECONDS``.

Redis is not the durable security boundary here: if it is unreachable, login keeps working
(fail open, logged at WARNING) and the nginx ``hms_auth`` per-IP limit still applies. Keys hold
only the user id, never the typed login id or any password material.
"""
from __future__ import annotations

import logging
import uuid

from app.core.config import settings
from app.core.redis_client import get_redis

logger = logging.getLogger(__name__)

_FAIL_PREFIX = "login:fail:"
_LOCK_PREFIX = "login:lock:"


def _fail_key(user_id: uuid.UUID | str) -> str:
    return f"{_FAIL_PREFIX}{user_id}"


def _lock_key(user_id: uuid.UUID | str) -> str:
    return f"{_LOCK_PREFIX}{user_id}"


async def is_locked(user_id: uuid.UUID | str) -> bool:
    """True while the account is locked. False when Redis is unreachable (fail open)."""
    try:
        return bool(await get_redis().exists(_lock_key(user_id)))
    except Exception:
        logger.warning("login lockout store unavailable; allowing login attempt")
        return False


async def register_failure(user_id: uuid.UUID | str) -> bool:
    """Count one failed login. Returns True when this failure locked the account."""
    try:
        redis = get_redis()
        key = _fail_key(user_id)
        count = await redis.incr(key)
        if count == 1:
            await redis.expire(key, settings.LOGIN_FAILURE_WINDOW_SECONDS)
        if count >= settings.LOGIN_MAX_FAILED_ATTEMPTS:
            await redis.set(_lock_key(user_id), "1", ex=settings.LOGIN_LOCKOUT_SECONDS)
            await redis.delete(key)
            return True
    except Exception:
        logger.warning("login lockout store unavailable; failed attempt not counted")
    return False


async def clear(user_id: uuid.UUID | str) -> None:
    """Forget failures after a successful login."""
    try:
        await get_redis().delete(_fail_key(user_id))
    except Exception:
        logger.warning("login lockout store unavailable; failure counter not cleared")


async def unlock(user_id: uuid.UUID | str) -> bool:
    """Remove a lock and the failure counter. Returns True if the account was locked.

    Raises when Redis is unreachable, so an admin is told the unlock did not happen.
    """
    redis = get_redis()
    removed = await redis.delete(_lock_key(user_id))
    await redis.delete(_fail_key(user_id))
    return bool(removed)
