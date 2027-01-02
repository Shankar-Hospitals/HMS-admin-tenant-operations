"""Signed, expiring patient document download (A-05).

``GET /api/public/v1/documents/{token}`` serves an in-house prescription or lab report PDF to
the holder of a link sent by WhatsApp/SMS. The tenant and document come only
from the verified token. Invalid, expired or unknown links all return 404.
Rate limited per client IP.
"""
from __future__ import annotations

import asyncio
import logging
import uuid
from typing import Optional

from fastapi import APIRouter, HTTPException, Request, Response
from sqlalchemy import select, text

from app.core.config import settings
from app.core.rate_limit import client_ip, hit_rate_limit
from app.db.engine import AsyncSessionLocal, tenant_schema_var
from app.models.public.user import Tenant
from app.models.tenant.document import DOCUMENT_TYPE_LAB_REPORT, PATIENT_DOCUMENT_TYPES, DocumentVersion
from app.services.document_links import DocumentLinkError, verify_document_token
from app.services.document_service import DocumentIntegrityError, get_current_version, read_document_bytes
from app.services.prescription_document import prescription_document_storage
from app.worker.outbox_consumer import quoted_schema

logger = logging.getLogger(__name__)
router = APIRouter()

_NOT_FOUND = "Document not found or link expired"


async def load_document_bytes(tenant_schema: str, document_id: uuid.UUID) -> Optional[bytes]:
    """PDF bytes of a patient document in an active tenant, or None."""
    token = tenant_schema_var.set(tenant_schema)
    try:
        async with AsyncSessionLocal() as session:
            active = await session.scalar(select(Tenant.is_active).where(Tenant.schema_name == tenant_schema))
            if not active:
                return None
            await session.execute(text(f"SET search_path TO {quoted_schema(tenant_schema)}, public"))
            document = await session.get(DocumentVersion, document_id)
            if document is None or document.document_type not in PATIENT_DOCUMENT_TYPES:
                return None
            if document.document_type == DOCUMENT_TYPE_LAB_REPORT:      # HMS-R050: never an outdated report
                document = await get_current_version(session, DOCUMENT_TYPE_LAB_REPORT, document.parent_id)
            try:
                return await asyncio.to_thread(read_document_bytes, prescription_document_storage, document)
            except DocumentIntegrityError:
                logger.error("public document %s failed its integrity check", document_id)
                return None
    finally:
        tenant_schema_var.reset(token)


@router.get("/documents/{token}")
async def download_document(token: str, request: Request) -> Response:
    allowed = await hit_rate_limit("public_documents", client_ip(request),
                                   limit=settings.PUBLIC_DOCUMENT_RATE_LIMIT_PER_MINUTE, window_seconds=60)
    if not allowed:
        raise HTTPException(status_code=429, detail="Too many requests")
    try:
        tenant_schema, document_id = verify_document_token(token)
    except DocumentLinkError:
        raise HTTPException(status_code=404, detail=_NOT_FOUND) from None
    data = await load_document_bytes(tenant_schema, document_id)
    if data is None:
        raise HTTPException(status_code=404, detail=_NOT_FOUND)
    return Response(content=data, media_type="application/pdf", headers={
        "Cache-Control": "no-store",
        "Content-Disposition": 'inline; filename="hospital-document.pdf"',
        "X-Content-Type-Options": "nosniff",
    })
