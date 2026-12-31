"""A-20: MIS reports. Read-only; the tenant comes from the verified token (tenant schema session)."""
from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Any, Awaitable, Callable

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.dependencies import require_role
from app.db.engine import get_session, tenant_schema_var
from app.services import mis_reports
from app.services.doctor_availability_service import tenant_timezone

router = APIRouter()

# Census and no-shows are operational; revenue and collections are billing figures, so the operations
# manager (who sees no billing) gets only the first two.
OPERATIONS_ROLES = ("hospital_admin", "billing_officer", "operations_manager")
FINANCE_ROLES = ("hospital_admin", "billing_officer")


async def _run(session: AsyncSession, report: Callable[..., Awaitable[dict[str, Any]]],
               start_date: date | None, end_date: date | None, facility_id: uuid.UUID | None) -> dict[str, Any]:
    tz_name, zone = await tenant_timezone(session, tenant_schema_var.get())
    today = datetime.now(zone).date()
    end_date = end_date or today
    start_date = start_date or end_date
    if end_date < start_date or (end_date - start_date).days >= mis_reports.MAX_RANGE_DAYS:
        raise HTTPException(status_code=422, detail="Date range must be 1 to 366 days, start on or before end")
    start, end = mis_reports.day_window(zone, start_date, end_date)
    data = await report(session, start=start, end=end, facility_id=facility_id)
    return {"start_date": start_date, "end_date": end_date, "timezone": tz_name,
            "facility_id": facility_id, **data}


def _endpoint(path: str, report, roles: tuple[str, ...], summary: str):
    async def handler(
        start_date: date | None = Query(None, description="Tenant-local date; defaults to end_date"),
        end_date: date | None = Query(None, description="Tenant-local date, inclusive; defaults to today"),
        facility_id: uuid.UUID | None = None,
        session: AsyncSession = Depends(get_session),
        current_user: dict = Depends(require_role(*roles)),
    ):
        return await _run(session, report, start_date, end_date, facility_id)

    handler.__name__ = f"mis_{path.strip('/').replace('-', '_')}"
    router.add_api_route(path, handler, methods=["GET"], summary=summary)
    return handler


opd_census = _endpoint("/opd-census", mis_reports.opd_census, OPERATIONS_ROLES,
                       "OPD census: new/repeat by department, doctor and channel")
no_shows = _endpoint("/no-shows", mis_reports.no_shows, OPERATIONS_ROLES,
                     "Appointment no-show rate by doctor and channel")
vitals_skipped = _endpoint("/vitals-skipped", mis_reports.vitals_skipped, ("hospital_admin",),
                          "Patients sent to the doctor without pre-vitals, by department, person and reason")
revenue = _endpoint("/revenue", mis_reports.revenue, FINANCE_ROLES,
                    "Revenue by department, doctor and service, less credit notes")
collections = _endpoint("/collections", mis_reports.collections, FINANCE_ROLES,
                        "Collections by payment mode, less refunds")
