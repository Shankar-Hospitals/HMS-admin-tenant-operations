"""Outbox consumer (A-04).

Claims ``outbox_events`` rows written by ``emit_event()`` (A-03) and dispatches
them to registered handlers, outside the API process.

Claim protocol, per tenant schema:

1. In one short transaction, ``SELECT ... FOR UPDATE SKIP LOCKED`` the oldest
   available rows (``pending``, or ``processing`` whose lease has expired), and
   mark them ``processing`` with ``attempts + 1`` and a lease
   (``available_at = now() + lease``). Concurrent workers skip each other's
   locked rows, so an event is claimed by exactly one worker.
2. Run the handler outside any database transaction.
3. Record the outcome, fenced on ``(status = 'processing', attempts)`` so a worker
   whose lease expired cannot overwrite the result of the worker that took over:
   ``done``; or ``pending`` again after exponential backoff; or ``dead`` once
   ``max_attempts`` is reached, keeping ``last_error``.

Events with no registered handler are marked ``done``.
Logs carry event id and type only, never payloads.
"""
from __future__ import annotations

import logging
import re
import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Awaitable, Callable, Optional

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import settings
from app.db.engine import tenant_schema_var
from app.models.tenant.outbox_event import OutboxStatus

logger = logging.getLogger(__name__)

_SCHEMA_NAME = re.compile(r"^[a-z_][a-z0-9_]{0,62}$")
_MAX_ERROR_CHARS = 2000


def quoted_schema(schema: str) -> str:
    """Return a safely quoted tenant schema name for building SQL."""
    if not _SCHEMA_NAME.match(schema) or schema == "public":
        raise ValueError(f"invalid tenant schema name: {schema!r}")
    return f'"{schema}"'


def backoff_seconds(attempts: int, base: float, cap: float) -> float:
    """Delay before retry number ``attempts + 1``: base, 2·base, 4·base, ... capped."""
    return float(min(cap, base * (2 ** max(attempts - 1, 0))))


@dataclass(frozen=True)
class OutboxMessage:
    id: uuid.UUID
    tenant_schema: str
    event_type: str
    aggregate_type: str
    aggregate_id: uuid.UUID
    payload: dict
    attempts: int
    created_at: datetime


Handler = Callable[[OutboxMessage], Awaitable[None]]


class HandlerRegistry:
    """Maps event types to async handlers. Later tasks (A-05 ...) register here."""

    def __init__(self) -> None:
        self._handlers: dict[str, Handler] = {}

    def register(self, event_type: str) -> Callable[[Handler], Handler]:
        def decorator(func: Handler) -> Handler:
            if event_type in self._handlers:
                raise ValueError(f"handler already registered for {event_type!r}")
            self._handlers[event_type] = func
            return func
        return decorator

    def also(self, event_type: str) -> Callable[[Handler], Handler]:
        """One more handler, after those already there. When one fails, all run again: each must bear that."""
        def decorator(func: Handler) -> Handler:
            first = self._handlers.get(event_type)

            async def both(message: "OutboxMessage") -> None:
                if first is not None:
                    await first(message)
                await func(message)
            self._handlers[event_type] = both
            return func
        return decorator

    def get(self, event_type: str) -> Optional[Handler]:
        return self._handlers.get(event_type)


handlers = HandlerRegistry()


async def active_tenant_schemas(session_factory: async_sessionmaker) -> list[str]:
    async with session_factory() as session:
        rows = await session.execute(
            text("SELECT schema_name FROM public.tenants WHERE is_active IS TRUE ORDER BY schema_name")
        )
        return [r[0] for r in rows if r[0] and _SCHEMA_NAME.match(r[0]) and r[0] != "public"]


