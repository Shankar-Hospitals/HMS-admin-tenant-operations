"""The hospital's own Razorpay accounts, from its tenant integrations (not from server settings).

Razorpay keys moved from ``Settings`` (``RAZORPAY_KEY_ID``/``RAZORPAY_KEY_SECRET``, removed in e54c9da) to each
hospital's provider connection (capability ``payment``, secrets ``key_secret`` and ``webhook_secret``). Order
creation, the POS payment request and payment sync read them through ``tenant_razorpay_keys``.

HMS-R044: the pharmacy and the lab may each have an account of their own, next to the hospital's. Each is a
connection under its own provider code. A bill belongs to one department, so to one account; a department without an
enabled account uses the hospital's. The account is kept on the online order, the payment and the refund, so later
steps use the one that took the money even when the set-up changes in between.

The enabled connection (status ``LIVE``) is used; when it has both, the LIVE environment wins over TEST.
``None`` means the account is not usable: callers skip the online payment step (the invoice stays
open for payment at the counter) or answer that the gateway is not configured. Secrets are never logged.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass

from sqlalchemy import case, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.public.tenant_integration import TenantProviderConnection
from app.models.public.user import Tenant
from app.models.tenant.invoice import LAB_BILL_SOURCE, Invoice
from app.services.tenant_integration_service import get_razorpay_credentials

logger = logging.getLogger(__name__)

HOSPITAL, PHARMACY, LAB = "hospital", "pharmacy", "lab"
PROVIDERS = {HOSPITAL: "razorpay", PHARMACY: "razorpay_pharmacy", LAB: "razorpay_lab"}
ACCOUNT_OF_PROVIDER = {provider: account for account, provider in PROVIDERS.items()}


@dataclass(frozen=True)
class RazorpayKeys:
    key_id: str
    key_secret: str

    def __repr__(self) -> str:  # never show the secret
        return f"RazorpayKeys(key_id={self.key_id!r}, key_secret='***')"


async def tenant_razorpay_keys(session: AsyncSession, tenant_schema: str | None,
                               account: str = HOSPITAL) -> RazorpayKeys | None:
    """The keys of exactly this account; never those of another one."""
    if not tenant_schema:
        return None
    tenant_id = await session.scalar(select(Tenant.id).where(Tenant.schema_name == tenant_schema))
    if tenant_id is None:
        return None
    provider = PROVIDERS[account]
    environment = await session.scalar(
        select(TenantProviderConnection.environment).where(
            TenantProviderConnection.tenant_id == tenant_id,
            TenantProviderConnection.provider == provider,
            TenantProviderConnection.capability == "payment",
            TenantProviderConnection.status == "LIVE",
        ).order_by(case((TenantProviderConnection.environment == "LIVE", 0), else_=1)).limit(1)
    )
    if environment is None:
        return None
    try:
        key_id, secrets, _ = await get_razorpay_credentials(session=session, tenant_id=tenant_id,
                                                            environment=environment, provider=provider)
    except (KeyError, ValueError) as exc:
        logger.warning("%s connection for tenant %s is incomplete: %s", provider, tenant_schema, exc)
        return None
    key_secret = str(secrets.get("key_secret", "")).strip()
    if not (key_id.strip() and key_secret):
        logger.warning("%s connection for tenant %s has no key ID or key secret", provider, tenant_schema)
        return None
    return RazorpayKeys(key_id=key_id.strip(), key_secret=key_secret)


async def has_own_account(session: AsyncSession, tenant_schema: str | None, account: str) -> bool:
    """Whether the department's own account is enabled. One that is enabled but incomplete counts: its money must not
    quietly go to another account."""
    if not tenant_schema or tenant_schema == "public":
        return False
    return await session.scalar(select(TenantProviderConnection.id).join(
        Tenant, Tenant.id == TenantProviderConnection.tenant_id).where(
        Tenant.schema_name == tenant_schema, TenantProviderConnection.provider == PROVIDERS[account],
        TenantProviderConnection.status == "LIVE").limit(1)) is not None


def department_of(invoice: Invoice) -> str:
    source = invoice.source or ""
    return PHARMACY if source.startswith("pharmacy") else LAB if source in ("lab", LAB_BILL_SOURCE) else HOSPITAL


async def account_for(session: AsyncSession, tenant_schema: str | None, invoice: Invoice) -> str:
    """Where money taken on this bill now belongs."""
    return await department_account(session, tenant_schema, department_of(invoice))


async def department_account(session: AsyncSession, tenant_schema: str | None, department: str) -> str:
    if department != HOSPITAL and await has_own_account(session, tenant_schema, department):
        return department
    return HOSPITAL
