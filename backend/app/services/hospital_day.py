"""The hospital's own day (HMS-R028).

The server's clock runs in UTC, so its date changes at 05:30 in India. Everything that says "today" asks here.
"""
from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone

from sqlalchemy.ext.asyncio import AsyncSession

from app.db.engine import tenant_schema_var
from app.services.doctor_availability_service import tenant_timezone


def _now() -> datetime:
    return datetime.now(timezone.utc)


async def hospital_today(session: AsyncSession) -> date:
    _, tz = await tenant_timezone(session, tenant_schema_var.get())
    return _now().astimezone(tz).date()


async def start_of_day(session: AsyncSession, day: date) -> datetime:
    """When a day of the hospital starts, in UTC."""
    _, tz = await tenant_timezone(session, tenant_schema_var.get())
    return datetime.combine(day, time.min, tz).astimezone(timezone.utc)


async def today_window(session: AsyncSession) -> tuple[datetime, datetime]:
    """Start of the hospital's current day and of the next one, in UTC."""
    _, tz = await tenant_timezone(session, tenant_schema_var.get())
    day = _now().astimezone(tz).date()
    return tuple(datetime.combine(d, time.min, tz).astimezone(timezone.utc) for d in (day, day + timedelta(days=1)))
