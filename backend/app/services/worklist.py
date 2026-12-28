"""HMS-R004: every worklist answers with one page of today's work plus older work that is still open.

A date range or a parent record (a patient, a visit) replaces that default. Today's rows come first, oldest first, and
older ones follow, newest first, so a pile of forgotten old work can never push today's patients off the first page.
The number of matching rows is sent in ``X-Total-Count``; the body stays a plain list.
"""
from __future__ import annotations

import uuid
from datetime import date, datetime, time, timedelta, timezone
from typing import Annotated, Any, Iterable, Optional

from fastapi import HTTPException, Query, Response
from sqlalchemy import Select, and_, case, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.engine import tenant_schema_var
from app.services.doctor_availability_service import tenant_timezone

DEFAULT_PAGE_SIZE = 100
MAX_PAGE_SIZE = 200
TOTAL_HEADER = "X-Total-Count"

Page = Annotated[int, Query(ge=1, le=10_000)]
PageSize = Annotated[int, Query(ge=1, le=MAX_PAGE_SIZE)]
DateFrom = Annotated[Optional[date], Query(description="First day, in the hospital's time zone")]
DateTo = Annotated[Optional[date], Query(description="Last day, in the hospital's time zone")]


def as_utc(value: datetime) -> datetime:
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value


async def today_start(session: AsyncSession) -> datetime:
    """Start of the hospital's current day, in UTC."""
    _, tz = await tenant_timezone(session, tenant_schema_var.get())
    return datetime.combine(datetime.now(tz).date(), time.min, tz).astimezone(timezone.utc)


async def scope(session: AsyncSession, column, *, start: datetime, still_open, also_today=None,
                date_from: date | None = None, date_to: date | None = None, everything: bool = False) -> list:
    """The conditions that limit a list. ``still_open`` and ``also_today`` are conditions of the list's own table."""
    if date_from is None and date_to is None:
        if everything:
            return []
        return [or_(column >= start, still_open, *([] if also_today is None else [also_today]))]
    if date_from and date_to and date_to < date_from:
        raise HTTPException(status_code=422, detail="date_to must not be before date_from")
    _, tz = await tenant_timezone(session, tenant_schema_var.get())
    conditions = []
    if date_from:
        conditions.append(column >= datetime.combine(date_from, time.min, tz).astimezone(timezone.utc))
    if date_to:
        conditions.append(column < datetime.combine(date_to + timedelta(days=1), time.min, tz).astimezone(timezone.utc))
    return [and_(*conditions)]


def today_first(column, start: datetime, *before) -> tuple:
    """ORDER BY: today's rows (by ``before``, then oldest first), then older rows, newest first."""
    is_today = column >= start
    return (case((is_today, 0), else_=1), *(case((is_today, b), else_=None) for b in before),
            case((is_today, column), else_=None), column.desc())


async def fetch(session: AsyncSession, stmt: Select, *, order_by: tuple, key, page: int, page_size: int,
                response: Response | None) -> list[Any]:
    """One page of ``stmt``. ``key`` is the primary key, which makes the order total so pages never overlap."""
    if response is not None:
        total = await session.scalar(select(func.count()).select_from(stmt.order_by(None).subquery()))
        response.headers[TOTAL_HEADER] = str(total)
    return list((await session.scalars(
        stmt.order_by(*order_by, key).limit(page_size).offset((page - 1) * page_size))).all())


async def load(session: AsyncSession, model, ids: Iterable[uuid.UUID | None]) -> dict[uuid.UUID, Any]:
    """The rows of ``model`` by id, in one query."""
    wanted = {i for i in ids if i is not None}
    if not wanted:
        return {}
    return {row.id: row for row in (await session.scalars(select(model).where(model.id.in_(wanted)))).all()}
