"""HMS-R047 (A-24): a link in a message that opens one appointment, so that the patient can move or cancel it.

Short enough for an SMS: the appointment id, the expiry and a signature made with a key for this purpose and hospital only.
The hospital comes from the address. The link is made when the message is sent and is never stored.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import struct
import uuid
from datetime import datetime, timedelta, timezone

from app.core.config import settings

_PURPOSE = b"hms-appointment-link-v1:"
AFTER_SLOT = timedelta(days=1)
LINK_VARIABLE = "appointment_link"


class AppointmentLinkError(ValueError):
    """The link is wrong, expired, or cannot be made."""


def _sign(schema: str, body: bytes, purpose: bytes) -> bytes:
    return hmac.new(settings.SECRET_KEY.encode(), purpose + schema.encode() + b":" + body, hashlib.sha256).digest()[:16]


def make_token(schema: str, record_id: uuid.UUID, expires_at: datetime, purpose: bytes = _PURPOSE) -> str:
    """A token made for one purpose does not open another (HMS-R049 uses it for feedback)."""
    body = record_id.bytes + struct.pack(">I", int(expires_at.timestamp()))
    return base64.urlsafe_b64encode(body + _sign(schema, body, purpose)).decode()


def read_token(schema: str, token: str, purpose: bytes = _PURPOSE) -> uuid.UUID:
    try:
        raw = base64.b64decode(token.encode(), altchars=b"-_", validate=True)
    except (ValueError, UnicodeError):
        raise AppointmentLinkError("The link is not valid") from None
    if len(raw) != 36 or not hmac.compare_digest(raw[20:], _sign(schema, raw[:20], purpose)):
        raise AppointmentLinkError("The link is not valid")
    if struct.unpack(">I", raw[16:20])[0] < datetime.now(timezone.utc).timestamp():
        raise AppointmentLinkError("The link has expired")
    return uuid.UUID(bytes=raw[:16])


def link_url(schema: str, slug: str | None, appointment_id: uuid.UUID, slot_time: datetime) -> str:
    base = (settings.PUBLIC_BASE_URL or "").strip().rstrip("/")
    if not base or not slug:
        raise AppointmentLinkError("PUBLIC_BASE_URL or the hospital's public address is not set; cannot make appointment links")
    return f"{base}/book/{slug}/appointment/{make_token(schema, appointment_id, slot_time + AFTER_SLOT)}"