class OutboxConsumer:
    def __init__(
        self,
        session_factory: async_sessionmaker,
        registry: HandlerRegistry = handlers,
        *,
        batch_size: int = settings.OUTBOX_BATCH_SIZE,
        max_attempts: int = settings.OUTBOX_MAX_ATTEMPTS,
        lease_seconds: float = settings.OUTBOX_LEASE_SECONDS,
        backoff_base_seconds: float = settings.OUTBOX_BACKOFF_BASE_SECONDS,
        backoff_max_seconds: float = settings.OUTBOX_BACKOFF_MAX_SECONDS,
    ) -> None:
        self.session_factory = session_factory
        self.registry = registry
        self.batch_size = batch_size
        self.max_attempts = max_attempts
        self.lease_seconds = lease_seconds
        self.backoff_base_seconds = backoff_base_seconds
        self.backoff_max_seconds = backoff_max_seconds

    async def claim(self, schema: str) -> list[OutboxMessage]:
        table = f"{quoted_schema(schema)}.outbox_events"
        sql = text(f"""
            WITH claimable AS (
                SELECT id FROM {table}
                WHERE status IN (:pending, :processing) AND available_at <= now()
                ORDER BY available_at, created_at
                LIMIT :limit
                FOR UPDATE SKIP LOCKED
            )
            UPDATE {table} AS e
            SET status = :processing,
                attempts = e.attempts + 1,
                available_at = now() + make_interval(secs => :lease)
            FROM claimable
            WHERE e.id = claimable.id
            RETURNING e.id, e.event_type, e.aggregate_type, e.aggregate_id, e.payload, e.attempts, e.created_at
        """)
        async with self.session_factory() as session:
            async with session.begin():
                rows = (await session.execute(sql, {
                    "pending": OutboxStatus.PENDING.value,
                    "processing": OutboxStatus.PROCESSING.value,
                    "limit": self.batch_size,
                    "lease": float(self.lease_seconds),
                })).mappings().all()
        messages = [
            OutboxMessage(
                id=r["id"], tenant_schema=schema, event_type=r["event_type"],
                aggregate_type=r["aggregate_type"], aggregate_id=r["aggregate_id"],
                payload=dict(r["payload"] or {}), attempts=r["attempts"], created_at=r["created_at"],
            )
            for r in rows
        ]
        messages.sort(key=lambda m: m.created_at)
        return messages

    async def _update_claimed(self, session: AsyncSession, message: OutboxMessage, set_sql: str, params: dict) -> bool:
        table = f"{quoted_schema(message.tenant_schema)}.outbox_events"
        result = await session.execute(
            text(f"UPDATE {table} SET {set_sql} WHERE id = :id AND status = :processing AND attempts = :attempts"),
            {**params, "id": message.id, "processing": OutboxStatus.PROCESSING.value, "attempts": message.attempts},
        )
        if result.rowcount == 0:
            logger.warning("outbox event %s lost its claim before completion (lease expired?)", message.id)
            return False
        return True

    async def record_success(self, message: OutboxMessage) -> bool:
        async with self.session_factory() as session:
            async with session.begin():
                return await self._update_claimed(
                    session, message,
                    "status = :done, processed_at = now(), last_error = NULL",
                    {"done": OutboxStatus.DONE.value},
                )

    async def record_failure(self, message: OutboxMessage, exc: BaseException) -> bool:
        error = f"{type(exc).__name__}: {exc}"[:_MAX_ERROR_CHARS]
        if message.attempts >= self.max_attempts:
            set_sql, params = "status = :dead, last_error = :error", {"dead": OutboxStatus.DEAD.value}
            logger.error("outbox event %s (%s) dead after %d attempts", message.id, message.event_type, message.attempts)
        else:
            delay = backoff_seconds(message.attempts, self.backoff_base_seconds, self.backoff_max_seconds)
            set_sql = "status = :pending, last_error = :error, available_at = now() + make_interval(secs => :delay)"
            params = {"pending": OutboxStatus.PENDING.value, "delay": delay}
            logger.warning("outbox event %s (%s) failed attempt %d; retry in %.0fs",
                           message.id, message.event_type, message.attempts, delay)
        async with self.session_factory() as session:
            async with session.begin():
                return await self._update_claimed(session, message, set_sql, {**params, "error": error})

    async def dispatch(self, message: OutboxMessage) -> None:
        handler = self.registry.get(message.event_type)
        if handler is None:
            await self.record_success(message)
            return
        token = tenant_schema_var.set(message.tenant_schema)
        try:
            await handler(message)
        except Exception as exc:  # handler failures are recorded, never propagated
            await self.record_failure(message, exc)
            return
        finally:
            tenant_schema_var.reset(token)
        await self.record_success(message)

    async def process_tenant(self, schema: str) -> int:
        """Claim and dispatch one batch for ``schema``; return the number claimed."""
        messages = await self.claim(schema)
        for message in messages:
            await self.dispatch(message)
        return len(messages)

    async def run_once(self, schemas: Optional[list[str]] = None) -> int:
        """One batch for every active tenant. A failing tenant does not stop the others."""
        total = 0
        for schema in schemas if schemas is not None else await active_tenant_schemas(self.session_factory):
            try:
                total += await self.process_tenant(schema)
            except Exception:
                logger.exception("outbox processing failed for tenant schema=%s", schema)
        return total

