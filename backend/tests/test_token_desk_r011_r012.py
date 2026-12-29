"""HMS-R011: cancelling or moving a token carries the visit, appointment and bill along.
HMS-R012: one submission gives one token; a second open visit needs a reason."""
import asyncio
import uuid
from decimal import Decimal as D

import pytest
from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.api.v1.appointments import cancel_appointment
from app.api.v1.billing import create_credit_note
from app.api.v1.queue import cancel_token, edit_token, issue_token
from app.api.v1.visits import transition_visit_status
from app.schemas.invoice import CreditNoteCreate
from app.schemas.queue import CancelTokenRequest, QueueTokenCreate, QueueTokenUpdate
from app.schemas.visit import VisitStatusUpdate
from tests.test_billing_carryovers_a50 import _call, _no_gateway, _open, _pay, _user, tenant  # noqa: F401
from tests.test_billing_home_r009 import _list
from tests.test_facilities_a06 import _alembic, _columns, _drop, _engine, _exec, _fetch, _register, _run
from tests.test_walkins_a09 import _day, _patient


def _dept(tenant):  # noqa: F811
    dept = uuid.uuid4()
    _run(_exec(tenant[0], "INSERT INTO departments (id, name) VALUES (:i, :n)", i=dept, n=f"D {dept.hex[:6]}"))
    return dept


def _doc(tenant, fee=500, dept=None, **cols):  # noqa: F811
    doctor = uuid.uuid4()
    _run(_exec(tenant[0], "INSERT INTO doctors (id, user_id, full_name, specialization, consultation_fee, department_id,"
                          " free_follow_up_days, free_follow_up_visits) VALUES (:d, :u, :n, 'GM', :f, :dep, :days, :visits)",
               d=doctor, u=uuid.uuid4(), n=f"Doc {doctor.hex[:4]}", f=fee, dep=dept, days=cols.get("days", 0),
               visits=cols.get("visits", 0)))
    return doctor


def _issue(tenant, doctor, patient=None, dept=None, **kw):  # noqa: F811
    payload = QueueTokenCreate(patient_id=patient or _patient(tenant[0]), doctor_id=doctor, department_id=dept,
                               queue_type="consultation", **kw)
    return _call(tenant, lambda s: issue_token(payload, session=s, current_user=_user(tenant, "receptionist")))


def _cancel(tenant, token, notes="patient left"):  # noqa: F811
    return _call(tenant, lambda s: cancel_token(token.id, CancelTokenRequest(notes=notes), session=s,
                                                current_user=_user(tenant, "receptionist")))


def _edit(tenant, token, **kw):  # noqa: F811
    return _call(tenant, lambda s: edit_token(token.id, QueueTokenUpdate(**kw), session=s,
                                              current_user=_user(tenant, "receptionist")))


def _state(tenant, token):  # noqa: F811
    [row] = _run(_fetch(tenant[0], "SELECT t.status AS token, t.token_no, t.token_scope, t.doctor_id AS token_doctor, v.status AS visit,"
                                   " v.doctor_id, v.department_id, v.follow_up_of_visit_id, a.status AS appt, a.doctor_id AS appt_doctor"
                                   " FROM queue_tokens t JOIN visits v ON v.id = t.visit_id"
                                   " LEFT JOIN appointments a ON a.id = v.appointment_id WHERE t.id = :t", t=token.id))
    return row


def _bills(tenant, token):  # noqa: F811
    return _run(_fetch(tenant[0], "SELECT id, status, total, paid_amount, refunded_amount FROM invoices WHERE visit_id = :v"
                                  " ORDER BY created_at", v=token.visit_id))


def _set_visit(tenant, token, status):  # noqa: F811
    _run(_exec(tenant[0], "UPDATE visits SET status = :s WHERE id = :v", s=status, v=token.visit_id))


def _refused(fn, code):
    with pytest.raises(HTTPException) as err:
        fn()
    assert err.value.status_code == code, err.value.detail
    return err.value.detail


# ── R011 cancel ───────────────────────────────────────────────────────────────

@pytest.mark.parametrize("status", ("REGISTERED", "WAITING_FOR_NURSE", "IN_PRE_VITAL", "WAITING_FOR_DOCTOR"))
def test_cancel_ends_visit_appointment_and_unpaid_bill(tenant, status):  # noqa: F811
    token = _issue(tenant, _doc(tenant))
    _set_visit(tenant, token, status)
    answer = _cancel(tenant, token)
    row = _state(tenant, token)
    assert (row["token"], row["visit"], row["appt"]) == ("cancelled", "CANCELLED", "cancelled")
    assert [b["status"] for b in _bills(tenant, token)] == ["cancelled"]
    assert (answer.status, answer.refund_due, answer.open_charges) == ("cancelled", D("0"), D("0"))


