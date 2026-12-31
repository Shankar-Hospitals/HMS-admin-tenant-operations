from __future__ import annotations

import asyncio
import json
import uuid
from datetime import datetime, timezone
from typing import Any

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.secret_store import SecretStore, get_secret_store
from app.integrations.msg91 import MSG91Provider
from app.integrations.providers import PROVIDER_CONFIGS, get_provider_adapter, get_provider_config, validate_provider_configuration
from app.models.public.tenant_integration import (
    TenantProviderAuditEvent,
    TenantProviderConnection,
    TenantProviderCredentialVersion,
    TenantProviderWebhookRoute,
    TenantCommunicationRoute,
)


async def _audit_event(*, session: AsyncSession, tenant_id: uuid.UUID, provider: str, capability: str, environment: str, event_type: str, result: str, metadata: dict[str, Any] | None = None) -> None:
    event = TenantProviderAuditEvent(
        tenant_id=tenant_id,
        provider=provider.lower(),
        capability=capability,
        environment=environment.upper(),
        event_type=event_type,
        event_metadata={k: v for k, v in (metadata or {}).items() if v is not None},
        result=result,
        actor_user_id=None,
    )
    session.add(event)


async def list_connections(*, session: AsyncSession, tenant_id: uuid.UUID) -> list[dict[str, Any]]:
    result = await session.execute(
        select(TenantProviderConnection).where(TenantProviderConnection.tenant_id == tenant_id).order_by(TenantProviderConnection.created_at.desc())
    )
    connections = result.scalars().all()
    return [{
        "id": str(item.id),
        "provider": item.provider,
        "capability": item.capability,
        "environment": item.environment,
        "connection_name": item.connection_name,
        "public_configuration": item.public_configuration,
        "status": item.status,
        "credential_version": item.credential_version,
        "endpoint_id": item.endpoint_id,
        "last_error": item.last_error,
        "connection_tested_at": item.connection_tested_at.isoformat() if item.connection_tested_at else None,
        "last_success_at": item.last_success_at.isoformat() if item.last_success_at else None,
    } for item in connections]


async def list_communication_routes(*, session: AsyncSession, tenant_id: uuid.UUID) -> dict[str, dict[str, str] | None]:
    result = await session.execute(
        select(TenantCommunicationRoute).where(TenantCommunicationRoute.tenant_id == tenant_id)
    )
    routes: dict[str, dict[str, str] | None] = {"SMS": None, "WHATSAPP": None}
    for route in result.scalars().all():
        routes[route.channel] = {"provider": route.provider, "environment": route.environment}
    return routes


async def set_communication_route(
    *,
    session: AsyncSession,
    tenant_id: uuid.UUID,
    channel: str,
    provider: str,
    environment: str,
) -> dict[str, str]:
    channel_key = channel.upper()
    environment_key = environment.upper()
    provider_key = provider.lower()
    if channel_key not in {"SMS", "WHATSAPP"}:
        raise ValueError("Unsupported communication channel")

    config = get_provider_config(provider_key, selectable=True)
    validate_provider_configuration(
        provider_code=provider_key,
        capability="communication",
        environment=environment_key,
        public_configuration={field.field_code: "configured" for field in config.public_fields if field.required},
        secrets={field.field_code: "configured" for field in config.secret_fields if field.required},
    )
    if channel_key not in config.supported_channels:
        raise ValueError(f"{provider_key} does not support the {channel_key} channel")

    connection = await session.scalar(
        select(TenantProviderConnection).where(
            TenantProviderConnection.tenant_id == tenant_id,
            TenantProviderConnection.provider == provider_key,
            TenantProviderConnection.capability == "communication",
            TenantProviderConnection.environment == environment_key,
            TenantProviderConnection.status.in_(("TEST", "LIVE")),
        )
    )
    if connection is None:
        raise ValueError("Select an enabled communication provider connection for this tenant")

    credential = await session.scalar(
        select(TenantProviderCredentialVersion).where(
            TenantProviderCredentialVersion.tenant_id == tenant_id,
            TenantProviderCredentialVersion.provider == provider_key,
            TenantProviderCredentialVersion.capability == "communication",
            TenantProviderCredentialVersion.environment == environment_key,
            TenantProviderCredentialVersion.credential_version == connection.credential_version,
        )
    )
    if credential is None:
        raise ValueError("The selected provider connection has no current credentials")
    _check_channel_sender(provider_key, channel_key, getattr(connection, "public_configuration", None) or {})

    route = await session.scalar(
        select(TenantCommunicationRoute).where(
            TenantCommunicationRoute.tenant_id == tenant_id,
            TenantCommunicationRoute.channel == channel_key,
        )
    )
    if route is None:
        route = TenantCommunicationRoute(
            tenant_id=tenant_id,
            channel=channel_key,
            provider=provider_key,
            environment=environment_key,
        )
        session.add(route)
    else:
        route.provider = provider_key
        route.environment = environment_key

    await _audit_event(
        session=session,
        tenant_id=tenant_id,
        provider=provider_key,
        capability="communication",
        environment=environment_key,
        event_type="communication_route_updated",
        result="SUCCESS",
        metadata={"channel": channel_key},
    )
    await session.commit()
    return {"channel": channel_key, "provider": provider_key, "environment": environment_key}


