"""
A-07 — Appointment model extension.

Acceptance criteria:
  * existing appointment tests pass unchanged;
  * new fields round-trip through the API;
  * listing 200 appointments issues a constant number of queries.

Also: migration maps the old ``type`` (walkin|phone|online) to ``channel``/``appt_type``,
``appointment_status_history`` records every status change (from, to, actor, reason, at),
cancel records reason/actor/time, the duplicated slot helpers are gone from the API module.
"""
import uuid
from datetime import date, datetime, time, timedelta, timezone

import pytest
from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import event, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.services.tenant_provisioning import run_tenant_migrations_sync
from tests.test_facilities_a06 import (
    _IST, _alembic, _drop, _engine, _exec, _fetch, _columns, _register, _run,
)


# ── migration: old type → channel / appt_type ─────────────────────────────────

def test_migration_maps_legacy_type_and_is_reversible():
    schema = f"a07m_{uuid.uuid4().hex[:8]}"
    _run(_register(schema))
    try:
        _alembic(schema, "upgrade", "0100")
        patient, doctor = uuid.uuid4(), uuid.uuid4()
        _run(_exec(schema, "INSERT INTO patients (id, uhid, first_name, last_name, gender, phone)"
                           " VALUES (:p, 'M-1', 'A', 'B', 'female', '9000000007')", p=patient))
        _run(_exec(schema, "INSERT INTO doctors (id, user_id, full_name, specialization)"
                           " VALUES (:d, :u, 'Dr M', 'GM')", d=doctor, u=uuid.uuid4()))
        facility = _run(_fetch(schema, "SELECT id FROM facilities"))[0]["id"]
        slot = datetime(2026, 1, 5, 4, 30, tzinfo=timezone.utc)
        ids = {}
        for legacy in ("walkin", "phone", "online"):
            ids[legacy] = uuid.uuid4()
            _run(_exec(schema, "INSERT INTO appointments (id, patient_id, uhid, doctor_id, slot_time, type, status,"
                               " facility_id) VALUES (:a, :p, 'M-1', :d, :s, :t, 'scheduled', :f)",
                       a=ids[legacy], p=patient, d=doctor, s=slot, t=legacy, f=facility))

        _alembic(schema, "upgrade", "head")
        rows = {r["id"]: r for r in _run(_fetch(schema,
                "SELECT id, type, channel, appt_type, slot_kind, original_slot_time, expected_time, hold_expires_at,"
                " cancelled_at FROM appointments"))}
        assert {k: (rows[v]["channel"], rows[v]["appt_type"]) for k, v in ids.items()} == {
            "walkin": ("desk", "walkin"), "phone": ("phone", "opd"), "online": ("web", "opd")}
        for row in rows.values():
            assert row["slot_kind"] == "slot"
            assert row["original_slot_time"] == slot
            assert row["expected_time"] is None and row["hold_expires_at"] is None and row["cancelled_at"] is None
        assert _run(_columns(schema, "appointment_status_history")) >= {
            "id", "appointment_id", "from_status", "to_status", "actor_user_id", "reason", "changed_at"}

        for column, value in (("channel", "fax"), ("appt_type", "ipd"), ("slot_kind", "extra")):
            with pytest.raises(IntegrityError):
                _run(_exec(schema, f"UPDATE appointments SET {column} = :v", v=value))
        with pytest.raises(IntegrityError):
            _run(_exec(schema, "UPDATE appointments SET channel = NULL"))

        _alembic(schema, "downgrade", "0100")
        assert not ({"channel", "appt_type", "slot_kind", "hold_expires_at"} & _run(_columns(schema, "appointments")))
        assert not _run(_columns(schema, "appointment_status_history"))
        assert _run(_fetch(schema, "SELECT count(*) AS n FROM appointments"))[0]["n"] == 3
        _alembic(schema, "upgrade", "head")
        assert _run(_fetch(schema, "SELECT channel FROM appointments WHERE id = :a", a=ids["online"])) == [
            {"channel": "web"}]
    finally:
        _run(_drop(schema))


# ── API on a migrated tenant ──────────────────────────────────────────────────

