"""
Staff credential messages — Twilio provider.

Patient messages do not use this module: they go through MSG91 templates via
``app.services.notifications.send_notification`` (A-05). These helpers use the
synchronous Twilio client, so async routes must call them with
``asyncio.to_thread``. They never raise: they return what happened (HMS-R023),
so the screen can say so and the admin can hand the password over in person.
"""
import logging
from typing import Literal

from app.core.config import settings

logger = logging.getLogger(__name__)

# ``sent`` means the provider accepted the message, not that it reached the phone.
Delivery = Literal["sent", "failed", "not_configured", "no_phone"]


class _NotConfigured(Exception):
    """No SMS or WhatsApp service is set up for staff messages; nothing was sent."""


# ── Twilio helpers ─────────────────────────────────────────────────────────────

def _twilio_send_sms(*, to: str, body: str) -> None:
    """Send a plain SMS via Twilio. Raises on any error — caller must catch."""
    sid = settings.TWILIO_ACCOUNT_SID
    token = settings.TWILIO_AUTH_TOKEN
    from_number = settings.TWILIO_SMS_FROM_NUMBER

    if not (sid and token and from_number):
        raise _NotConfigured("set TWILIO_ACCOUNT_SID, TWILIO_AUTH_TOKEN and TWILIO_SMS_FROM_NUMBER")

    from twilio.rest import Client  # lazy import
    Client(sid, token).messages.create(body=body, from_=from_number, to=to)


def _twilio_send_whatsapp(*, to: str, body: str, media_url: str | None = None) -> None:
    """Send a WhatsApp message via Twilio. Falls back to SMS if no WhatsApp from-number. Raises on error."""
    sid = settings.TWILIO_ACCOUNT_SID
    token = settings.TWILIO_AUTH_TOKEN

    if not (sid and token):
        raise _NotConfigured("set TWILIO_ACCOUNT_SID and TWILIO_AUTH_TOKEN")

    whatsapp_from = settings.TWILIO_WHATSAPP_FROM
    from twilio.rest import Client  # lazy import
    client = Client(sid, token)

    if whatsapp_from:
        kwargs: dict = dict(from_=whatsapp_from, body=body, to=f"whatsapp:{to}")
        if media_url:
            kwargs["media_url"] = [media_url]
        client.messages.create(**kwargs)
    else:
        # Fallback: plain SMS (no media)
        _twilio_send_sms(to=to, body=body)


# ── Phone number normalisation ─────────────────────────────────────────────────

def _mask_phone(phone: str | None) -> str:
    """Last four digits only, for logs (A-05a): never log a full phone number."""
    digits = "".join(ch for ch in (phone or "") if ch.isdigit())
    return f"******{digits[-4:]}" if digits else "<none>"


def _normalise_phone(phone: str) -> str:
    """Return E.164 form for an Indian 10-digit number; leave others intact."""
    p = phone.strip().lstrip("+")
    if p.isdigit() and len(p) == 10:
        p = "91" + p
    return "+" + p


def _deliver(to_phone: str | None, body: str, send_via: str) -> Delivery:
    if not (to_phone or "").strip():
        return "no_phone"
    to = _normalise_phone(to_phone)
    try:
        (_twilio_send_whatsapp if send_via == "whatsapp" else _twilio_send_sms)(to=to, body=body)
    except _NotConfigured as exc:
        logger.warning("Credentials not sent via %s to %s: %s", send_via, _mask_phone(to), exc)
        return "not_configured"
    except Exception as exc:
        # Provider errors can echo the number, so log the error type only.
        logger.error("Failed to send credentials via %s to %s: %s", send_via, _mask_phone(to), type(exc).__name__)
        return "failed"
    logger.info("Credentials accepted for sending via %s to %s", send_via, _mask_phone(to))
    return "sent"


# ── Public API ─────────────────────────────────────────────────────────────────

def send_doctor_credentials(
    *,
    to_phone: str,
    full_name: str,
    username: str,
    password: str,
    hospital_name: str = "your hospital",
    send_via: str = "sms",
) -> Delivery:
    """
    Send credentials to a newly onboarded doctor via SMS or WhatsApp.
    Never raises: returns what happened.
    """
    body = (
        f"Hello Dr. {full_name},\n\n"
        f"Your login credentials for {hospital_name}:\n"
        f"  Username : {username}\n"
        f"  Password : {password}\n\n"
        f"Please change your password after first login.\n"
        f"— Admin Team"
    )
    return _deliver(to_phone, body, send_via)


def send_staff_credentials(
    *,
    to_phone: str,
    full_name: str,
    username: str,
    password: str,
    hospital_name: str = "your hospital",
    role: str = "",
    gender: str = "",
    is_new: bool = True,
    send_via: str = "sms",
) -> Delivery:
    """
    Send credentials to a staff member via SMS or WhatsApp.
    Uses Dr. for doctors, Ms. for female staff, Mr. for male staff.
    Never raises: returns what happened.
    """
    if role == "doctor":
        salutation = "Dr."
    elif gender.lower() == "female":
        salutation = "Ms."
    else:
        salutation = "Mr."
    action = "created" if is_new else "reset"
    body = (
        f"Hello {salutation} {full_name},\n\n"
        f"Your login credentials for {hospital_name} have been {action}:\n"
        f"  Username : {username}\n"
        f"  Password : {password}\n\n"
        f"Please change your password after logging in.\n"
        f"— Admin Team"
    )
    return _deliver(to_phone, body, send_via)