def _check_channel_sender(provider: str, channel: str, public: dict) -> None:
    """A route needs the connection's sender for that channel, so a gap shows when the route is chosen,
    not when the first patient message fails."""
    def has(key: str) -> bool:
        return bool(str(public.get(key, "")).strip())
    if provider == "twilio" and channel == "WHATSAPP" and not has("whatsapp_sender"):
        raise ValueError("Add a WhatsApp Sender Number to this Twilio connection before using it for WhatsApp")
    if provider == "twilio" and channel == "SMS" and not (has("sender_phone_number") or has("messaging_service_sid")):
        raise ValueError("Add an SMS Sender Number or Messaging Service SID to this Twilio connection before using it for SMS")
    if provider == "msg91" and channel == "WHATSAPP" and not has("whatsapp_integrated_number"):
        raise ValueError("Add a WhatsApp Integrated Number to this MSG91 connection before using it for WhatsApp")


async def clear_communication_route(
    *,
    session: AsyncSession,
    tenant_id: uuid.UUID,
    channel: str,
) -> dict[str, str | None]:
    channel_key = channel.upper()
    if channel_key not in {"SMS", "WHATSAPP"}:
        raise ValueError("Unsupported communication channel")
    route = await session.scalar(
        select(TenantCommunicationRoute).where(
            TenantCommunicationRoute.tenant_id == tenant_id,
            TenantCommunicationRoute.channel == channel_key,
        )
    )
    if route is not None:
        await session.delete(route)
        await _audit_event(
            session=session,
            tenant_id=tenant_id,
            provider=route.provider,
            capability="communication",
            environment=route.environment,
            event_type="communication_route_cleared",
            result="SUCCESS",
            metadata={"channel": channel_key},
        )
        await session.commit()
    return {"channel": channel_key, "provider": None, "environment": None}