@pytest.mark.parametrize("status", ("IN_CONSULTATION", "CONSULTATION_COMPLETED", "CLOSED"))
def test_cancel_is_refused_once_the_doctor_has_called(tenant, status):  # noqa: F811
    patient = _patient(tenant[0])
    other = _issue(tenant, _doc(tenant), patient)      # an unrelated open visit of the same patient
    token = _issue(tenant, _doc(tenant), patient)
    _set_visit(tenant, token, status)
    _refused(lambda: _cancel(tenant, token), 409)
    assert (_state(tenant, token)["token"], _state(tenant, token)["visit"]) == ("checked_in", status)
    assert _state(tenant, other)["visit"] == "WAITING_FOR_NURSE"


def _home_refund(tenant, bill):  # noqa: F811
    [receipt] = _run(_fetch(tenant[0], "SELECT p.uhid FROM invoices i JOIN visits v ON v.id = i.visit_id JOIN patients p"
                                       " ON p.id = v.patient_id WHERE i.id = :i", i=bill["id"]))
    return next(r.refund_due for r in _list(tenant, q=receipt["uhid"]) if r.id == bill["id"])


def test_cancel_of_a_paid_visit_reports_the_refund_and_billing_can_give_it(tenant):  # noqa: F811
    cashier = _user(tenant)
    _open(tenant, cashier)
    paid, part = _issue(tenant, _doc(tenant, 500)), _issue(tenant, _doc(tenant, 500))
    _pay(tenant, _bills(tenant, paid)[0]["id"], cashier)
    _pay(tenant, _bills(tenant, part)[0]["id"], cashier, amount=100)
    for token, amount in ((paid, D("500.00")), (part, D("100.00"))):
        assert _cancel(tenant, token).refund_due == amount
        [bill] = _bills(tenant, token)
        assert _home_refund(tenant, bill) == amount
        # nothing is refunded by the desk, nothing more is owed
        assert (bill["status"], bill["total"], bill["paid_amount"], bill["refunded_amount"]) == ("paid", amount, amount, D("0.00"))
        _call(tenant, lambda s: create_credit_note(bill["id"], CreditNoteCreate(reason="visit cancelled"), session=s,
                                                   current_user=cashier))
        assert _bills(tenant, token)[0]["status"] == "refunded" and _home_refund(tenant, bill) == 0


def test_cancel_leaves_other_charges_to_billing(tenant):  # noqa: F811
    token = _issue(tenant, _doc(tenant, 500))
    [bill] = _bills(tenant, token)
    _run(_exec(tenant[0], "INSERT INTO invoice_lines (id, invoice_id, line_no, source, description, qty, rate, discount,"
                          " taxable_value, gst_rate, cgst, sgst, igst, total, tax_inclusive) VALUES (:l, :i, 2, 'other', 'Dressing',"
                          " 1, 50, 0, 50, 0, 0, 0, 0, 50, false)", l=uuid.uuid4(), i=bill["id"]))
    _run(_exec(tenant[0], "UPDATE invoices SET total = 550, subtotal = 550 WHERE id = :i", i=bill["id"]))
    assert _cancel(tenant, token).open_charges == D("550.00")
    assert _state(tenant, token)["visit"] == "CANCELLED" and _bills(tenant, token)[0]["status"] == "draft"


def test_a_checked_in_appointment_is_cancelled_through_its_token(tenant):  # noqa: F811
    token = _issue(tenant, _doc(tenant))
    _refused(lambda: _call(tenant, lambda s: cancel_appointment(token.appointment_id, None, session=s,
                                                                current_user=_user(tenant, "receptionist"))), 409)
    assert _state(tenant, token)["appt"] == "checked_in"


# ── R011 another doctor ───────────────────────────────────────────────────────

def test_another_doctor_takes_visit_appointment_and_fee(tenant):  # noqa: F811
    old, new = _doc(tenant, 500), _doc(tenant, 700)
    token = _issue(tenant, old)
    assert _edit(tenant, token, doctor_id=new).refund_due == 0
    row = _state(tenant, token)
    assert {row["token_doctor"], row["doctor_id"], row["appt_doctor"]} == {new} and row["appt"] == "checked_in"
    assert _run(_fetch(tenant[0], "SELECT status FROM appointments WHERE id = :a", a=token.appointment_id)) == [{"status": "cancelled"}]
    [bill] = _bills(tenant, token)
    assert (bill["status"], bill["total"]) == ("draft", D("700.00"))
    lines = _run(_fetch(tenant[0], "SELECT source_ref, total FROM invoice_lines WHERE invoice_id = :i", i=bill["id"]))
    assert lines == [{"source_ref": f"consultation:{new}", "total": D("700.00")}]


