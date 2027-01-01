"""HMS-R051 (A-42): how long pharmacy, lab and billing wait for a patient, set per department (PostgreSQL)."""
import asyncio
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.api.v1 import routing as api
from app.models.tenant.patient_route import PatientRouteStep
from app.models.tenant.visit import Visit
from app.schemas.patient_route import WaitingTimes
from app.services.patient_routing import ensure_route, expire_steps
from tests.test_billing_carryovers_a50 import _call, _user, tenant  # noqa: F401
from tests.test_department_routing_r006_r007 import _lab_orders, _quiet_lab  # noqa: F401
from tests.test_facilities_a06 import _alembic, _drop, _engine, _exec, _fetch, _register, _run
from tests.test_reception_payments_a29b import _allowed

NOW = datetime(2026, 12, 1, 6, 0, tzinfo=timezone.utc)
TABLE = "patient_route_configurations"


@pytest.fixture(autouse=True)
def _empty(tenant):  # noqa: F811
    _run(_exec(tenant[0], f"DELETE FROM {TABLE}"))


def _set(tenant, minutes, *, facility=True, destination=None):  # noqa: F811
    _run(_exec(tenant[0], f"INSERT INTO {TABLE} (id, tenant_id, facility_id, destination, presentation_window_minutes) VALUES (:i, :t, :f, :d, :m)",
               i=uuid.uuid4(), t=tenant[2], f=(tenant[1] if facility is True else facility or None), d=destination, m=minutes))


