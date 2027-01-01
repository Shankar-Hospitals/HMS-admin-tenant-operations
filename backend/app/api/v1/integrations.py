from __future__ import annotations

import hmac
import json
from urllib.parse import parse_qsl
import logging
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.dependencies import require_role
from app.core.rate_limit import client_ip, hit_rate_limit
from app.core.razorpay_service import verify_webhook_signature
from app.db.engine import AsyncSessionLocal, get_session, tenant_schema_var
from app.integrations.providers import public_provider_catalogue
from app.models.public.tenant_integration import TenantProviderAuditEvent, TenantProviderConnection, TenantProviderCredentialVersion, TenantProviderWebhookRoute
from app.models.public.user import Tenant
from app.models.tenant.invoice import Invoice, Payment
from app.services import prepayments
from app.services.invoice_payments import apply_payment
from app.integrations.twilio import twilio_signature
from app.services.notification_webhooks import apply_msg91_reports, apply_status_report, apply_twilio_reply
from app.worker.outbox_consumer import quoted_schema
from app.services.payment_refunds import refund_failed_later
from app.services.razorpay_keys import ACCOUNT_OF_PROVIDER, HOSPITAL
from app.services.tenant_integration_service import (
    get_msg91_webhook_secret,
    get_twilio_auth_token,
    create_connection,
    clear_communication_route,
    disable_connection,
    enable_connection,
    get_audit_history,
    get_razorpay_credentials,
    list_communication_routes,
    list_connections,
    rotate_secret,
    set_communication_route,
    submit_secret,
    test_connection,
    update_connection,
)

router = APIRouter()
webhook_router = APIRouter()
logger = logging.getLogger(__name__)


class IntegrationCreateRequest(BaseModel):
    provider_code: str
    environment: str = Field(default="TEST")
    capability: str
    connection_name: str | None = Field(default=None, max_length=128)
    public_configuration: dict[str, str] = Field(default_factory=dict)
    secrets: dict[str, str] = Field(default_factory=dict)


class IntegrationUpdateRequest(BaseModel):
    environment: str | None = None
    status: str | None = None
    connection_name: str | None = None
    public_configuration: dict[str, str] | None = None


class SecretSubmitRequest(BaseModel):
    environment: str = Field(default="TEST")
    credential_type: str
    secret: str | None = Field(default=None, exclude=True)
    credential_version: int | None = None


class CommunicationRouteRequest(BaseModel):
    provider: str
    environment: str = Field(default="TEST")


@router.get("/providers")
async def list_supported_providers(
    session: AsyncSession = Depends(get_session),
    current_user: dict = Depends(require_role("hospital_admin")),
):
    return {"providers": public_provider_catalogue()}


@router.get("/connections")
async def list_integration_connections(
    session: AsyncSession = Depends(get_session),
    current_user: dict = Depends(require_role("hospital_admin")),
):
    tenant_id = uuid.UUID(str(current_user["tenant_id"]))
    return await list_connections(session=session, tenant_id=tenant_id)


@router.get("/communication-routes")
async def get_communication_routes(
    session: AsyncSession = Depends(get_session),
    current_user: dict = Depends(require_role("hospital_admin")),
):
    tenant_id = uuid.UUID(str(current_user["tenant_id"]))
    return {"routes": await list_communication_routes(session=session, tenant_id=tenant_id)}


