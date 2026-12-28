"""
A-03 — Transactional outbox.

Acceptance criteria:
  * Booking writes exactly one `appointment.booked` event; a rolled-back booking
    writes none (real PostgreSQL, tenant schema migrated by Alembic).
  * Payload contains IDs only plus non-sensitive fields (no phone, no name).

Also covers: `emit_event` never flushes or commits; events for reschedule,
cancel, check-in, visit closed and invoice paid; the 0098 table shape.
"""
import asyncio
import json
import uuid
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch
from zoneinfo import ZoneInfo

import pytest
from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.core.config import settings
from app.models.tenant.outbox_event import OutboxEvent
from app.services.outbox import (
    EventType,
    SensitivePayloadError,
    emit_event,
    emit_invoice_paid,
)
from app.services.tenant_provisioning import run_tenant_migrations_sync

PG_URL = settings.DATABASE_URL
_IST = ZoneInfo("Asia/Kolkata")

PATIENT_FIRST, PATIENT_LAST, PATIENT_PHONE = "Outboxfirst", "Outboxlast", "9000000001"


def _run(coro):
    return asyncio.run(coro)


# ── emit_event unit behaviour ─────────────────────────────────────────────────

def _fake_session():
    session = MagicMock(spec=AsyncSession)
    session.added = []
    session.add.side_effect = session.added.append
    return session


def test_emit_event_adds_row_and_never_flushes_or_commits():
    session = _fake_session()
    appt = SimpleNamespace(id=uuid.uuid4())

    event = emit_event(session, EventType.APPOINTMENT_BOOKED, ("appointment", appt.id), {
        "appointment_id": appt.id,
        "slot_time": datetime(2026, 12, 1, 4, 0, tzinfo=timezone.utc),
        "amount": Decimal("150.00"),
    })

    assert session.added == [event]
    session.flush.assert_not_called()
    session.commit.assert_not_called()
    assert isinstance(event, OutboxEvent)
    assert event.status == "pending" and event.attempts == 0
    assert event.aggregate_type == "appointment" and event.aggregate_id == appt.id
    assert event.payload == {
        "appointment_id": str(appt.id),
        "slot_time": "2026-12-01T04:00:00+00:00",
        "amount": "150.00",
    }
    json.dumps(event.payload)  # JSON-serialisable


def test_aggregate_type_is_derived_from_orm_class():
    from app.models.tenant.invoice import Invoice

    invoice = Invoice(id=uuid.uuid4())
    event = emit_event(_fake_session(), EventType.INVOICE_PAID, invoice, {})
    assert (event.aggregate_type, event.aggregate_id) == ("invoice", invoice.id)


def test_emit_event_requires_an_assigned_aggregate_id():
    with pytest.raises(ValueError):
        emit_event(_fake_session(), EventType.VISIT_CLOSED, ("visit", None), {})


@pytest.mark.parametrize("payload", [
    {"patient_name": "x"},
    {"name": "x"},
    {"first_name": "x"},
    {"phone": "x"},
    {"patient_phone": "x"},
    {"mobile_number": "x"},
    {"email": "x"},
    {"aadhaar_number": "x"},
    {"uhid": "x"},
    {"dob": "x"},
    {"otp": "x"},
    {"nested": {"doctor_name": "x"}},
    {"items": [{"address": "x"}]},
])
def test_emit_event_rejects_sensitive_payload_keys(payload):
    session = _fake_session()
    with pytest.raises(SensitivePayloadError):
        emit_event(session, EventType.APPOINTMENT_BOOKED, ("appointment", uuid.uuid4()), payload)
    assert session.added == []


# ── Visit closed (central workflow service) ───────────────────────────────────

@pytest.mark.asyncio
async def test_visit_closed_event_only_on_transition_to_closed():
    from app.services.visit_workflow import VisitStatus, VisitTransitionSource, VisitWorkflowService

    session = _fake_session()
    visit = SimpleNamespace(
        id=uuid.uuid4(), patient_id=uuid.uuid4(), doctor_id=uuid.uuid4(), department_id=None,
        appointment_id=None, status=VisitStatus.IN_CONSULTATION.value,
    )
    await VisitWorkflowService.transition(session, visit, VisitStatus.CONSULTATION_COMPLETED, None,
                                          VisitTransitionSource.DOCTOR)
    assert not [o for o in session.added if isinstance(o, OutboxEvent)]

    await VisitWorkflowService.transition(session, visit, VisitStatus.CLOSED, None, VisitTransitionSource.DOCTOR)
    events = [o for o in session.added if isinstance(o, OutboxEvent)]
    assert [e.event_type for e in events] == [EventType.VISIT_CLOSED]
    assert events[0].aggregate_type == "visit" and events[0].aggregate_id == visit.id
    assert events[0].payload["visit_id"] == str(visit.id)
    assert events[0].payload["closed_at"] == visit.closed_at.isoformat()


