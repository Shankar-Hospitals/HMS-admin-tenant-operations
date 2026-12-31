"""HMS-R034: two patients with the same name can be told apart on every staff worklist (PostgreSQL)."""
import json
import uuid
from zoneinfo import ZoneInfo
from datetime import date, datetime, timezone
from types import SimpleNamespace

import pytest
from fastapi import Response

from app.api.v1.appointments import list_appointments
from app.api.v1.billing import billing_worklist_page
from app.api.v1.lab import list_lab_orders
from app.api.v1.pharmacy import list_pharmacy_queue
from app.api.v1.queue import list_queue
from app.api.v1.visits import get_visit, list_visits
from app.services.patient_labels import age_text
from tests.test_facilities_a06 import _drop, _exec, _run
from tests.test_worklists_r004 import ADMIN, _call, _tenant


@pytest.mark.parametrize("dob, age, text", [
    (date(1990, 3, 10), None, "36 y"),
    (date(1990, 3, 9), None, "36 y"),
    (date(1990, 3, 11), None, "35 y"),
    (date(2024, 3, 10), None, "2 y"),
    (date(2024, 4, 1), None, "23 m"),      # children under two are told apart in months
    (date(2026, 3, 1), None, "9 d"),
    (date(2026, 3, 10), None, "0 d"),
    (date(2026, 4, 1), None, None),        # a birth date typed in the future says nothing
    (None, 40, "42 y"),                    # written down two years ago
    (None, None, None),
])
def test_age_on_the_hospital_day(dob, age, text):
    patient = SimpleNamespace(dob=dob, age=age, created_at=datetime(2024, 3, 1, tzinfo=timezone.utc))
    assert age_text(patient, date(2026, 3, 10)) == text


@pytest.fixture(scope="module")
def twins():
    """Two people called Anu Testname, each with a visit, token, appointment, bill, lab order and medicines."""
    t = _tenant("r034")
    now = datetime.now(ZoneInfo("Asia/Kolkata"))      # ages count from the hospital's day, a new year from 18:30 UTC on 31 December
    dept = uuid.uuid4()
    _run(_exec(t.schema, "INSERT INTO departments (id, name, is_active) VALUES (:d, 'GM', true)", d=dept))
    _run(_exec(t.schema, "INSERT INTO nurse_departments (id, user_id, department_id, assigned_by) VALUES (:i, :n, :d, :n)", i=uuid.uuid4(), n=NURSE, d=dept))
    t.visits = []
    for n, (uhid, gender, dob) in enumerate([("T-1", "female", date(now.year - 30, 1, 1)), ("T-2", "male", date(now.year - 61, 1, 1))], 1):
        patient, visit, rx = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
        t.visits.append(visit)
        for sql, args in [
            ("INSERT INTO patients (id, uhid, first_name, last_name, gender, dob, phone) VALUES (:p, :u, 'Anu', 'Testname', :g, :b, :ph)",
             dict(p=patient, u=uhid, g=gender, b=dob, ph=f"900000010{n}")),
            ("INSERT INTO visits (id, facility_id, patient_id, uhid, doctor_id, department_id, status, created_at)"
             " VALUES (:v, :f, :p, :u, :d, :dep, 'WAITING_FOR_DOCTOR', :c)",
             dict(v=visit, f=t.facility, p=patient, u=uhid, d=t.doctor, dep=dept, c=now)),
            ("INSERT INTO queue_tokens (id, patient_id, uhid, visit_id, queue_type, token_date, token_scope, token_no, priority, status, issued_at)"
             " VALUES (:i, :p, :u, :v, 'consultation', CURRENT_DATE, 'r034', :n, 'normal', 'checked_in', :c)",
             dict(i=uuid.uuid4(), p=patient, u=uhid, v=visit, n=n, c=now)),
            ("INSERT INTO appointments (id, facility_id, patient_id, doctor_id, slot_time, type, status, uhid, channel, appt_type)"
             " VALUES (:i, :f, :p, :d, :c, 'phone', 'scheduled', :u, 'phone', 'opd')", dict(i=uuid.uuid4(), f=t.facility, p=patient, d=t.doctor, c=now, u=uhid)),
            ("INSERT INTO invoices (id, visit_id, uhid, subtotal, discount, tax, total, paid_amount, status, created_at)"
             " VALUES (:i, :v, :u, 100, 0, 0, 100, 0, 'pending', :c)", dict(i=uuid.uuid4(), v=visit, u=uhid, c=now)),
            ("INSERT INTO lab_orders (id, facility_id, visit_id, tests, status, ordered_at, uhid) VALUES (:i, :f, :v, CAST(:t AS json), 'ordered', :c, :u)",
             dict(i=uuid.uuid4(), f=t.facility, v=visit, t=json.dumps([{"test": "CBC"}]), c=now, u=uhid)),
            ("INSERT INTO prescriptions (id, visit_id, uhid, status, version, medicines) VALUES (:i, :v, :u, 'finalized', 1, CAST('[]' AS json))", dict(i=rx, v=visit, u=uhid)),
            ("INSERT INTO pharmacy_queue (id, prescription_id, uhid, status, updated_at) VALUES (:i, :r, :u, 'pending', :c)", dict(i=uuid.uuid4(), r=rx, u=uhid, c=now)),
        ]:
            _run(_exec(t.schema, sql, **args))
    try:
        yield t
    finally:
        _run(_drop(t.schema))