async def create_connection(*, session: AsyncSession, tenant_id: uuid.UUID, provider: str, environment: str, capability: str | None = None, connection_name: str | None = None, public_configuration: dict[str, str] | None = None, secrets: dict[str, str] | None = None, secret_store: SecretStore | None = None) -> dict[str, Any]:
    provider_key = provider.lower()
    public_configuration = public_configuration or {}
    secrets = secrets or {}
    config = validate_provider_configuration(provider_code=provider_key, capability=capability or "", environment=environment, public_configuration=public_configuration, secrets=secrets)
    capability_name = config.capability
    record = await session.scalar(
        select(TenantProviderConnection).where(
            TenantProviderConnection.tenant_id == tenant_id,
            TenantProviderConnection.provider == provider_key,
            TenantProviderConnection.environment == environment.upper(),
        )
    )
    if record is not None:
        return {"id": str(record.id), "provider": record.provider, "environment": record.environment, "status": record.status}
    record = TenantProviderConnection(
        tenant_id=tenant_id,
        provider=provider_key,
        capability=capability_name,
        environment=environment.upper(),
        status="DISABLED",
        connection_name=connection_name.strip() if connection_name else None,
        public_configuration=public_configuration,
        endpoint_id=f"{provider_key}-{uuid.uuid4().hex[:12]}",
        created_by="system",
        updated_by="system",
    )
    session.add(record)
    await session.flush()
    session.add(TenantProviderWebhookRoute(
        tenant_id=tenant_id,
        provider=provider_key,
        capability=capability_name,
        environment=environment.upper(),
        connection_id=record.id,
    ))
    if secrets:
        ciphertext, nonce, algorithm, key_version = await (secret_store or get_secret_store()).store_secret(
            tenant_id=tenant_id, provider=provider_key, capability=capability_name,
            environment=environment.upper(), credential_version=record.credential_version,
            secret=json.dumps(secrets, sort_keys=True),
        )
        session.add(TenantProviderCredentialVersion(
            tenant_id=tenant_id, provider=provider_key, capability=capability_name,
            environment=environment.upper(), credential_version=record.credential_version,
            secret_ciphertext=ciphertext, secret_nonce=nonce, algorithm=algorithm,
            key_version=key_version, versioned_by="system",
        ))
    await _audit_event(session=session, tenant_id=tenant_id, provider=provider_key, capability=capability_name, environment=environment.upper(), event_type="connection_created", result="SUCCESS", metadata={"endpoint_id": record.endpoint_id})
    await session.commit()
    await session.refresh(record)
    return {
        "id": str(record.id),
        "provider": record.provider,
        "capability": record.capability,
        "environment": record.environment,
        "connection_name": record.connection_name,
        "public_configuration": record.public_configuration,
        "status": record.status,
        "endpoint_id": record.endpoint_id,
    }


async def update_connection(*, session: AsyncSession, tenant_id: uuid.UUID, provider: str, environment: str | None = None, status: str | None = None, connection_name: str | None = None, public_configuration: dict[str, str] | None = None) -> dict[str, Any]:
    stmt = select(TenantProviderConnection).where(
        TenantProviderConnection.tenant_id == tenant_id,
        TenantProviderConnection.provider == provider.lower(),
    )
    if environment:
        stmt = stmt.where(TenantProviderConnection.environment == environment.upper())
    record = (await session.execute(stmt)).scalar_one_or_none()
    if record is None:
        raise ValueError(f"No integration connection found for provider {provider}")
    previous_status = record.status
    if status:
        record.status = status.upper()
        record.updated_by = "system"
    if connection_name is not None:
        record.connection_name = connection_name.strip() or None
    if public_configuration is not None:
        validate_provider_configuration(
            provider_code=record.provider,
            capability=record.capability,
            environment=record.environment,
            public_configuration=public_configuration,
            secrets={field.field_code: "configured" for field in PROVIDER_CONFIGS[record.provider].secret_fields},
        )
        # Keep values of retired fields (no longer on the form) so older connections keep working.
        legacy = PROVIDER_CONFIGS[record.provider].legacy_public_fields
        kept = {key: value for key, value in (record.public_configuration or {}).items()
                if key in legacy and key not in public_configuration}
        record.public_configuration = {**public_configuration, **kept}
    await _audit_event(session=session, tenant_id=tenant_id, provider=record.provider, capability=record.capability, environment=record.environment, event_type="connection_updated", result="SUCCESS", metadata={"previous_status": previous_status, "new_status": record.status})
    await session.commit()
    return {"id": str(record.id), "provider": record.provider, "environment": record.environment, "connection_name": record.connection_name, "status": record.status}