def test_a_paid_fee_follows_the_new_doctor(tenant):  # noqa: F811
    cashier = _user(tenant)
    _open(tenant, cashier)
    for fee, status, total, refund in ((700, "partially_paid", "700.00", "0"), (500, "paid", "500.00", "0"),
                                       (300, "paid", "500.00", "200.00")):
        token = _issue(tenant, _doc(tenant, 500))
        _pay(tenant, _bills(tenant, token)[0]["id"], cashier)
        assert _edit(tenant, token, doctor_id=_doc(tenant, fee)).refund_due == D(refund), fee
        [bill] = _bills(tenant, token)
        assert (bill["status"], bill["total"], bill["paid_amount"]) == (status, D(total), D("500.00")), fee


def test_the_free_follow_up_is_decided_again_for_the_new_doctor(tenant):  # noqa: F811
    patient, free, paid = _patient(tenant[0]), _doc(tenant, 400, days=7, visits=1), _doc(tenant, 600)
    first = _issue(tenant, free, patient)
    _set_visit(tenant, first, "CLOSED")
    token = _issue(tenant, paid, patient)
    _edit(tenant, token, doctor_id=free)
    [bill] = _bills(tenant, token)
    assert (bill["status"], bill["total"]) == ("paid", D("0.00"))
    assert _state(tenant, token)["follow_up_of_visit_id"] == first.visit_id
    _edit(tenant, token, doctor_id=paid)
    [bill] = _bills(tenant, token)
    assert (bill["status"], bill["total"]) == ("pending", D("600.00"))
    assert _state(tenant, token)["follow_up_of_visit_id"] is None


def test_a_token_without_a_doctor_gets_the_fee_with_its_doctor(tenant):  # noqa: F811
    token = _issue(tenant, None)
    assert _bills(tenant, token) == []
    _edit(tenant, token, doctor_id=_doc(tenant, 350))
    assert [b["total"] for b in _bills(tenant, token)] == [D("350.00")] and _state(tenant, token)["appt"] == "checked_in"


def test_another_department_needs_its_doctor_and_gives_a_number_there(tenant):  # noqa: F811
    a, b = _dept(tenant), _dept(tenant)
    doc_a, doc_b = _doc(tenant, dept=a), _doc(tenant, dept=b)
    _issue(tenant, doc_b, dept=b)
    token = _issue(tenant, doc_a, dept=a)
    _refused(lambda: _edit(tenant, token, department_id=b), 422)
    _refused(lambda: _edit(tenant, token, department_id=b, doctor_id=doc_a), 422)
    moved = _edit(tenant, token, department_id=b, doctor_id=doc_b)
    row = _state(tenant, token)
    assert (moved.token_no, row["token_scope"], row["department_id"]) == (2, f"dept:{b}", b)


def test_after_pre_vitals_only_a_hand_over_changes_the_doctor(tenant):  # noqa: F811
    old, new = _doc(tenant), _doc(tenant)
    token = _issue(tenant, old)
    _set_visit(tenant, token, "WAITING_FOR_DOCTOR")
    assert "take the patient over" in _refused(lambda: _edit(tenant, token, doctor_id=new), 409)
    assert _state(tenant, token)["doctor_id"] == old
    assert _edit(tenant, token, doctor_id=old, priority="urgent").priority == "urgent"     # the rest stays editable


def test_a_full_doctor_needs_a_reason_and_a_refusal_changes_nothing(tenant):  # noqa: F811
    from datetime import time
    old, full = _doc(tenant), _doc(tenant, 900)
    day = _day(0)
    _run(_exec(tenant[0], "INSERT INTO doctor_schedules (id, doctor_id, weekday, start_time, end_time, slot_duration_minutes,"
                          " capacity, overflow_capacity, is_active, effective_from, effective_to, facility_id) VALUES (:s, :d, :w,"
                          " :st, :en, 1439, 1, 0, true, :day, :day, (SELECT id FROM facilities WHERE is_default))",
               s=uuid.uuid4(), d=full, w=day.weekday(), st=time(0, 0), en=time(23, 59), day=day))
    _issue(tenant, full)
    token = _issue(tenant, old)
    detail = _refused(lambda: _edit(tenant, token, doctor_id=full), 409)
    assert detail["code"] == "walkin_session_full"
    row = _state(tenant, token)
    assert (row["doctor_id"], row["appt"], _bills(tenant, token)[0]["total"]) == (old, "checked_in", D("500.00"))
    _edit(tenant, token, doctor_id=full, walkin_override_reason="Doctor agreed")
    assert _state(tenant, token)["doctor_id"] == full