# ── Invoice paid ──────────────────────────────────────────────────────────────

def _invoice(total="500.00", paid="0"):
    from app.models.tenant.invoice import Invoice

    return Invoice(
        id=uuid.uuid4(), visit_id=uuid.uuid4(), uhid="U-1", line_items=[], subtotal=Decimal(total),
        discount=Decimal("0"), tax=Decimal("0"), total=Decimal(total), paid_amount=Decimal(paid),
        status="pending", source="consultation",
    )


@pytest.mark.asyncio
async def test_invoice_paid_event_only_when_payment_completes_invoice():
    from app.api.v1.billing import _record_payment
    from app.schemas.invoice import InvoicePayment

    invoice = _invoice()
    session = _billing_session(invoice)
    session.get = AsyncMock(return_value=None)
    user = {"sub": str(uuid.uuid4()), "role": "billing_officer", "tenant_schema": "t"}

    await _record_payment(invoice, InvoicePayment(amount=200, payment_method="cash"), session, user)
    assert invoice.status == "partially_paid"
    assert not [o for o in session.added if isinstance(o, OutboxEvent)]

    await _record_payment(invoice, InvoicePayment(amount=300, payment_method="upi"), session, user)
    assert invoice.status == "paid"
    events = [o for o in session.added if isinstance(o, OutboxEvent)]
    assert [e.event_type for e in events] == [EventType.INVOICE_PAID]
    assert events[0].payload["invoice_id"] == str(invoice.id)
    assert events[0].payload["visit_id"] == str(invoice.visit_id)
    assert Decimal(events[0].payload["total"]) == Decimal("500.00")
    assert "uhid" not in events[0].payload


def _billing_session(invoice):
    session = _fake_session()
    session.get = AsyncMock(return_value=invoice)
    # A-14: no earlier payment with this transaction reference. A-16: the cashier's open shift.
    from types import SimpleNamespace
    shift = SimpleNamespace(id=uuid.uuid4(), user_id=uuid.uuid4())

    async def _scalar(stmt, *_a, **_k):
        sql = str(stmt)
        if "cashier_shifts" in sql:
            return shift
        if "FROM invoices" in sql and "FOR UPDATE" in sql:  # A-50: the invoice is loaded locked
            return invoice
        return None
    session.scalar = _scalar
    session.commit = AsyncMock()
    session.refresh = AsyncMock()
    return session


@pytest.mark.asyncio
@patch("app.api.v1.billing.ws_manager")
async def test_desk_cash_payment_emits_one_invoice_paid(ws):
    from app.api.v1.billing import admit_patient_manually

    ws.broadcast = AsyncMock()
    invoice = _invoice()
    session = _billing_session(invoice)
    user = {"sub": str(uuid.uuid4()), "role": "receptionist", "tenant_schema": "t"}

    await admit_patient_manually(invoice.id, session=session, current_user=user)
    await admit_patient_manually(invoice.id, session=session, current_user=user)  # already paid: no-op

    events = [o for o in session.added if isinstance(o, OutboxEvent)]
    assert [e.event_type for e in events] == [EventType.INVOICE_PAID]
    assert events[0].payload["payment_method"] == "cash"