@pytest.fixture(scope="module")
def tenant():
    schema = f"a07_{uuid.uuid4().hex[:8]}"
    tenant_id = _run(_register(schema))
    try:
        run_tenant_migrations_sync(schema)
        yield schema, tenant_id
    finally:
        _run(_drop(schema))


def _user(schema, role="receptionist"):
    return {"sub": str(uuid.uuid4()), "role": role, "tenant_schema": schema}


async def _call(schema: str, fn, *args, **kwargs):
    engine = _engine(schema)
    try:
        async with async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)() as s:
            return await fn(*args, session=s, **kwargs)
    finally:
        await engine.dispose()


def _future_day(weekday: int = 0) -> date:
    earliest = datetime.now(_IST).date() + timedelta(days=14)
    return earliest + timedelta(days=(weekday - earliest.weekday()) % 7)


def _doctor_with_schedule(schema, day: date, capacity: int = 1) -> uuid.UUID:
    doctor_id = uuid.uuid4()
    _run(_exec(schema, "INSERT INTO doctors (id, user_id, full_name, specialization)"
                       " VALUES (:d, :u, 'Dr A07', 'GM')", d=doctor_id, u=uuid.uuid4()))
    _run(_exec(schema, "INSERT INTO doctor_schedules (id, doctor_id, weekday, start_time, end_time,"
                       " slot_duration_minutes, capacity, is_active, effective_from, effective_to, facility_id)"
                       " VALUES (:s, :d, :w, '09:00', '12:00', 30, :c, true, :day, :day,"
                       " (SELECT id FROM facilities WHERE is_default))",
               s=uuid.uuid4(), d=doctor_id, w=day.weekday(), c=capacity, day=day))
    return doctor_id


def _patient(schema) -> uuid.UUID:
    patient_id = uuid.uuid4()
    _run(_exec(schema, "INSERT INTO patients (id, uhid, first_name, last_name, gender, phone)"
                       " VALUES (:p, :u, 'Test', 'Patient', 'female', '9000000008')",
               p=patient_id, u=f"A7-{uuid.uuid4().hex[:8]}"))
    return patient_id


def _slot(day: date, hour: int, minute: int = 0) -> datetime:
    return datetime.combine(day, time(hour, minute), tzinfo=_IST).astimezone(timezone.utc)


def _book(schema, user, **payload):
    from app.api.v1.appointments import book_appointment
    from app.schemas.appointment import AppointmentCreate

    return _run(_call(schema, book_appointment, AppointmentCreate(**payload), current_user=user))


def test_new_fields_round_trip_through_the_api(tenant):
    from app.api.v1.appointments import get_appointment, list_appointments

    schema, _ = tenant
    day = _future_day(1)
    doctor_id = _doctor_with_schedule(schema, day, capacity=3)
    user = _user(schema)

    app_booking = _book(schema, user, patient_id=_patient(schema), doctor_id=doctor_id, slot_time=_slot(day, 9),
                        channel="app", appt_type="tele")
    assert (app_booking.channel, app_booking.appt_type, app_booking.type) == ("app", "tele", "online")
    assert app_booking.slot_kind == "slot"
    assert app_booking.original_slot_time == _slot(day, 9)
    assert app_booking.hold_expires_at is None and app_booking.expected_time is None
    assert app_booking.disruption_id is None
    assert app_booking.cancel_reason is None and app_booking.cancelled_by is None and app_booking.cancelled_at is None

    legacy = _book(schema, user, patient_id=_patient(schema), doctor_id=doctor_id, slot_time=_slot(day, 9),
                   type="walkin")                                     # old clients send only `type`
    assert (legacy.channel, legacy.appt_type, legacy.type) == ("desk", "walkin", "walkin")
    default = _book(schema, user, patient_id=_patient(schema), doctor_id=doctor_id, slot_time=_slot(day, 9))
    assert (default.channel, default.appt_type, default.type) == ("phone", "opd", "phone")

    fetched = _run(_call(schema, get_appointment, app_booking.id, _=user))
    assert fetched.model_dump() == app_booking.model_dump()
    listed = _run(_call(schema, list_appointments, appt_date=day, doctor_id=doctor_id, patient_id=None,
                        appt_status=None, _=user))
    assert {a.id: (a.channel, a.appt_type) for a in listed} == {
        app_booking.id: ("app", "tele"), legacy.id: ("desk", "walkin"), default.id: ("phone", "opd")}
    assert {a.patient_name for a in listed} == {"Test Patient"} and {a.doctor_name for a in listed} == {"Dr A07"}