async def _together(schema, *calls):
    engine = _engine(schema)
    maker = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)

    async def one(fn):
        async with maker() as s:
            return await fn(s)
    try:
        return await asyncio.gather(*(one(fn) for fn in calls), return_exceptions=True)
    finally:
        await engine.dispose()


def test_the_doctors_call_and_the_desks_cancel_cannot_both_win(tenant):  # noqa: F811
    for _ in range(4):
        token = _issue(tenant, _doc(tenant))
        _set_visit(tenant, token, "WAITING_FOR_DOCTOR")
        call, cancel = _run(_together(
            tenant[0],
            lambda s: transition_visit_status(token.visit_id, VisitStatusUpdate(status="IN_CONSULTATION"), session=s,
                                          current_user=_user(tenant, "hospital_admin")),
            lambda s: cancel_token(token.id, CancelTokenRequest(notes="left"), session=s, current_user=_user(tenant, "receptionist"))))
        row = _state(tenant, token)
        assert (row["visit"], row["token"]) in (("CANCELLED", "cancelled"), ("IN_CONSULTATION", "checked_in"))
        assert sum(isinstance(r, Exception) for r in (call, cancel)) == 1, (call, cancel)


# ── R012 ──────────────────────────────────────────────────────────────────────

def test_the_same_submission_gives_one_token_even_at_the_same_moment(tenant):  # noqa: F811
    patient, doctor, key = _patient(tenant[0]), _doc(tenant), uuid.uuid4().hex
    payload = QueueTokenCreate(patient_id=patient, doctor_id=doctor, queue_type="consultation", idempotency_key=key)
    answers = _run(_together(tenant[0], *[lambda s: issue_token(payload, session=s, current_user=_user(tenant, "receptionist"))] * 5))
    assert not [a for a in answers if isinstance(a, Exception)], answers
    assert len({a.id for a in answers}) == 1
    assert answers[0].visit_id and answers[0].patient_name
    for table in ("queue_tokens", "visits", "appointments"):
        assert _run(_fetch(tenant[0], f"SELECT count(*) AS n FROM {table} WHERE patient_id = :p", p=patient)) == [{"n": 1}], table
    assert len(_bills(tenant, answers[0])) == 1
    _refused(lambda: _issue(tenant, doctor, idempotency_key=key), 409)      # the key belongs to another patient


def test_a_second_open_visit_needs_a_reason(tenant):  # noqa: F811
    patient, doctor = _patient(tenant[0]), _doc(tenant)
    first = _issue(tenant, doctor, patient)
    detail = _refused(lambda: _issue(tenant, doctor, patient), 409)
    assert (detail["code"], detail["token_no"]) == ("open_visit_exists", first.token_no)
    second = _issue(tenant, doctor, patient, second_visit_reason="Came back with a new complaint")
    assert second.id != first.id
    [audit] = _run(_fetch(tenant[0], "SELECT reason FROM audit_logs WHERE action = 'SECOND_VISIT' AND resource_id = :r", r=str(second.id)))
    assert audit["reason"] == "Came back with a new complaint"


def test_another_doctor_or_a_finished_visit_needs_no_reason(tenant):  # noqa: F811
    patient, doctor = _patient(tenant[0]), _doc(tenant)
    first = _issue(tenant, doctor, patient)
    _issue(tenant, _doc(tenant), patient)
    _set_visit(tenant, first, "CONSULTATION_COMPLETED")
    second = _issue(tenant, doctor, patient)
    _cancel(tenant, second)
    assert _issue(tenant, doctor, patient).id


def test_migration_0133_is_reversible():
    schema = f"r012_{uuid.uuid4().hex[:8]}"
    _run(_register(schema))
    try:
        _alembic(schema, "upgrade", "head")
        assert "idempotency_key" in _run(_columns(schema, "queue_tokens"))
        _alembic(schema, "downgrade", "0132")
        assert "idempotency_key" not in _run(_columns(schema, "queue_tokens"))
        _alembic(schema, "upgrade", "head")
        assert "idempotency_key" in _run(_columns(schema, "queue_tokens"))
    finally:
        _run(_drop(schema))