async def submit_secret(*, session: AsyncSession, tenant_id: uuid.UUID, provider: str, environment: str, credential_type: str, secret: str | None, credential_version: int | None, secret_store: SecretStore | None = None) -> dict[str, Any]:
    provider_key = provider.lower()
    config = PROVIDER_CONFIGS.get(provider_key)
    if config is None:
        raise ValueError(f"Unsupported provider: {provider}")
    if secret is None:
        raise ValueError("Secret payload is required")
    version = credential_version or 1
    store = secret_store or get_secret_store()
    ciphertext, nonce, algorithm, key_version = await store.store_secret(
        tenant_id=tenant_id,
        provider=provider_key,
        capability=config.capability,
        environment=environment.upper(),
        credential_version=version,
        secret=secret,
    )
    record = TenantProviderCredentialVersion(
        tenant_id=tenant_id,
        provider=provider_key,
        capability=config.capability,
        environment=environment.upper(),
        credential_version=version,
        secret_ciphertext=ciphertext,
        secret_nonce=nonce,
        key_version=key_version,
        algorithm=algorithm,
        versioned_by="system",
    )
    session.add(record)
    await _audit_event(session=session, tenant_id=tenant_id, provider=provider_key, capability=config.capability, environment=environment.upper(), event_type="secret_updated", result="SUCCESS", metadata={"credential_version": version, "algorithm": algorithm})
    await session.commit()
    return {
        "provider": provider_key,
        "environment": environment.upper(),
        "credential_version": version,
        "algorithm": algorithm,
        "key_version": key_version,
    }


async def rotate_secret(*, session: AsyncSession, tenant_id: uuid.UUID, provider: str, environment: str, credential_type: str, secret: str, secret_store: SecretStore | None = None) -> dict[str, Any]:
    provider_key = provider.lower()
    existing = await session.scalar(select(TenantProviderConnection).where(TenantProviderConnection.tenant_id == tenant_id, TenantProviderConnection.provider == provider_key, TenantProviderConnection.environment == environment.upper()))
    if existing is None:
        raise ValueError(f"No connection found for provider {provider}")
    next_version = (existing.credential_version or 0) + 1
    store = secret_store or get_secret_store()
    secret_payload: str = secret
    if PROVIDER_CONFIGS[provider_key].adapter_key == "razorpay":
        current = await session.scalar(select(TenantProviderCredentialVersion).where(
            TenantProviderCredentialVersion.tenant_id == tenant_id,
            TenantProviderCredentialVersion.provider == provider_key,
            TenantProviderCredentialVersion.capability == existing.capability,
            TenantProviderCredentialVersion.environment == environment.upper(),
            TenantProviderCredentialVersion.credential_version == existing.credential_version,
        ))
        current_values: dict[str, str] = {}
        if current is not None:
            try:
                decrypted = await store.decrypt_secret(
                    tenant_id=tenant_id, provider=provider_key, capability=existing.capability,
                    environment=environment.upper(), credential_version=existing.credential_version,
                    ciphertext=current.secret_ciphertext, nonce=current.secret_nonce,
                )
                parsed = json.loads(decrypted)
                if isinstance(parsed, dict):
                    current_values = {str(key): str(value) for key, value in parsed.items()}
            except (KeyError, TypeError, ValueError, json.JSONDecodeError):
                current_values = {}
        current_values[credential_type] = secret
        secret_payload = json.dumps(current_values, sort_keys=True)
    ciphertext, nonce, algorithm, key_version = await store.store_secret(
        tenant_id=tenant_id,
        provider=provider_key,
        capability=existing.capability,
        environment=environment.upper(),
        credential_version=next_version,
        secret=secret_payload,
    )
    version_record = TenantProviderCredentialVersion(
        tenant_id=tenant_id,
        provider=provider_key,
        capability=existing.capability,
        environment=environment.upper(),
        credential_version=next_version,
        secret_ciphertext=ciphertext,
        secret_nonce=nonce,
        key_version=key_version,
        algorithm=algorithm,
        versioned_by="system",
    )
    session.add(version_record)
    existing.credential_version = next_version
    existing.connection_tested_at = None      # the test was of the old secret (HMS-R044)
    store.invalidate_cache(tenant_id=tenant_id, provider=provider_key, environment=environment.upper())
    await _audit_event(session=session, tenant_id=tenant_id, provider=provider_key, capability=existing.capability, environment=environment.upper(), event_type="secret_rotated", result="SUCCESS", metadata={"previous_version": next_version - 1, "new_version": next_version})
    await session.commit()
    return {"provider": provider_key, "credential_version": next_version, "status": existing.status}


