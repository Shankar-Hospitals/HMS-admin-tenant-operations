"""HMS-R047: free slots and the doctor list of the booking page, kept in Redis for a moment.

Only a shortcut for reading: a booking always counts again under the schedule lock. The worker drops a doctor's slots
when an appointment or a disruption changes them; an edited schedule shows after ``TTL_SECONDS`` at the latest. Without
Redis everything is read from PostgreSQL.
"""
from __future__ import annotations

import json
import logging
import time
from typing import Any, Optional

from app.core.redis_client import get_redis
from app.services.outbox import EventType
from app.worker.outbox_consumer import HandlerRegistry, OutboxMessage

logger = logging.getLogger(__name__)
TTL_SECONDS = 30
EVENTS = (EventType.APPOINTMENT_BOOKED, EventType.APPOINTMENT_HELD, EventType.APPOINTMENT_RESCHEDULED,
          EventType.APPOINTMENT_CANCELLED, EventType.APPOINTMENT_HOLD_EXPIRED, EventType.APPOINTMENT_NO_SHOW,
          EventType.APPOINTMENT_NO_SHOW_REVERTED, EventType.DISRUPTION_CREATED, EventType.DISRUPTION_CANCELLED)


def slots_key(schema: str, doctor_id: Any) -> str:
    return f"booking:slots:{schema}:{doctor_id}"


def doctors_key(schema: str) -> str:
    return f"booking:doctors:{schema}"


async def read(key: str, field: str = "-") -> Optional[Any]:
    try:
        raw = await get_redis().hget(key, field)
    except Exception:
        logger.warning("booking cache unavailable; reading PostgreSQL")
        return None
    kept = json.loads(raw) if raw else None
    return kept["value"] if kept and time.time() - kept["at"] < TTL_SECONDS else None


async def keep(key: str, value: Any, field: str = "-") -> None:
    try:
        redis = get_redis()
        await redis.hset(key, field, json.dumps({"at": time.time(), "value": value}))
        await redis.expire(key, TTL_SECONDS)
    except Exception:
        logger.warning("booking cache unavailable; nothing kept")


async def drop(*keys: str) -> None:
    try:
        await get_redis().delete(*keys)
    except Exception:
        logger.warning("booking cache unavailable; entries expire by themselves")


async def _on_event(message: OutboxMessage) -> None:
    doctors = {message.payload.get(k) for k in ("doctor_id", "previous_doctor_id")} - {None}
    if doctors:
        await drop(*(slots_key(message.tenant_schema, d) for d in doctors))


def register(registry: HandlerRegistry) -> None:
    for event in EVENTS:
        registry.register(event)(_on_event)