@pytest.mark.asyncio
@patch("app.api.v1.billing.ws_manager")
@patch("app.api.v1.billing.fetch_order_payments", return_value={"id": "pay_test", "method": "upi"})
@patch("app.api.v1.billing.tenant_razorpay_keys", new_callable=AsyncMock)
async def test_razorpay_sync_emits_one_invoice_paid(keys, _fetch, ws):
    from app.api.v1.billing import sync_razorpay_payment
    from app.services.razorpay_keys import RazorpayKeys

    keys.return_value = RazorpayKeys(key_id="rzp_test_t", key_secret="secret")  # the hospital's own keys

    ws.broadcast = AsyncMock()
    invoice = _invoice()
    invoice.razorpay_order_id = "order_test"
    session = _billing_session(invoice)
    user = {"sub": str(uuid.uuid4()), "role": "receptionist", "tenant_schema": "t"}

    await sync_razorpay_payment(invoice.id, session=session, current_user=user)
    await sync_razorpay_payment(invoice.id, session=session, current_user=user)  # already paid: no-op

    events = [o for o in session.added if isinstance(o, OutboxEvent)]
    assert [e.event_type for e in events] == [EventType.INVOICE_PAID]
    assert events[0].payload["payment_method"] == "upi"
    assert _fetch.call_args.kwargs == {"order_id": "order_test", "key_id": "rzp_test_t", "key_secret": "secret"}


def test_emit_invoice_paid_payload_has_no_personal_data():
    invoice = _invoice(paid="500.00")
    invoice.status, invoice.payment_method = "paid", "cash"
    invoice.paid_at = datetime.now(timezone.utc)
    event = emit_invoice_paid(_fake_session(), invoice)
    assert set(event.payload) == {
        "invoice_id", "visit_id", "source", "total", "paid_amount", "payment_method", "paid_at",
    }


# ── PostgreSQL: table shape and booking transaction ───────────────────────────

async def _register_tenant(schema: str) -> None:
    engine = create_async_engine(PG_URL)
    async with engine.begin() as conn:
        await conn.execute(text(f'CREATE SCHEMA "{schema}"'))
        await conn.execute(
            text("INSERT INTO public.tenants (id, schema_name, hospital_name, contact_email, is_active, display_token,"
                 " created_at, updated_at) VALUES (:id, :s, 'A03 Test', :e, true, :dt, now(), now())"),
            {"id": uuid.uuid4(), "s": schema, "e": f"{schema}@example.test", "dt": uuid.uuid4().hex},
        )
    await engine.dispose()


async def _drop_tenant(schema: str) -> None:
    engine = create_async_engine(PG_URL)
    async with engine.begin() as conn:
        await conn.execute(text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))
        await conn.execute(text("DELETE FROM public.tenants WHERE schema_name = :s"), {"s": schema})
    await engine.dispose()


@pytest.fixture(scope="module")
def tenant_schema():
    schema = f"a03_{uuid.uuid4().hex[:8]}"
    _run(_register_tenant(schema))
    try:
        run_tenant_migrations_sync(schema)
        yield schema
    finally:
        _run(_drop_tenant(schema))


def _engine(schema: str):
    return create_async_engine(PG_URL, connect_args={"server_settings": {"search_path": f"{schema},public"}})


async def _fetch(schema: str, sql: str, **params):
    engine = _engine(schema)
    async with engine.connect() as conn:
        rows = (await conn.execute(text(sql), params)).mappings().all()
    await engine.dispose()
    return rows


def test_outbox_table_created_by_migration(tenant_schema):
    cols = _run(_fetch(
        tenant_schema,
        "SELECT column_name, data_type, is_nullable FROM information_schema.columns "
        "WHERE table_schema = :s AND table_name = 'outbox_events'", s=tenant_schema,
    ))
    by_name = {c["column_name"]: c for c in cols}
    assert set(by_name) == {
        "id", "event_type", "aggregate_type", "aggregate_id", "payload", "created_at", "available_at",
        "attempts", "last_error", "processed_at", "status",
    }
    assert by_name["payload"]["data_type"] == "jsonb"
    assert by_name["created_at"]["data_type"] == "timestamp with time zone"
    assert by_name["available_at"]["data_type"] == "timestamp with time zone"
    assert by_name["processed_at"]["is_nullable"] == "YES"

    async def _bad_status():
        engine = _engine(tenant_schema)
        try:
            async with engine.begin() as conn:
                await conn.execute(text(
                    "INSERT INTO outbox_events (id, event_type, aggregate_type, aggregate_id, payload, status) "
                    "VALUES (gen_random_uuid(), 'x', 'x', gen_random_uuid(), '{}', 'bogus')"
                ))
        finally:
            await engine.dispose()

    with pytest.raises(Exception, match="ck_outbox_events_status"):
        _run(_bad_status())