async def get_persisted_secret(*, session: AsyncSession, tenant_id: uuid.UUID, provider: str, capability: str, environment: str, credential_version: int, secret_store: SecretStore | None = None) -> str:
    provider_key = provider.lower()
    environment_key = environment.upper()
    version = await session.scalar(
        select(TenantProviderCredentialVersion).where(
            TenantProviderCredentialVersion.tenant_id == tenant_id,
            TenantProviderCredentialVersion.provider == provider_key,
            TenantProviderCredentialVersion.capability == capability,
            TenantProviderCredentialVersion.environment == environment_key,
            TenantProviderCredentialVersion.credential_version == credential_version,
        )
    )
    if version is None:
        raise KeyError("Credential version does not exist for this tenant integration")
    return await (secret_store or get_secret_store()).decrypt_secret(
        tenant_id=tenant_id,
        provider=provider_key,
        capability=capability,
        environment=environment_key,
        credential_version=credential_version,
        ciphertext=version.secret_ciphertext,
        nonce=version.secret_nonce,
    )


async def get_msg91_sms_provider(
    *,
    session: AsyncSession,
    tenant_id: uuid.UUID,
    http_client: httpx.AsyncClient | None = None,
) -> MSG91Provider:
    """Resolve the authenticated tenant's active SMS route and build its MSG91 adapter."""
    return await get_msg91_provider(session=session, tenant_id=tenant_id, channel="SMS", http_client=http_client)


async def get_msg91_provider(
    *,
    session: AsyncSession,
    tenant_id: uuid.UUID,
    channel: str,
    http_client: httpx.AsyncClient | None = None,
) -> MSG91Provider:
    """Resolve the tenant's active route for ``channel`` (SMS or WHATSAPP) and build its MSG91 adapter."""
    channel = channel.upper()
    route = await session.scalar(
        select(TenantCommunicationRoute).where(
            TenantCommunicationRoute.tenant_id == tenant_id,
            TenantCommunicationRoute.channel == channel,
        )
    )
    if route is None:
        raise ValueError(f"{channel} provider is not configured for this tenant")
    if route.provider != "msg91":
        raise ValueError(f"The tenant {channel} route is not configured for MSG91")

    connection = await session.scalar(
        select(TenantProviderConnection).where(
            TenantProviderConnection.tenant_id == tenant_id,
            TenantProviderConnection.provider == route.provider,
            TenantProviderConnection.capability == "communication",
            TenantProviderConnection.environment == route.environment,
            TenantProviderConnection.status.in_(("TEST", "LIVE")),
        )
    )
    if connection is None:
        raise ValueError("The tenant MSG91 SMS connection is not enabled")

    secret_payload = await get_persisted_secret(
        session=session,
        tenant_id=tenant_id,
        provider="msg91",
        capability="communication",
        environment=connection.environment,
        credential_version=connection.credential_version,
    )
    try:
        secret_values = json.loads(secret_payload)
    except json.JSONDecodeError:
        secret_values = {"auth_key": secret_payload}
    if not isinstance(secret_values, dict):
        raise ValueError("The tenant MSG91 credential record is invalid")
    auth_key = str(secret_values.get("auth_key", "")).strip()
    public_configuration = connection.public_configuration or {}
    # Template ids now come from Message Templates; these retired connection values are only a fallback.
    otp_template_id = str(public_configuration.get("otp_template_id", "")).strip() or None
    sms_template_id = str(public_configuration.get("sms_template_id", "")).strip() or None
    if not auth_key:
        raise ValueError("The tenant MSG91 auth key is not configured")
    whatsapp_number = str(public_configuration.get("whatsapp_integrated_number", "")).strip() or None
    if channel == "WHATSAPP" and not whatsapp_number:
        raise ValueError("The tenant MSG91 WhatsApp integrated number is not configured")

    return get_provider_adapter(
        "msg91",
        auth_key=auth_key,
        otp_template_id=otp_template_id,
        sms_template_id=sms_template_id,
        client=http_client,
        whatsapp_integrated_number=whatsapp_number,
    )


