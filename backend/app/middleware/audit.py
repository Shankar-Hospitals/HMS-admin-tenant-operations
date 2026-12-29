"""
Audit log middleware — writes an entry to public.audit_log for every
mutating request (POST / PUT / PATCH / DELETE) once a response is returned.
Read operations (GET, HEAD, OPTIONS) are not logged.

The write runs as the response's background step (after the body is sent),
so it never delays the response but also never outlives the request: a
detached task could be cut off when the event loop stopped, leaving
``AsyncSession.close`` un-awaited. A failed write never fails the request;
it is logged at ERROR and counted (``audit_write_failures()``) so monitoring
can alert on lost audit rows (A-38).

The client IP comes from ``client_ip()``: ``X-Real-IP`` is trusted only from
the local nginx, and ``X-Forwarded-For`` is never trusted.
"""

import logging
import threading
import uuid
from jwt import PyJWTError

from starlette.background import BackgroundTask, BackgroundTasks
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import Response

from app.core.rate_limit import client_ip

logger = logging.getLogger(__name__)

_failures = 0
_failures_lock = threading.Lock()


def audit_write_failures() -> int:
    """Number of audit rows lost since the process started (for health/monitoring)."""
    return _failures


def _count_failure() -> int:
    global _failures
    with _failures_lock:
        _failures += 1
        return _failures


async def _write_audit_entry(
    tenant_schema: str,
    user_id: str | None,
    method: str,
    path: str,
    status_code: int,
    ip_address: str | None,
    role: str | None,
    request_id: str,
    request_metadata: dict,
) -> None:
    """Background task: open a fresh DB connection and persist the log row."""
    try:
        from sqlalchemy import text
        from app.db.engine import AsyncSessionLocal
        from app.models.public.audit_log import AuditLog
        from app.services.audit_service import sanitize_audit_value

        uid = uuid.UUID(user_id) if user_id else None

        async with AsyncSessionLocal() as session:
            # Use public schema for the audit log regardless of tenant
            await session.execute(text('SET search_path TO public'))
            session.add(AuditLog(
                tenant_schema=tenant_schema,
                user_id=uid,
                role=role,
                request_id=request_id,
                method=method,
                path=path,
                status_code=status_code,
                ip_address=ip_address,
                request_metadata=sanitize_audit_value(request_metadata),
            ))
            await session.commit()
    except Exception as exc:
        total = _count_failure()
        # Request id and exception type only: no path, query, IP or payload.
        logger.error(
            "audit_log write failed request_id=%s error=%s total_failures=%d",
            request_id, type(exc).__name__, total,
        )


class AuditLogMiddleware(BaseHTTPMiddleware):
    _MUTATING_METHODS = {"POST", "PUT", "PATCH", "DELETE"}

    async def dispatch(self, request: Request, call_next) -> Response:
        request_id = request.headers.get("X-Request-ID") or str(uuid.uuid4())
        ip_address = client_ip(request)
        from app.services.audit_service import set_audit_request_context, reset_audit_request_context
        context_tokens = set_audit_request_context(request_id, ip_address)
        try:
            response = await call_next(request)
        finally:
            reset_audit_request_context(context_tokens)

        if request.method not in self._MUTATING_METHODS or response.status_code >= 500:
            return response

        # Extract user_id from JWT (best-effort — no error if absent)
        user_id: str | None = None
        role: str | None = None
        auth_header = request.headers.get("Authorization", "")
        if auth_header.startswith("Bearer "):
            try:
                from app.core.security import decode_token
                payload = decode_token(auth_header[7:])
                user_id = payload.get("sub")
                # HMS-R069: the role that allowed the request, when it got as far as the endpoint's check
                acting = getattr(request.state, "current_user", None) or {}
                role = acting.get("role") if acting.get("sub") == user_id else payload.get("role")
            except PyJWTError:
                pass

        # Tenant schema is set by TenantMiddleware via ContextVar
        from app.db.engine import tenant_schema_var
        tenant_schema = tenant_schema_var.get()

        request_metadata = {
            "query": request.url.query,
            "user_agent": request.headers.get("User-Agent"),
        }

        audit_task = BackgroundTask(
            _write_audit_entry,
            tenant_schema=tenant_schema,
            user_id=user_id,
            method=request.method,
            path=request.url.path,
            status_code=response.status_code,
            ip_address=ip_address,
            role=role,
            request_id=request_id,
            request_metadata=request_metadata,
        )
        if response.background is None:
            response.background = audit_task
        else:
            tasks = BackgroundTasks()
            tasks.tasks.extend([response.background, audit_task])
            response.background = tasks

        return response