@pytest.mark.parametrize("payload", [
    {"channel": "fax"},
    {"appt_type": "ipd"},
    {"type": "carrier-pigeon"},
])
def test_create_rejects_unknown_channel_and_type(payload):
    from app.schemas.appointment import AppointmentCreate

    with pytest.raises(ValidationError):
        AppointmentCreate(patient_id=uuid.uuid4(), doctor_id=uuid.uuid4(),
                          slot_time=datetime.now(timezone.utc), **payload)


def test_clients_cannot_set_server_owned_fields():
    from app.schemas.appointment import AppointmentCreate

    created = AppointmentCreate(patient_id=uuid.uuid4(), doctor_id=uuid.uuid4(), slot_time=datetime.now(timezone.utc),
                                slot_kind="overflow", status="held", hold_expires_at=datetime.now(timezone.utc))
    assert not {"slot_kind", "status", "hold_expires_at"} & set(created.model_dump())


def test_status_history_and_cancel_details(tenant):
    from app.api.v1.appointments import (
        appointment_status_history, cancel_appointment, checkin_appointment, reschedule_appointment,
    )
    from app.schemas.appointment import AppointmentCancel, AppointmentReschedule, CheckInBody

    schema, _ = tenant
    day = _future_day(2)
    doctor_id = _doctor_with_schedule(schema, day)
    booker, canceller = _user(schema), _user(schema, "hospital_admin")
    facility = _run(_fetch(schema, "SELECT id FROM facilities WHERE is_default"))[0]["id"]

    appt = _book(schema, booker, patient_id=_patient(schema), doctor_id=doctor_id, slot_time=_slot(day, 10))
    moved = _run(_call(schema, reschedule_appointment, appt.id, AppointmentReschedule(slot_time=_slot(day, 11)),
                       current_user=booker))
    assert moved.slot_time == _slot(day, 11)
    assert moved.original_slot_time == _slot(day, 10)                 # first booked slot is kept

    cancelled = _run(_call(schema, cancel_appointment, appt.id, AppointmentCancel(reason="Patient travelling"),
                           current_user=canceller))
    assert cancelled.status == "cancelled"
    assert cancelled.cancel_reason == "Patient travelling"
    assert cancelled.cancelled_by == uuid.UUID(canceller["sub"])
    assert cancelled.cancelled_at is not None

    history = _run(_call(schema, appointment_status_history, appt.id, _=booker))
    assert [(h.from_status, h.to_status) for h in history] == [(None, "scheduled"), ("scheduled", "cancelled")]
    assert history[0].actor_user_id == uuid.UUID(booker["sub"])
    assert history[1].actor_user_id == uuid.UUID(canceller["sub"])
    assert history[1].reason == "Patient travelling"
    assert history[0].changed_at <= history[1].changed_at

    # cancel without a body still works (the current frontend sends `{}`)
    other = _book(schema, booker, patient_id=_patient(schema), doctor_id=doctor_id, slot_time=_slot(day, 9))
    assert _run(_call(schema, cancel_appointment, other.id, None, current_user=booker)).cancel_reason is None

    # check-in records scheduled → checked_in
    third = _book(schema, booker, patient_id=_patient(schema), doctor_id=doctor_id, slot_time=_slot(day, 9, 30))
    _run(_call(schema, checkin_appointment, third.id, CheckInBody(), current_user=booker, facility_id=facility))
    history = _run(_call(schema, appointment_status_history, third.id, _=booker))
    assert [(h.from_status, h.to_status) for h in history] == [(None, "scheduled"), ("scheduled", "checked_in")]

    with pytest.raises(HTTPException) as missing:
        _run(_call(schema, appointment_status_history, uuid.uuid4(), _=booker))
    assert missing.value.status_code == 404


def test_cancel_reason_is_length_limited():
    from app.schemas.appointment import AppointmentCancel

    with pytest.raises(ValidationError):
        AppointmentCancel(reason="x" * 501)


