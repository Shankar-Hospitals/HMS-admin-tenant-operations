"""Signed, expiring links to in-house patient documents (A-05).

A link token is a JWT naming the tenant schema and the ``document_versions`` row,
signed with a key derived from ``SECRET_KEY`` for this purpose only, so it can
never be used as a staff token and a staff token can never open a document.
The public endpoint (``/api/public/v1/documents/{token}``) resolves the tenant
from the verified token only.
"""
from __future__ import annotations

import hashlib
import hmac
import re
import uuid
from datetime import datetime, timedelta, timezone
from typing import Optional

import jwt
from jwt import PyJWTError

from app.core.config import settings

_PURPOSE = b"hms-document-link-v1"
_TYPE = "doc_link"
_ALGORITHM = "HS256"
_SCHEMA = re.compile(r"^[a-z_][a-z0-9_]{0,62}$")


class DocumentLinkError(Exception):
    """The link is invalid, tampered with, expired, or cannot be built."""


def _key() -> str:
    return hmac.new(settings.SECRET_KEY.encode(), _PURPOSE, hashlib.sha256).hexdigest()


def make_document_token(tenant_schema: str, document_id: uuid.UUID, *, ttl: timedelta) -> str:
    if not _SCHEMA.match(tenant_schema) or tenant_schema == "public":
        raise ValueError("invalid tenant schema for a document link")
    now = datetime.now(timezone.utc)
    claims = {"typ": _TYPE, "sch": tenant_schema, "doc": str(document_id),
              "iat": int(now.timestamp()), "exp": int((now + ttl).timestamp())}
    return jwt.encode(claims, _key(), algorithm=_ALGORITHM)


def verify_document_token(token: str) -> tuple[str, uuid.UUID]:
    try:
        claims = jwt.decode(token, _key(), algorithms=[_ALGORITHM])
        if claims.get("typ") != _TYPE:
            raise DocumentLinkError("not a document link")
        schema = str(claims["sch"])
        if not _SCHEMA.match(schema) or schema == "public":
            raise DocumentLinkError("invalid tenant in document link")
        return schema, uuid.UUID(str(claims["doc"]))
    except DocumentLinkError:
        raise
    except (PyJWTError, KeyError, ValueError, TypeError):
        raise DocumentLinkError("invalid or expired document link") from None


def document_link_url(tenant_schema: str, document_id: uuid.UUID, ttl: Optional[timedelta] = None) -> str:
    base = (settings.PUBLIC_BASE_URL or "").strip().rstrip("/")
    if not base:
        raise DocumentLinkError("PUBLIC_BASE_URL is not configured; cannot build patient document links")
    token = make_document_token(tenant_schema, document_id,
                                ttl=ttl or timedelta(hours=settings.DOCUMENT_LINK_TTL_HOURS))
    return f"{base}/api/public/v1/documents/{token}"
