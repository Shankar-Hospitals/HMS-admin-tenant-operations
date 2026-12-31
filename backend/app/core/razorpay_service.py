"""
Razorpay integration helpers.

create_razorpay_order  — creates an order via Razorpay REST API
verify_webhook_signature — validates the X-Razorpay-Signature header
"""

import hashlib
import hmac
import logging

logger = logging.getLogger(__name__)

TIMEOUT_SECONDS = 20


def create_razorpay_order(
    *,
    amount_rupees: float,
    receipt: str,
    key_id: str | None = None,
    key_secret: str | None = None,
    notes: dict | None = None,
) -> dict | None:
    """
    Create a Razorpay order.

    Returns the full order dict on success (notably order["id"] and order["amount"]).
    Returns None if Razorpay is not configured or on any error.
    All errors are logged and swallowed — callers must handle None gracefully.
    """
    if not (key_id and key_secret):
        logger.warning("Razorpay not configured — skipping order creation.")
        return None
    try:
        import razorpay  # lazy — package optional

        client = razorpay.Client(auth=(key_id, key_secret))
        amount_paise = int(round(amount_rupees * 100))  # Razorpay amounts are in paise
        order = client.order.create({
            "amount": amount_paise,
            "currency": "INR",
            "receipt": receipt[:40],    # Razorpay caps receipt at 40 chars
            "payment_capture": True,    # auto-capture on successful payment
            "notes": notes or {},
        }, timeout=TIMEOUT_SECONDS)
        logger.info("Razorpay order created: %s for ₹%.2f", order["id"], amount_rupees)
        return order
    except Exception:
        logger.exception("Failed to create Razorpay order")
        return None


def fetch_order_payments(*, order_id: str, key_id: str | None = None, key_secret: str | None = None) -> dict | None:
    """
    Fetch the captured/authorized payments for a Razorpay order via the Razorpay API.

    Returns the first successful payment entity dict, or None if not found / not configured.
    Used as a fallback when the webhook was missed (ngrok down, URL stale, etc.).
    """
    if not (key_id and key_secret):
        return None

    try:
        import razorpay

        client = razorpay.Client(auth=(key_id, key_secret))
        response = client.order.payments(order_id)
        for item in response.get("items", []):
            if item.get("status") in ("captured", "authorized"):
                return item
        return None
    except Exception:
        logger.exception("Failed to fetch Razorpay order payments for %s", order_id)
        return None


def verify_webhook_signature(body: bytes, signature: str | None, webhook_secret: str | None) -> bool:
    """
    Verify the X-Razorpay-Signature HMAC-SHA256 header.

    Returns True if the signature is valid.
    The tenant-resolved webhook secret and signature are mandatory.
    """
    if not webhook_secret or not signature:
        return False

    expected = hmac.new(webhook_secret.encode(), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature)


def check_keys(*, key_id: str, key_secret: str) -> str | None:
    """HMS-R044: a read that changes nothing. ``None`` when Razorpay accepts the keys, else what to tell the admin."""
    import razorpay
    import requests

    try:
        razorpay.Client(auth=(key_id, key_secret)).order.all({"count": 1}, timeout=TIMEOUT_SECONDS)
        return None
    except requests.exceptions.RequestException:
        return "Razorpay could not be reached. Try again"
    except razorpay.errors.BadRequestError:
        return "Razorpay did not accept these keys"
    except Exception:
        return "Razorpay answered with an error. Try again"


class RefundRefused(Exception):
    """Razorpay said no; sending the same refund again will not help by itself."""


def send_refund(*, payment_id: str, amount_paise: int, refund_ref: str, attempt: str, key_id: str, key_secret: str) -> str:
    """Return ``amount_paise`` of a payment to the patient; gives Razorpay's refund id.

    Safe to repeat. The receipt starts with ``refund_ref`` (our refund's id, 32 characters), and a refund of ours that Razorpay
    already has, although its answer was lost, is looked up before anything is sent. ``attempt`` (up to 7 characters) changes
    only when a person sends a failed refund again; within one, Razorpay's idempotency key guards two calls at once.
    Raises ``RefundRefused``, or lets network and server errors through for the caller to retry.
    """
    import razorpay

    client = razorpay.Client(auth=(key_id, key_secret))
    receipt = f"{refund_ref}-{attempt}"

    def already_made() -> dict | None:
        refunds = client.payment.fetch_multiple_refund(payment_id, {"count": 100}, timeout=TIMEOUT_SECONDS).get("items", [])
        return next((r for r in refunds if str(r.get("receipt") or "").startswith(refund_ref) and r.get("status") != "failed"), None)

    try:
        made = already_made() or client.payment.refund(
            payment_id, {"amount": amount_paise, "speed": "normal", "receipt": receipt},
            headers={"X-Refund-Idempotency": receipt}, timeout=TIMEOUT_SECONDS)
    except razorpay.errors.BadRequestError as exc:
        if "progress" in str(exc).lower():
            raise RuntimeError("The refund is still being handled by Razorpay") from exc
        raise RefundRefused(str(exc)[:200] or "Refused by Razorpay") from exc
    if made.get("status") == "failed":
        raise RefundRefused("Razorpay could not return the money")
    return str(made["id"])