# ── acceptance: list issues a constant number of queries ─────────────────────

async def _list_query_count(schema: str, day: date, doctor_ids: list[uuid.UUID]) -> tuple[int, int]:
    from app.api.v1.appointments import list_appointments

    engine = _engine(schema)
    statements: list[str] = []

    def _count(conn, cursor, statement, *args):
        statements.append(statement)

    try:
        async with async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)() as s:
            await s.execute(text("SELECT 1"))                         # connect first; count only the list call
            event.listen(engine.sync_engine, "before_cursor_execute", _count)
            rows = await list_appointments(appt_date=day, doctor_id=None, patient_id=None, appt_status=None,
                                           session=s, _=_user(schema))
            event.remove(engine.sync_engine, "before_cursor_execute", _count)
    finally:
        await engine.dispose()
    assert all(r.patient_name == "Test Patient" and r.doctor_name for r in rows)
    return len(rows), len(statements)


def _bulk_appointments(schema, day: date, count: int, hour: int) -> list[uuid.UUID]:
    doctors = [uuid.uuid4() for _ in range(5)]
    for doctor_id in doctors:
        _run(_exec(schema, "INSERT INTO doctors (id, user_id, full_name, specialization)"
                           " VALUES (:d, :u, 'Dr Bulk', 'GM')", d=doctor_id, u=uuid.uuid4()))
    for n in range(count):
        patient_id = _patient(schema)
        _run(_exec(schema, "INSERT INTO appointments (id, patient_id, uhid, doctor_id, slot_time, type, channel,"
                           " appt_type, status, facility_id) VALUES (:a, :p, 'B', :d, :s, 'phone', 'phone', 'opd',"
                           " 'scheduled', (SELECT id FROM facilities WHERE is_default))",
                   a=uuid.uuid4(), p=patient_id, d=doctors[n % len(doctors)], s=_slot(day, hour, n % 60)))
    return doctors


def test_listing_200_appointments_uses_a_constant_number_of_queries(tenant):
    schema, _ = tenant
    small_day, big_day = _future_day(3), _future_day(4)
    _bulk_appointments(schema, small_day, 5, 10)
    _bulk_appointments(schema, big_day, 200, 10)

    small_rows, small_queries = _run(_list_query_count(schema, small_day, []))
    big_rows, big_queries = _run(_list_query_count(schema, big_day, []))
    assert (small_rows, big_rows) == (5, 200)
    assert big_queries == small_queries
    assert big_queries <= 6  # the hospital's day, for the ages (HMS-R034), and what was paid while booking (HMS-R047)


def test_list_date_filter_covers_the_whole_local_day(tenant):
    """The old filter stopped at 23:00 IST; a 23:30 local appointment belongs to that day."""
    from app.api.v1.appointments import list_appointments

    schema, _ = tenant
    day = _future_day(5)
    doctor_id = uuid.uuid4()
    _run(_exec(schema, "INSERT INTO doctors (id, user_id, full_name, specialization)"
                       " VALUES (:d, :u, 'Dr Late', 'GM')", d=doctor_id, u=uuid.uuid4()))
    times = {"early": _slot(day, 0, 0), "late": _slot(day, 23, 30), "next": _slot(day + timedelta(days=1), 0, 0)}
    for label, slot in times.items():
        _run(_exec(schema, "INSERT INTO appointments (id, patient_id, uhid, doctor_id, slot_time, type, channel,"
                           " appt_type, status, notes, facility_id) VALUES (:a, :p, 'L', :d, :s, 'phone', 'phone',"
                           " 'opd', 'scheduled', :n, (SELECT id FROM facilities WHERE is_default))",
                   a=uuid.uuid4(), p=_patient(schema), d=doctor_id, s=slot, n=label))
    rows = _run(_call(schema, list_appointments, appt_date=day, doctor_id=doctor_id, patient_id=None,
                      appt_status=None, _=_user(schema)))
    assert sorted(r.notes for r in rows) == ["early", "late"]


def test_duplicated_slot_helpers_are_removed_from_the_api_module():
    from app.api.v1 import appointments

    for name in ("_doctor_slot_times", "_slot_generator", "_resolve_active_schedule_rows", "_IST"):
        assert not hasattr(appointments, name), name