def _future_monday() -> date:
    earliest = datetime.now(_IST).date() + timedelta(days=14)
    return earliest + timedelta(days=(0 - earliest.weekday()) % 7)


def _slot(day: date, hour: int) -> datetime:
    return datetime.combine(day, time(hour, 0), tzinfo=_IST).astimezone(timezone.utc)


async def _seed(schema: str, capacity: int = 1):
    from app.models.tenant.doctor import Doctor
    from app.models.tenant.doctor_schedule import DoctorSchedule
    from app.models.tenant.patient import Patient

    day = _future_monday()
    patient = Patient(id=uuid.uuid4(), uhid=f"A03-{uuid.uuid4().hex[:8]}", first_name=PATIENT_FIRST,
                      last_name=PATIENT_LAST, gender="female", phone=PATIENT_PHONE)
    doctor = Doctor(id=uuid.uuid4(), user_id=uuid.uuid4(), full_name="Dr. Outbox", specialization="GM",
                    consultation_fee=0)
    schedule = DoctorSchedule(id=uuid.uuid4(), doctor_id=doctor.id, weekday=day.weekday(), start_time=time(9, 0),
                              end_time=time(12, 0), slot_duration_minutes=60, capacity=capacity,
                              effective_from=day, effective_to=day, is_active=True,
                              facility_id=await _default_facility_async(schema))
    engine = _engine(schema)
    async with async_sessionmaker(engine, expire_on_commit=False)() as s:
        s.add_all([patient, doctor])
        await s.flush()
        s.add(schedule)
        await s.commit()
    await engine.dispose()
    return patient, doctor, day


async def _default_facility_async(schema: str) -> uuid.UUID:
    """The tenant's default facility (A-06: facility_id columns reference facilities)."""
    rows = await _fetch(schema, "SELECT id FROM facilities WHERE is_default")
    return rows[0]["id"]


def _user(schema: str) -> dict:
    return {"sub": str(uuid.uuid4()), "role": "receptionist", "tenant_schema": schema,
            "facility_id": str(_run(_default_facility_async(schema)))}


async def _call(schema: str, fn, *args, fail_commit: bool = False, **kwargs):
    """Run an endpoint function with a real tenant session; optionally make COMMIT fail."""
    engine = _engine(schema)
    try:
        async with async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)() as s:
            if fail_commit:
                async def _failing_commit():
                    await s.flush()  # the event row reaches the database inside the transaction ...
                    raise RuntimeError("simulated failure before COMMIT")
                s.commit = _failing_commit
            try:
                return await fn(*args, session=s, **kwargs)
            except BaseException:
                await s.rollback()  # ... and is discarded with it
                raise
    finally:
        await engine.dispose()


async def _events(schema: str, aggregate_id: uuid.UUID | None = None):
    sql = "SELECT * FROM outbox_events"
    if aggregate_id is not None:
        return await _fetch(schema, sql + " WHERE aggregate_id = :a ORDER BY created_at", a=aggregate_id)
    return await _fetch(schema, sql + " ORDER BY created_at")


def _assert_no_personal_data(payload: dict) -> None:
    blob = json.dumps(payload)
    for value in (PATIENT_FIRST, PATIENT_LAST, PATIENT_PHONE, "Dr. Outbox"):
        assert value not in blob


def test_booking_writes_exactly_one_booked_event(tenant_schema):
    from app.api.v1.appointments import book_appointment
    from app.schemas.appointment import AppointmentCreate

    patient, doctor, day = _run(_seed(tenant_schema))
    result = _run(_call(
        tenant_schema, book_appointment,
        AppointmentCreate(patient_id=patient.id, doctor_id=doctor.id, slot_time=_slot(day, 9), type="phone"),
        current_user=_user(tenant_schema),
    ))

    events = _run(_events(tenant_schema, result.id))
    assert [e["event_type"] for e in events] == [EventType.APPOINTMENT_BOOKED]
    event = events[0]
    assert event["aggregate_type"] == "appointment" and event["status"] == "pending"
    assert event["attempts"] == 0 and event["processed_at"] is None
    payload = event["payload"]
    assert payload["appointment_id"] == str(result.id)
    assert payload["patient_id"] == str(patient.id)
    assert payload["doctor_id"] == str(doctor.id)
    assert payload["status"] == "scheduled"
    _assert_no_personal_data(payload)