@router.put("/communication-routes/{channel}")
async def update_communication_route(
    channel: str,
    payload: CommunicationRouteRequest,
    session: AsyncSession = Depends(get_session),
    current_user: dict = Depends(require_role("hospital_admin")),
):
    tenant_id = uuid.UUID(str(current_user["tenant_id"]))
    try:
        return await set_communication_route(
            session=session,
            tenant_id=tenant_id,
            channel=channel,
            provider=payload.provider,
            environment=payload.environment,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.delete("/communication-routes/{channel}")
async def remove_communication_route(
    channel: str,
    session: AsyncSession = Depends(get_session),
    current_user: dict = Depends(require_role("hospital_admin")),
):
    tenant_id = uuid.UUID(str(current_user["tenant_id"]))
    try:
        return await clear_communication_route(session=session, tenant_id=tenant_id, channel=channel)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/connections")
async def create_integration_connection(
    payload: IntegrationCreateRequest,
    session: AsyncSession = Depends(get_session),
    current_user: dict = Depends(require_role("hospital_admin")),
):
    tenant_id = uuid.UUID(str(current_user["tenant_id"]))
    try:
        return await create_connection(session=session, tenant_id=tenant_id, provider=payload.provider_code, environment=payload.environment, capability=payload.capability, connection_name=payload.connection_name, public_configuration=payload.public_configuration, secrets=payload.secrets)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.patch("/connections/{provider}")
async def update_integration_connection(
    provider: str,
    payload: IntegrationUpdateRequest,
    session: AsyncSession = Depends(get_session),
    current_user: dict = Depends(require_role("hospital_admin")),
):
    tenant_id = uuid.UUID(str(current_user["tenant_id"]))
    return await update_connection(session=session, tenant_id=tenant_id, provider=provider, environment=payload.environment, status=payload.status, connection_name=payload.connection_name, public_configuration=payload.public_configuration)


@router.post("/connections/{provider}/secret")
async def submit_integration_secret(
    provider: str,
    payload: SecretSubmitRequest,
    session: AsyncSession = Depends(get_session),
    current_user: dict = Depends(require_role("hospital_admin")),
):
    tenant_id = uuid.UUID(str(current_user["tenant_id"]))
    if payload.secret is None and payload.credential_version is None:
        raise HTTPException(status_code=400, detail="Secret or credential_version required")
    return await submit_secret(session=session, tenant_id=tenant_id, provider=provider, environment=payload.environment, credential_type=payload.credential_type, secret=payload.secret, credential_version=payload.credential_version)


@router.post("/connections/{provider}/rotate")
async def rotate_integration_secret(
    provider: str,
    payload: SecretSubmitRequest,
    session: AsyncSession = Depends(get_session),
    current_user: dict = Depends(require_role("hospital_admin")),
):
    tenant_id = uuid.UUID(str(current_user["tenant_id"]))
    if payload.secret is None:
        raise HTTPException(status_code=400, detail="Secret is required for rotation")
    return await rotate_secret(session=session, tenant_id=tenant_id, provider=provider, environment=payload.environment, credential_type=payload.credential_type, secret=payload.secret)


@router.post("/connections/{provider}/test")
async def test_integration_connection(
    provider: str,
    payload: SecretSubmitRequest | None = None,
    session: AsyncSession = Depends(get_session),
    current_user: dict = Depends(require_role("hospital_admin")),
):
    tenant_id = uuid.UUID(str(current_user["tenant_id"]))
    return await test_connection(session=session, tenant_id=tenant_id, provider=provider, environment=(payload.environment if payload else "TEST"), credential_type=(payload.credential_type if payload else "default"), secret=(payload.secret if payload else None))


@router.post("/connections/{provider}/enable")
async def enable_integration_connection(
    provider: str,
    environment: str | None = None,
    session: AsyncSession = Depends(get_session),
    current_user: dict = Depends(require_role("hospital_admin")),
):
    tenant_id = uuid.UUID(str(current_user["tenant_id"]))
    try:
        return await enable_connection(session=session, tenant_id=tenant_id, provider=provider, environment=environment)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/connections/{provider}/disable")
async def disable_integration_connection(
    provider: str,
    environment: str | None = None,
    session: AsyncSession = Depends(get_session),
    current_user: dict = Depends(require_role("hospital_admin")),
):
    tenant_id = uuid.UUID(str(current_user["tenant_id"]))
    try:
        return await disable_connection(session=session, tenant_id=tenant_id, provider=provider, environment=environment)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/audit")
async def get_integration_audit_history(
    session: AsyncSession = Depends(get_session),
    current_user: dict = Depends(require_role("hospital_admin")),
):
    tenant_id = uuid.UUID(str(current_user["tenant_id"]))
    return await get_audit_history(session=session, tenant_id=tenant_id)


@webhook_router.post("/webhooks/razorpay/{integration_endpoint_id}")
async def razorpay_webhook(integration_endpoint_id: str, request: Request):
    body = await request.body()
    signature = request.headers.get("X-Razorpay-Signature")
    async with AsyncSessionLocal() as public_session:
        route = await public_session.scalar(
            select(TenantProviderWebhookRoute).join(
                TenantProviderConnection, TenantProviderWebhookRoute.connection_id == TenantProviderConnection.id
            ).where(
                TenantProviderConnection.endpoint_id == integration_endpoint_id,
                TenantProviderWebhookRoute.provider.in_(ACCOUNT_OF_PROVIDER),
                TenantProviderWebhookRoute.is_active.is_(True),
                TenantProviderConnection.status == "LIVE",
            )
        )
        if route is None:
            raise HTTPException(status_code=404, detail="Integration endpoint not found")
        connection = await public_session.get(TenantProviderConnection, route.connection_id)
        try:
            _, secrets, _ = await get_razorpay_credentials(
                session=public_session, tenant_id=route.tenant_id, environment=route.environment, provider=route.provider
            )
        except (KeyError, ValueError):
            raise HTTPException(status_code=400, detail="Webhook integration is not configured") from None
        if not verify_webhook_signature(body, signature, secrets.get("webhook_secret")):
            raise HTTPException(status_code=400, detail="Invalid webhook signature")
        try:
            event_data = json.loads(body)
        except json.JSONDecodeError:
            raise HTTPException(status_code=400, detail="Invalid JSON") from None
        payment = event_data.get("payload", {}).get("payment", {}).get("entity", {})
        order = event_data.get("payload", {}).get("order", {}).get("entity", {})
        order_id = payment.get("order_id") or order.get("id")
        payment_id = payment.get("id")
        event_name = event_data.get("event")
        if event_name not in {"payment.captured", "payment.authorized", "refund.failed"}:
            return {"status": "ignored"}
        if event_name != "refund.failed" and (not order_id or not payment_id):
            raise HTTPException(status_code=400, detail="Webhook payment identity is missing")
        tenant = await public_session.get(Tenant, route.tenant_id)
        if tenant is None or not tenant.is_active:
            raise HTTPException(status_code=400, detail="Webhook tenant is inactive")
        await public_session.commit()

    token = tenant_schema_var.set(tenant.schema_name)
    try:
        async with AsyncSessionLocal() as tenant_session:
            await tenant_session.execute(text(f'SET search_path TO "{tenant.schema_name}", public'))
            account = ACCOUNT_OF_PROVIDER[route.provider]       # HMS-R044
            if event_name == "refund.failed":
                refund = event_data.get("payload", {}).get("refund", {}).get("entity", {})
                changed = (await refund_failed_later(tenant_session, account, refund)
                           or await prepayments.return_failed_later(tenant_session, account, refund))
                await tenant_session.commit()
                return {"status": "processed" if changed else "ignored"}
            invoice = await tenant_session.scalar(select(Invoice).where(Invoice.razorpay_order_id == order_id).with_for_update())
            if invoice is None and await tenant_session.scalar(select(Payment.id).where(Payment.transaction_reference == payment_id)):
                return {"status": "idempotent"}     # the bill has a newer order by now
            if invoice is None:                         # HMS-R047: paid while booking, there is no bill yet
                known = await prepayments.from_webhook(tenant_session, tenant.schema_name, account, order_id, payment)
                if known is not None:
                    return {"status": known}
            if invoice is None or (invoice.payment_account or HOSPITAL) != account:
                raise HTTPException(status_code=400, detail="Webhook order is not linked to an invoice")
            if invoice.razorpay_payment_id == payment_id:
                return {"status": "idempotent"}
            if invoice.status in {"cancelled", "refunded"}:
                raise HTTPException(status_code=409, detail="Invoice cannot accept webhook payment")
            if invoice.status == "paid":
                raise HTTPException(status_code=409, detail="Invoice was already paid by a different payment")
            if payment.get("order_id") and payment["order_id"] != invoice.razorpay_order_id:
                raise HTTPException(status_code=400, detail="Webhook order does not match invoice")
            # A-14: a visit bill can gain charges after its order was created, so the payment may be less than
            # the total; it must be positive and no more than the balance (Razorpay fixes the order amount).
            amount_paise = payment.get("amount")
            if not isinstance(amount_paise, int) or amount_paise <= 0 or amount_paise > int(invoice.balance * 100):
                raise HTTPException(status_code=400, detail="Webhook payment amount does not match invoice")
            if payment.get("currency") != "INR":
                raise HTTPException(status_code=400, detail="Webhook payment currency does not match invoice")
            expected_status = "captured" if event_name == "payment.captured" else "authorized"
            if payment.get("status") != expected_status:
                raise HTTPException(status_code=400, detail="Webhook payment status does not match event")
            notes = (order.get("notes") or payment.get("notes") or {})
            if notes.get("invoice_id") and str(notes["invoice_id"]) != str(invoice.id):
                raise HTTPException(status_code=400, detail="Webhook invoice identity does not match")
            recorded = await apply_payment(
                tenant_session, invoice, amount=Decimal(amount_paise) / 100,
                payment_method=str(payment.get("method") or "razorpay"), transaction_reference=payment_id,
                gateway="razorpay",
            )
            if recorded is None:
                return {"status": "idempotent"}
            invoice.razorpay_payment_id = payment_id
            # The patient has paid: the payment is kept even when the stock cannot be taken just now. The pharmacy
            # then finishes the order with "verify payment", which shows the reason.
            await tenant_session.commit()
            invoice_id = invoice.id
            from app.api.v1.billing import _authorize_linked_pharmacy_dispense
            try:
                await _authorize_linked_pharmacy_dispense(invoice, tenant_session)
            except HTTPException as exc:
                await tenant_session.rollback()
                logger.warning("Paid pharmacy order not dispensed: invoice=%s reason=%s", invoice_id, exc.detail)
            tenant_session.add(TenantProviderAuditEvent(tenant_id=route.tenant_id, provider=route.provider, capability=connection.capability, environment=connection.environment, event_type="webhook_payment_processed", result="SUCCESS", event_metadata={"order_id": str(order_id), "payment_id": str(payment_id), "event": str(event_data.get("event"))}))
            await tenant_session.commit()
            logger.info("Processed Razorpay webhook endpoint=%s event=%s", integration_endpoint_id, event_data.get("event"))
            return {"status": "processed"}
    finally:
        tenant_schema_var.reset(token)


@dataclass(frozen=True)
class MSG91WebhookTarget:
    tenant_schema: str
    webhook_secret: str | None


async def _resolve_msg91_webhook(integration_endpoint_id: str) -> MSG91WebhookTarget | None:
    """Tenant and shared secret for an MSG91 webhook endpoint, from the route only."""
    async with AsyncSessionLocal() as public_session:
        await public_session.execute(text("SET search_path TO public"))
        route = await public_session.scalar(
            select(TenantProviderWebhookRoute).join(
                TenantProviderConnection, TenantProviderWebhookRoute.connection_id == TenantProviderConnection.id
            ).where(
                TenantProviderConnection.endpoint_id == integration_endpoint_id,
                TenantProviderWebhookRoute.provider == "msg91",
                TenantProviderWebhookRoute.is_active.is_(True),
                TenantProviderConnection.status.in_(("TEST", "LIVE")),
            )
        )
        if route is None:
            return None
        tenant = await public_session.get(Tenant, route.tenant_id)
        if tenant is None or not tenant.is_active:
            return None
        connection = await public_session.get(TenantProviderConnection, route.connection_id)
        secret = await get_msg91_webhook_secret(session=public_session, connection=connection)
        return MSG91WebhookTarget(tenant_schema=tenant.schema_name, webhook_secret=secret)


async def _apply_msg91_webhook(tenant_schema: str, items: list) -> int:
    token = tenant_schema_var.set(tenant_schema)
    try:
        async with AsyncSessionLocal() as tenant_session:
            await tenant_session.execute(text(f"SET search_path TO {quoted_schema(tenant_schema)}, public"))
            applied = await apply_msg91_reports(tenant_session, items)
            await tenant_session.commit()
            return applied
    finally:
        tenant_schema_var.reset(token)


@webhook_router.post("/webhooks/msg91/{integration_endpoint_id}")
async def msg91_webhook(integration_endpoint_id: str, request: Request):
    """MSG91 delivery reports and WhatsApp replies (A-05).

    The tenant comes from the endpoint ID in the URL; the request must carry the
    connection's webhook secret in ``X-HMS-Webhook-Secret``.
    """
    # A-10a: per-IP limit before any lookup (fails open: MSG91 reports must not be lost to a Redis outage).
    if not await hit_rate_limit("msg91_webhook", client_ip(request),
                                limit=settings.MSG91_WEBHOOK_RATE_LIMIT_PER_MINUTE, window_seconds=60,
                                fail_open=True):
        raise HTTPException(status_code=429, detail="Too many requests")
    target = await _resolve_msg91_webhook(integration_endpoint_id)
    if target is None:
        raise HTTPException(status_code=404, detail="Integration endpoint not found")
    provided = request.headers.get("X-HMS-Webhook-Secret", "")
    if not target.webhook_secret or not provided or not hmac.compare_digest(
        provided.encode(), target.webhook_secret.encode()
    ):
        raise HTTPException(status_code=401, detail="Invalid webhook secret")
    try:
        body = json.loads(await request.body())
    except (json.JSONDecodeError, UnicodeDecodeError):
        raise HTTPException(status_code=400, detail="Invalid JSON") from None
    items = body if isinstance(body, list) else [body]
    processed = await _apply_msg91_webhook(target.tenant_schema, [i for i in items if isinstance(i, dict)])
    return {"status": "ok", "processed": processed}


@dataclass(frozen=True)
class TwilioWebhookTarget:
    tenant_schema: str
    auth_token: str | None


async def _resolve_twilio_webhook(integration_endpoint_id: str) -> TwilioWebhookTarget | None:
    """Tenant and auth token for a Twilio status-callback endpoint, from the route only (A-05b)."""
    async with AsyncSessionLocal() as public_session:
        await public_session.execute(text("SET search_path TO public"))
        route = await public_session.scalar(
            select(TenantProviderWebhookRoute).join(
                TenantProviderConnection, TenantProviderWebhookRoute.connection_id == TenantProviderConnection.id
            ).where(
                TenantProviderConnection.endpoint_id == integration_endpoint_id,
                TenantProviderWebhookRoute.provider == "twilio",
                TenantProviderWebhookRoute.is_active.is_(True),
                TenantProviderConnection.status.in_(("TEST", "LIVE")),
            )
        )
        if route is None:
            return None
        tenant = await public_session.get(Tenant, route.tenant_id)
        if tenant is None or not tenant.is_active:
            return None
        connection = await public_session.get(TenantProviderConnection, route.connection_id)
        token = await get_twilio_auth_token(session=public_session, connection=connection)
        return TwilioWebhookTarget(tenant_schema=tenant.schema_name, auth_token=token)


async def _apply_status_report(tenant_schema: str, message_id: str, status_value: str) -> bool:
    token = tenant_schema_var.set(tenant_schema)
    try:
        async with AsyncSessionLocal() as tenant_session:
            await tenant_session.execute(text(f"SET search_path TO {quoted_schema(tenant_schema)}, public"))
            changed = await apply_status_report(tenant_session, message_id, status_value)
            await tenant_session.commit()
            return changed
    finally:
        tenant_schema_var.reset(token)


async def _apply_twilio_reply(tenant_schema: str, original_message_id: str, code: str) -> bool:
    token = tenant_schema_var.set(tenant_schema)
    try:
        async with AsyncSessionLocal() as tenant_session:
            await tenant_session.execute(text(f"SET search_path TO {quoted_schema(tenant_schema)}, public"))
            changed = await apply_twilio_reply(tenant_session, original_message_id, code)
            await tenant_session.commit()
            return changed
    finally:
        tenant_schema_var.reset(token)


@webhook_router.post("/webhooks/twilio/{integration_endpoint_id}")
async def twilio_webhook(integration_endpoint_id: str, request: Request):
    """Twilio message status callbacks (A-05b) and WhatsApp button replies (A-12).

    The tenant comes from the endpoint ID in the URL; ``X-Twilio-Signature`` must match the connection's auth
    token over the public URL (``PUBLIC_BASE_URL`` + path) and the form fields. Bodies contain phone numbers and
    are never logged.
    """
    if not await hit_rate_limit("twilio_webhook", client_ip(request),
                                limit=settings.MSG91_WEBHOOK_RATE_LIMIT_PER_MINUTE, window_seconds=60,
                                fail_open=True):
        raise HTTPException(status_code=429, detail="Too many requests")
    target = await _resolve_twilio_webhook(integration_endpoint_id)
    if target is None:
        raise HTTPException(status_code=404, detail="Integration endpoint not found")
    body = (await request.body()).decode("utf-8", errors="replace")
    params = dict(parse_qsl(body, keep_blank_values=True))
    if settings.PUBLIC_BASE_URL:
        url = settings.PUBLIC_BASE_URL.rstrip("/") + request.url.path
        if request.url.query:
            url += "?" + request.url.query
    else:
        url = str(request.url)
    provided = request.headers.get("X-Twilio-Signature", "")
    if not target.auth_token or not provided or not hmac.compare_digest(
        provided.encode(), twilio_signature(target.auth_token, url, params).encode()
    ):
        raise HTTPException(status_code=403, detail="Invalid signature")
    changed = False
    if params.get("ButtonPayload") and params.get("OriginalRepliedMessageSid"):     # A-12: button reply
        changed = await _apply_twilio_reply(target.tenant_schema, params["OriginalRepliedMessageSid"],
                                            params["ButtonPayload"])
    else:
        message_id, status_value = params.get("MessageSid", ""), params.get("MessageStatus", "")
        if message_id and status_value:
            changed = await _apply_status_report(target.tenant_schema, message_id, status_value)
    return {"status": "ok", "processed": int(bool(changed))}