def _waits(tenant):  # noqa: F811
    """Minutes each department waits for a new patient sent to all of them."""
    visit_id, _ = _lab_orders(tenant)

    async def go(s):
        route = await ensure_route(s, await s.get(Visit, visit_id), None, _user(tenant, "doctor"), now=NOW)
        steps = (await s.execute(select(PatientRouteStep).where(PatientRouteStep.route_id == route.id))).scalars().all()
        await s.commit()
        return {step.destination: (step.presentation_deadline_at - NOW) // timedelta(minutes=1) for step in steps}
    return _call(tenant, go)


def _read(tenant):  # noqa: F811
    return _call(tenant, lambda s: api.waiting_times(session=s, current_user=_user(tenant, "hospital_admin"), facility_id=tenant[1]))


def _save(tenant, **values):  # noqa: F811
    return _call(tenant, lambda s: api.save_waiting_times(WaitingTimes(**values), session=s, current_user=_user(tenant, "hospital_admin"), facility_id=tenant[1]))


def _rows(tenant):  # noqa: F811
    return {(r["facility_id"], r["destination"]): r["presentation_window_minutes"] for r in _run(_fetch(tenant[0], f"SELECT * FROM {TABLE}"))}


def test_lab_and_pharmacy_of_one_visit_get_their_own_time(tenant):  # noqa: F811
    _set(tenant, 20)
    _set(tenant, 90, destination="LAB")
    _set(tenant, 45, destination="PHARMACY")
    waits = _waits(tenant)
    assert (waits["LAB"], waits["PHARMACY"]) == (90, 45)
    assert waits.get("BILLING", 20) == 20


def test_the_nearest_setting_counts(tenant):  # noqa: F811
    assert set(_waits(tenant).values()) == {30}                     # nothing set
    _set(tenant, 40, facility=None)
    assert set(_waits(tenant).values()) == {40}                     # the hospital's
    _set(tenant, 25)
    assert set(_waits(tenant).values()) == {25}                     # the branch's
    other = uuid.uuid4()
    _run(_exec(tenant[0], "INSERT INTO facilities (id, code, name, timezone, is_active, is_default) VALUES (:i, :c, 'Other', 'Asia/Kolkata', true, false)", i=other, c=other.hex[:6]))
    _set(tenant, 90, facility=other, destination="LAB")
    assert _waits(tenant)["LAB"] == 25                              # another branch's lab does not count
    _set(tenant, 60, destination="LAB")
    waits = _waits(tenant)
    assert (waits["LAB"], waits["PHARMACY"]) == (60, 25)


def test_each_department_runs_out_at_its_own_time_as_did_not_come(tenant):  # noqa: F811
    _set(tenant, 90, destination="LAB")
    _set(tenant, 10, destination="PHARMACY")
    visit_id, _ = _lab_orders(tenant)

    async def go(s):
        await ensure_route(s, await s.get(Visit, visit_id), None, _user(tenant, "doctor"), now=NOW)
        await expire_steps(s, _user(tenant, "hospital_admin"), facility_id=tenant[1], now=NOW + timedelta(minutes=11))
        steps = (await s.execute(select(PatientRouteStep).where(PatientRouteStep.visit_id == visit_id))).scalars().all()
        return {step.destination: step.status for step in steps}
    states = _call(tenant, go)
    assert (states["PHARMACY"], states["LAB"]) == ("NOT_PRESENTED", "AWAITING_PATIENT")


def test_an_admin_sets_and_clears_them(tenant):  # noqa: F811
    _set(tenant, 40, facility=None)
    assert _read(tenant).model_dump() == {"minutes": 40, "pharmacy": None, "lab": None, "billing": None}
    saved = _save(tenant, minutes=40, lab=90, pharmacy=45)
    assert saved == _read(tenant) and saved.model_dump() == {"minutes": 40, "pharmacy": 45, "lab": 90, "billing": None}
    assert _rows(tenant) == {(None, None): 40, (tenant[1], "LAB"): 90, (tenant[1], "PHARMACY"): 45}      # the general time was not changed
    _save(tenant, minutes=25, lab=60)
    assert _rows(tenant) == {(None, None): 40, (tenant[1], None): 25, (tenant[1], "LAB"): 60}
    waits = _waits(tenant)
    assert (waits["LAB"], waits["PHARMACY"]) == (60, 25)
    audits = _run(_fetch(tenant[0], "SELECT old_value, new_value FROM audit_logs WHERE resource_type = 'waiting_times'"))
    assert len(audits) == 2
    _save(tenant, minutes=25, lab=60)                               # nothing changed: nothing recorded
    assert len(_run(_fetch(tenant[0], "SELECT id FROM audit_logs WHERE resource_type = 'waiting_times'"))) == 2


@pytest.mark.parametrize("values", [{"minutes": 0}, {"minutes": 30, "lab": 0}, {"minutes": 30, "pharmacy": 1441}, {"minutes": 30, "exit": 5}, {}])
def test_impossible_times_are_refused(values):
    with pytest.raises(ValidationError):
        WaitingTimes(**values)


def test_only_hospital_admins_see_and_change_them():
    everyone = ("doctor", "nurse", "receptionist", "pharmacist", "lab_technician", "billing_officer", "operations_manager", "auditor", "hospital_admin")
    for method in ("GET", "PUT"):
        assert [r for r in everyone if _allowed(method, "/api/v1/routing/waiting-times", r)] == ["hospital_admin"]


def test_two_admins_saving_at_once_leave_one_setting(tenant):  # noqa: F811
    async def both():
        engine = _engine(tenant[0])
        make = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

        async def one(lab):
            async with make() as s:
                return await api.save_waiting_times(WaitingTimes(minutes=20, lab=lab), session=s, current_user=_user(tenant, "hospital_admin"), facility_id=tenant[1])
        try:
            await asyncio.gather(*(one(lab) for lab in (50, 60, 70)))
        finally:
            await engine.dispose()
    _run(both())
    rows = _rows(tenant)
    assert set(rows) == {(tenant[1], None), (tenant[1], "LAB")} and rows[(tenant[1], "LAB")] in {50, 60, 70}


def test_migration_0151_forward_and_back(tenant):  # noqa: F811
    schema = f"r051_{uuid.uuid4().hex[:8]}"
    hospital = _run(_register(schema))
    try:
        _alembic(schema, "upgrade", "head")
        [facility] = _run(_fetch(schema, "SELECT id FROM facilities WHERE is_default"))
        row = f"INSERT INTO {TABLE} (id, tenant_id, facility_id, destination, presentation_window_minutes) VALUES (:i, :t, :f, :d, 15)"
        for f, d in ((None, None), (facility["id"], None), (facility["id"], "LAB")):
            _run(_exec(schema, row, i=uuid.uuid4(), t=hospital, f=f, d=d))
        for f, d in ((None, None), (facility["id"], None), (facility["id"], "LAB"), (facility["id"], "EXIT"), (None, "LAB")):
            with pytest.raises(Exception, match="uq_patient_route_config|ck_patient_route_config"):
                _run(_exec(schema, row, i=uuid.uuid4(), t=hospital, f=f, d=d))
        _alembic(schema, "downgrade", "0150")
        assert len(_run(_fetch(schema, f"SELECT id FROM {TABLE}"))) == 2       # the two that the earlier version knows
        _alembic(schema, "upgrade", "head")
    finally:
        _run(_drop(schema))