def test_rolled_back_booking_writes_no_event(tenant_schema):
    from app.api.v1.appointments import book_appointment
    from app.schemas.appointment import AppointmentCreate

    patient, doctor, day = _run(_seed(tenant_schema))
    before = len(_run(_events(tenant_schema)))
    with pytest.raises(RuntimeError, match="simulated failure"):
        _run(_call(
            tenant_schema, book_appointment,
            AppointmentCreate(patient_id=patient.id, doctor_id=doctor.id, slot_time=_slot(day, 10), type="phone"),
            current_user=_user(tenant_schema), fail_commit=True,
        ))
    assert len(_run(_events(tenant_schema))) == before
    assert not _run(_fetch(tenant_schema, "SELECT id FROM appointments WHERE patient_id = :p", p=patient.id))
    # A-05: the confirmation is queued in the same transaction, so it is rolled back too
    assert not _run(_fetch(tenant_schema, "SELECT id FROM notifications WHERE patient_id = :p", p=patient.id))


def test_rejected_booking_writes_no_event(tenant_schema):
    from app.api.v1.appointments import book_appointment
    from app.schemas.appointment import AppointmentCreate

    patient, doctor, day = _run(_seed(tenant_schema, capacity=1))
    body = AppointmentCreate(patient_id=patient.id, doctor_id=doctor.id, slot_time=_slot(day, 11), type="phone")
    _run(_call(tenant_schema, book_appointment, body, current_user=_user(tenant_schema)))
    before = len(_run(_events(tenant_schema)))
    with pytest.raises(HTTPException) as exc:
        _run(_call(tenant_schema, book_appointment, body, current_user=_user(tenant_schema)))
    assert exc.value.status_code == 409
    assert len(_run(_events(tenant_schema))) == before


def test_reschedule_cancel_and_checkin_events(tenant_schema):
    from app.api.v1.appointments import (
        book_appointment, cancel_appointment, checkin_appointment, reschedule_appointment,
    )
    from app.schemas.appointment import AppointmentCreate, AppointmentReschedule, CheckInBody

    patient, doctor, day = _run(_seed(tenant_schema, capacity=2))
    user = _user(tenant_schema)
    first = _run(_call(tenant_schema, book_appointment, AppointmentCreate(
        patient_id=patient.id, doctor_id=doctor.id, slot_time=_slot(day, 9), type="phone"), current_user=user))
    second = _run(_call(tenant_schema, book_appointment, AppointmentCreate(
        patient_id=patient.id, doctor_id=doctor.id, slot_time=_slot(day, 10), type="phone"), current_user=user))

    _run(_call(tenant_schema, reschedule_appointment, first.id,
               AppointmentReschedule(slot_time=_slot(day, 11)), current_user=user))
    _run(_call(tenant_schema, cancel_appointment, second.id, current_user=user))

    first_events = _run(_events(tenant_schema, first.id))
    assert [e["event_type"] for e in first_events] == [EventType.APPOINTMENT_BOOKED, EventType.APPOINTMENT_RESCHEDULED]
    resched = first_events[1]["payload"]
    assert datetime.fromisoformat(resched["previous_slot_time"]) == _slot(day, 9)
    assert datetime.fromisoformat(resched["slot_time"]) == _slot(day, 11)

    second_events = _run(_events(tenant_schema, second.id))
    assert [e["event_type"] for e in second_events] == [EventType.APPOINTMENT_BOOKED, EventType.APPOINTMENT_CANCELLED]
    assert second_events[1]["payload"]["previous_status"] == "scheduled"
    assert second_events[1]["payload"]["status"] == "cancelled"

    result = _run(_call(tenant_schema, checkin_appointment, first.id, CheckInBody(), current_user=user,
                        facility_id=uuid.UUID(user["facility_id"])))
    first_events = _run(_events(tenant_schema, first.id))
    assert [e["event_type"] for e in first_events][-1] == EventType.APPOINTMENT_CHECKED_IN
    assert sum(e["event_type"] == EventType.APPOINTMENT_CHECKED_IN for e in first_events) == 1
    checkin = first_events[-1]["payload"]
    assert checkin["visit_id"] == str(result.visit_id)
    assert checkin["token_id"] == str(result.token_id)
    for event in first_events + second_events:
        _assert_no_personal_data(event["payload"])
