"""HMS-R026: tokens made before the library change stay valid, and forged ones do not."""
import base64
import hashlib
import hmac
import json
import time

import jwt
import pytest

from app.core.config import settings
from app.core.security import create_access_token, decode_token


def _part(value) -> str:
    raw = value if isinstance(value, bytes) else json.dumps(value, separators=(",", ":")).encode()
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def _token(claims, *, alg="HS256", key=None, signed=True) -> str:
    """The standard form, written out by hand: what python-jose produced for a session that is still open."""
    body = f'{_part({"alg": alg, "typ": "JWT"})}.{_part(claims)}'
    mac = hmac.new((key or settings.SECRET_KEY).encode(), body.encode(), hashlib.sha256).digest() if signed else b""
    return f"{body}.{_part(mac)}"


def _claims(**changes):
    now = int(time.time())
    return {"sub": "7b0c9a52-6f43-4d0e-9d0e-3f1a2b3c4d5e", "iat": now - 60, "exp": now + 600, "type": "refresh",
            "jti": "6c1d", "role": "nurse", "session_version": 0, **changes}


def test_a_session_opened_before_the_change_still_works():
    claims = _claims()
    assert decode_token(_token(claims)) == claims


def test_new_tokens_carry_the_same_claims():
    token = create_access_token("user-1", {"role": "nurse", "tenant_schema": "hosp_a", "session_version": 3})
    claims = decode_token(token)
    assert (claims["sub"], claims["role"], claims["tenant_schema"], claims["session_version"], claims["type"]) == (
        "user-1", "nurse", "hosp_a", 3, "access")
    assert isinstance(token, str) and claims["exp"] - claims["iat"] == settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60


@pytest.mark.parametrize("token", [
    _token(_claims(exp=int(time.time()) - 1)), _token(_claims(), key="another-key"), _token(_claims(), alg="none", signed=False),
    _token(_claims(), alg="HS512"), "not-a-token", "", "a.b.c"],
    ids=["expired", "other key", "unsigned", "other algorithm", "no token", "empty", "broken"])
def test_bad_tokens_are_refused(token):
    with pytest.raises(jwt.PyJWTError):
        decode_token(token)