async def get_messaging_provider(
    *,
    session: AsyncSession,
    tenant_id: uuid.UUID,
    channel: str,
    http_client: httpx.AsyncClient | None = None,
):
    """A-05b: the messaging adapter of the vendor the tenant selected for ``channel`` (SMS or WHATSAPP)."""
    channel = channel.upper()
    route = await session.scalar(
        select(TenantCommunicationRoute).where(
            TenantCommunicationRoute.tenant_id == tenant_id,
            TenantCommunicationRoute.channel == channel,
        )
    )
    if route is None:
        raise ValueError(f"{channel} provider is not configured for this tenant")
    if route.provider == "msg91":
        return await get_msg91_provider(session=session, tenant_id=tenant_id, channel=channel, http_client=http_client)
    if route.provider == "twilio":
        return await _twilio_provider(session=session, tenant_id=tenant_id, route=route, http_client=http_client)
    raise ValueError(f"Messaging through {route.provider} is not supported")


async def _twilio_provider(*, session: AsyncSession, tenant_id: uuid.UUID, route, http_client):
    connection = await session.scalar(
        select(TenantProviderConnection).where(
            TenantProviderConnection.tenant_id == tenant_id,
            TenantProviderConnection.provider == "twilio",
            TenantProviderConnection.capability == "communication",
            TenantProviderConnection.environment == route.environment,
            TenantProviderConnection.status.in_(("TEST", "LIVE")),
        )
    )
    if connection is None:
        raise ValueError("The tenant Twilio connection is not enabled")
    secrets = _secret_values(await get_persisted_secret(
        session=session, tenant_id=tenant_id, provider="twilio", capability="communication",
        environment=connection.environment, credential_version=connection.credential_version,
    ))
    public = connection.public_configuration or {}
    account_sid = str(public.get("account_sid", "")).strip()
    api_key_sid = str(public.get("api_key_sid", "")).strip()
    api_key_secret = str(secrets.get("api_key_secret", "")).strip()
    if not (account_sid and api_key_sid and api_key_secret):
        raise ValueError("The tenant Twilio credentials are not configured")
    sms_from = str(public.get("sender_phone_number", "")).strip() or None
    service_sid = str(public.get("messaging_service_sid", "")).strip() or None
    whatsapp_from = str(public.get("whatsapp_sender", "")).strip() or None
    if route.channel == "WHATSAPP" and not whatsapp_from:
        raise ValueError("The tenant Twilio WhatsApp sender is not configured")
    if route.channel == "SMS" and not (sms_from or service_sid):
        raise ValueError("The tenant Twilio sender phone number or messaging service is not configured")
    callback = None
    if settings.PUBLIC_BASE_URL and getattr(connection, "endpoint_id", None):
        callback = f"{settings.PUBLIC_BASE_URL.rstrip('/')}/api/v1/integrations/webhooks/twilio/{connection.endpoint_id}"
    return get_provider_adapter(
        "twilio", account_sid=account_sid, api_key_sid=api_key_sid, api_key_secret=api_key_secret,
        sms_from=sms_from, messaging_service_sid=service_sid, whatsapp_from=whatsapp_from,
        status_callback_url=callback, client=http_client,
    )


def _secret_values(payload: str) -> dict:
    try:
        values = json.loads(payload)
    except json.JSONDecodeError:
        return {}
    return values if isinstance(values, dict) else {}


async def get_twilio_auth_token(*, session: AsyncSession, connection: TenantProviderConnection) -> str | None:
    """The Twilio connection's auth token (verifies status-callback signatures), or None."""
    try:
        payload = await get_persisted_secret(
            session=session, tenant_id=connection.tenant_id, provider="twilio", capability="communication",
            environment=connection.environment, credential_version=connection.credential_version,
        )
    except KeyError:
        return None
    token = str(_secret_values(payload).get("auth_token", "")).strip()
    return token or None


async def get_msg91_webhook_secret(*, session: AsyncSession, connection: TenantProviderConnection) -> str | None:
    """Return the MSG91 connection's webhook shared secret, or None when not configured."""
    try:
        payload = await get_persisted_secret(
            session=session, tenant_id=connection.tenant_id, provider="msg91", capability="communication",
            environment=connection.environment, credential_version=connection.credential_version,
        )
    except KeyError:
        return None
    try:
        values = json.loads(payload)
    except json.JSONDecodeError:
        return None
    secret = str(values.get("webhook_secret", "")).strip() if isinstance(values, dict) else ""
    return secret or None


