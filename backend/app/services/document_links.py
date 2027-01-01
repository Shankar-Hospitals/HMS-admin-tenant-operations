"""Signed, expiring links to in-house patient documents (A-05).

A link token names the tenant schema and the ``document_versions`` row, signed
for this purpose only, so it can never be used as a staff token and a staff token
can never open a document. It is short (HMS-R049): India's SMS rules allow about
120 characters for a link. The longer JWT links sent before that open until they
expire.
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
from app.services.appointment_links import AppointmentLinkError, make_token, read_token

_PURPOSE = b"hms-document-link-v1"
_SHORT_PURPOSE = b"hms-document-link-v2:"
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
    return f"{tenant_schema}.{make_token(tenant_schema, document_id, datetime.now(timezone.utc) + ttl, _SHORT_PURPOSE)}"


def verify_document_token(token: str) -> tuple[str, uuid.UUID]:
    if token.count(".") == 1:
        schema, signed = token.split(".")
        if not _SCHEMA.match(schema) or schema == "public":
            raise DocumentLinkError("invalid tenant in document link")
        try:
            return schema, read_token(schema, signed, _SHORT_PURPOSE)
        except AppointmentLinkError:
            raise DocumentLinkError("invalid or expired document link") from None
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
