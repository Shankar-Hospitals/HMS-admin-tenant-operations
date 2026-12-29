"""Give back stock held for unfinished pharmacy orders (HMS-R015), run by the worker for every hospital."""
from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Optional

from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.services.pharmacy_dispensing import expire_dispense_hold, expired_hold_ids
from app.worker.outbox_consumer import quoted_schema

logger = logging.getLogger(__name__)

STOCK_HOLD_EXPIRY_INTERVAL_SECONDS = 120


class StockHoldExpiryJob:
    def __init__(self, session_factory: Optional[async_sessionmaker] = None) -> None:
        if session_factory is None:
            from app.db.engine import AsyncSessionLocal
            session_factory = AsyncSessionLocal
        self.session_factory = session_factory

    async def _in_schema(self, schema: str, call):
        async with self.session_factory() as session:
            await session.execute(text(f"SET search_path TO {quoted_schema(schema)}, public"))
            result = await call(session)
            await session.commit()
            return result

    async def run(self, schema: str, now: Optional[datetime] = None) -> int:
        """One transaction per order, so one that cannot be released (its batch is being counted) holds up no other."""
        now = now or datetime.now(timezone.utc)
        released = 0
        for dispense_id in await self._in_schema(schema, lambda s: expired_hold_ids(s, now)):
            try:
                released += await self._in_schema(schema, lambda s, i=dispense_id: expire_dispense_hold(s, i, now=now))
            except ValueError as exc:
                logger.warning("stock hold not released: dispense=%s tenant schema=%s reason=%s", dispense_id, schema, exc)
        if released:
            logger.info("released %d expired stock hold(s) in tenant schema=%s", released, schema)
        return released