async def get_razorpay_credentials(*, session: AsyncSession, tenant_id: uuid.UUID, environment: str = "LIVE", provider: str = "razorpay") -> tuple[str, dict[str, str], TenantProviderConnection]:
    connection = await session.scalar(
        select(TenantProviderConnection).where(
            TenantProviderConnection.tenant_id == tenant_id,
            TenantProviderConnection.provider == provider,
            TenantProviderConnection.capability == "payment",
            TenantProviderConnection.environment == environment.upper(),
            TenantProviderConnection.status == "LIVE",
        )
    )
    if connection is None:
        raise ValueError("Active Razorpay integration is not configured")
    key_id = str(connection.public_configuration.get("key_id", ""))
    if not key_id:
        raise ValueError("Razorpay key ID is not configured")
    decrypted = await get_persisted_secret(
        session=session, tenant_id=tenant_id, provider=provider, capability="payment",
        environment=connection.environment, credential_version=connection.credential_version,
    )
    try:
        secrets = json.loads(decrypted)
    except json.JSONDecodeError as exc:
        raise ValueError("Razorpay credential record is invalid") from exc
    if not isinstance(secrets, dict):
        raise ValueError("Razorpay credential record is invalid")
    return key_id, {str(key): str(value) for key, value in secrets.items()}, connection


async def _test_razorpay(session: AsyncSession, record: TenantProviderConnection) -> dict[str, Any]:
    """HMS-R044: ask Razorpay for one order with the saved keys. Without a passed test a LIVE account cannot be enabled."""
    from app.core.razorpay_service import check_keys

    now, error = datetime.now(timezone.utc), None
    try:
        secrets = _secret_values(await get_persisted_secret(
            session=session, tenant_id=record.tenant_id, provider=record.provider, capability=record.capability,
            environment=record.environment, credential_version=record.credential_version))
        key_id, key_secret = str((record.public_configuration or {}).get("key_id", "")).strip(), str(secrets.get("key_secret", "")).strip()
        if not (key_id and key_secret and str(secrets.get("webhook_secret", "")).strip()):
            error = "The key ID, key secret or webhook secret is missing"
        elif not key_id.startswith("rzp_live_" if record.environment == "LIVE" else "rzp_test_"):
            error = f"The key ID is not a {record.environment} key"
        else:
            error = await asyncio.to_thread(check_keys, key_id=key_id, key_secret=key_secret)
    except (KeyError, ValueError):
        error = "The saved keys cannot be read. Enter them again"
    record.connection_tested_at, record.last_error = now, error
    if error is None:
        record.last_success_at = now
        if record.status == "DISABLED":
            record.status = "TEST"      # tested, and may be enabled
    await _audit_event(session=session, tenant_id=record.tenant_id, provider=record.provider, capability=record.capability,
                       environment=record.environment, event_type="connection_test", result="SUCCESS" if error is None else "FAILED")
    await session.commit()
    return {"provider": record.provider, "environment": record.environment, "status": record.status,
            "success": error is None, "state": "CONNECTED" if error is None else "FAILED", "error": error}


async def test_connection(*, session: AsyncSession, tenant_id: uuid.UUID, provider: str, environment: str, credential_type: str, secret: str | None) -> dict[str, Any]:
    provider_key = provider.lower()
    config = get_provider_config(provider_key)
    if config.supports_connection_test:
        get_provider_adapter(provider_key)
    if secret:
        await submit_secret(session=session, tenant_id=tenant_id, provider=provider_key, environment=environment, credential_type=credential_type, secret=secret, credential_version=None)
    record = await session.scalar(select(TenantProviderConnection).where(TenantProviderConnection.tenant_id == tenant_id, TenantProviderConnection.provider == provider_key, TenantProviderConnection.environment == environment.upper()))
    if record is None:
        record = await create_connection(session=session, tenant_id=tenant_id, provider=provider_key, environment=environment, capability=credential_type)
    if config.adapter_key == "razorpay":
        return await _test_razorpay(session, record)
    record.last_error = "Provider connection testing is not implemented"
    await _audit_event(session=session, tenant_id=tenant_id, provider=provider_key, capability=credential_type, environment=environment.upper(), event_type="connection_test", result="NOT_IMPLEMENTED", metadata={"provider": provider_key})
    await session.commit()
    return {"provider": provider_key, "environment": environment.upper(), "status": record.status, "success": False, "state": "NOT_IMPLEMENTED"}


