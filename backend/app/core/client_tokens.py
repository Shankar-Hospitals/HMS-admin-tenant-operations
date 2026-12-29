"""Patient and field-staff tokens (A-08).

Staff tokens are signed with ``SECRET_KEY`` (``app.core.security``). Patient and
field-staff tokens are signed with keys derived from ``SECRET_KEY`` for that audience
only, so:

* a patient or field token can never be decoded as a staff token (``/api/v1`` and the
  staff refresh endpoint reject it even without the middleware check), and
* a staff token can never be decoded as a patient or field token.

``classify_token`` tells the middleware which kind a bearer token is so it can reject
the wrong kind on each route group with a clear 403.
"""
from __future__ import annotations

import hashlib
import hmac
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Literal, Optional

import jwt
from jwt import PyJWTError

from app.core.config import settings
from app.core.security import decode_token

PATIENT = "patient"
FIELD = "field"
STAFF = "staff"
Audience = Literal["patient", "field"]
_PURPOSE = {PATIENT: b"hms-patient-token-v1", FIELD: b"hms-field-token-v1"}


class ClientTokenError(ValueError):
    """Invalid, expired or wrong-audience token."""


def _key(audience: Audience) -> str:
    return hmac.new(settings.SECRET_KEY.encode(), _PURPOSE[audience], hashlib.sha256).hexdigest()


def encode_client_token(audience: Audience, subject: str, token_type: str, ttl: timedelta,
                        claims: Optional[dict[str, Any]] = None) -> tuple[str, str]:
    """Return ``(token, jti)``. ``token_type`` is ``access`` or ``refresh``."""
    now = datetime.now(timezone.utc)
    jti = uuid.uuid4().hex
    payload = {**(claims or {}), "sub": subject, "typ": token_type, "aud_kind": audience, "jti": jti,
               "iat": int(now.timestamp()), "exp": now + ttl}
    return jwt.encode(payload, _key(audience), algorithm=settings.ALGORITHM), jti


def decode_client_token(audience: Audience, token: str, token_type: str) -> dict[str, Any]:
    try:
        payload = jwt.decode(token, _key(audience), algorithms=[settings.ALGORITHM])
    except PyJWTError:
        raise ClientTokenError("invalid token") from None
    if payload.get("aud_kind") != audience or payload.get("typ") != token_type:
        raise ClientTokenError("wrong token type")
    return payload


def classify_token(token: str) -> Optional[tuple[str, dict[str, Any]]]:
    """``(kind, payload)`` for a valid staff, patient or field token; None if none of them verifies."""
    try:
        return STAFF, decode_token(token)
    except PyJWTError:
        pass
    for audience in (PATIENT, FIELD):
        try:
            payload = jwt.decode(token, _key(audience), algorithms=[settings.ALGORITHM])
        except PyJWTError:
            continue
        if payload.get("aud_kind") == audience:
            return audience, payload
    return None