TWO = {("Anu Testname", "T-1", "30 y", "female"), ("Anu Testname", "T-2", "61 y", "male")}
PAGE = dict(page=1, page_size=50)
NURSE = uuid.uuid4()


def _lab(session, facility, user):
    return list_lab_orders(status_filter=None, visit_id=None, response=Response(), session=session, current_user=user, facility_id=facility, **PAGE)


def _seen(rows):
    return {(r.patient_name, r.uhid, r.patient_age, r.patient_gender) for r in rows}


@pytest.mark.parametrize("name", ["visits", "queue", "appointments", "billing", "lab", "pharmacy"])
def test_same_name_patients_differ_on_each_worklist(twins, name):
    f = twins.facility
    calls = {
        "visits": lambda s: list_visits(patient_id=None, status_filter=None, department_id=None, open_only=False, date_from=None, date_to=None,
                                        response=Response(), session=s, current_user=ADMIN, **PAGE),
        "queue": lambda s: list_queue(queue_type=None, department_id=None, status_filter=None, session=s, _=ADMIN),
        "appointments": lambda s: list_appointments(appt_date=None, doctor_id=None, patient_id=None, appt_status=None, session=s, _=ADMIN),
        "billing": lambda s: billing_worklist_page(state="unpaid", older=False, q=None, response=Response(), session=s, _=ADMIN, facility_id=f, **PAGE),
        "lab": lambda s: _lab(s, f, ADMIN),
        "pharmacy": lambda s: list_pharmacy_queue(status_filter=None, response=Response(), session=s, _=ADMIN, **PAGE),
    }
    assert _seen(_call(twins.schema, calls[name]).rows) == TWO


@pytest.mark.parametrize("user", [{"sub": str(NURSE), "role": "nurse"}, {**ADMIN, "role": "receptionist"}])
def test_nurse_and_reception_lab_lists_add_only_the_uhid(twins, user):
    """CD-RA-03 lets them see the name and the hospital's patient number on lab orders, not age or sex."""
    rows = _call(twins.schema, lambda s: _lab(s, twins.facility, user)).rows
    assert {(r.patient_name, r.uhid) for r in rows} == {(name, uhid) for name, uhid, _, _ in TWO}
    assert not any("patient_age" in r.model_dump() or "patient_gender" in r.model_dump() for r in rows)


def test_one_visit_carries_the_identity_for_the_work_page(twins):
    visit = _call(twins.schema, lambda s: get_visit(twins.visits[1], session=s, _=ADMIN)).rows
    assert (visit.uhid, visit.patient_age, visit.patient_gender) == ("T-2", "61 y", "male")
    assert (visit.token_no, visit.priority) == (2, "normal")