async def enable_connection(*, session: AsyncSession, tenant_id: uuid.UUID, provider: str, environment: str | None = None) -> dict[str, Any]:
    stmt = select(TenantProviderConnection).where(
        TenantProviderConnection.tenant_id == tenant_id,
        TenantProviderConnection.provider == provider.lower(),
    )
    if environment:
        stmt = stmt.where(TenantProviderConnection.environment == environment.upper())
    records = (await session.execute(stmt)).scalars().all()
    if not records:
        raise ValueError(f"No connection found for provider {provider}")
    if len(records) > 1:
        raise ValueError("Environment is required when a provider has multiple connections")
    record = records[0]
    credential = await session.scalar(
        select(TenantProviderCredentialVersion).where(
            TenantProviderCredentialVersion.tenant_id == tenant_id,
            TenantProviderCredentialVersion.provider == record.provider,
            TenantProviderCredentialVersion.capability == record.capability,
            TenantProviderCredentialVersion.environment == record.environment,
            TenantProviderCredentialVersion.credential_version == record.credential_version,
        )
    )
    if credential is None:
        raise ValueError("Activation requires the current credential version")
    if record.environment == "LIVE" and (record.connection_tested_at is None or record.last_success_at is None or record.status != "TEST"):
        raise ValueError("LIVE activation requires a successful provider connection test")
    if record.environment not in {"TEST", "LIVE"}:
        raise ValueError("Unsupported integration environment")
    previous_status = record.status
    record.status = record.environment
    await _audit_event(session=session, tenant_id=tenant_id, provider=record.provider, capability=record.capability, environment=record.environment, event_type="connection_enabled", result="SUCCESS", metadata={"previous_status": previous_status, "new_status": record.status})
    await session.commit()
    return {"provider": provider.lower(), "status": record.status}


async def disable_connection(*, session: AsyncSession, tenant_id: uuid.UUID, provider: str, environment: str | None = None) -> dict[str, Any]:
    stmt = select(TenantProviderConnection).where(
        TenantProviderConnection.tenant_id == tenant_id,
        TenantProviderConnection.provider == provider.lower(),
    )
    if environment:
        stmt = stmt.where(TenantProviderConnection.environment == environment.upper())
    records = (await session.execute(stmt)).scalars().all()
    if not records:
        raise ValueError(f"No connection found for provider {provider}")
    if len(records) > 1:
        raise ValueError("Environment is required when a provider has multiple connections")
    record = records[0]
    previous_status = record.status
    record.status = "DISABLED"
    get_secret_store().invalidate_cache(tenant_id=tenant_id, provider=record.provider, environment=record.environment)
    await _audit_event(session=session, tenant_id=tenant_id, provider=record.provider, capability=record.capability, environment=record.environment, event_type="connection_disabled", result="SUCCESS", metadata={"previous_status": previous_status, "new_status": record.status})
    await session.commit()
    return {"provider": provider.lower(), "status": "DISABLED"}


async def get_audit_history(*, session: AsyncSession, tenant_id: uuid.UUID) -> list[dict[str, Any]]:
    result = await session.execute(select(TenantProviderAuditEvent).where(TenantProviderAuditEvent.tenant_id == tenant_id).order_by(TenantProviderAuditEvent.created_at.desc()))
    items = result.scalars().all()
    return [{
        "id": str(item.id),
        "provider": item.provider,
        "capability": item.capability,
        "environment": item.environment,
        "event_type": item.event_type,
        "result": item.result,
        "created_at": item.created_at.isoformat(),
    } for item in items]
