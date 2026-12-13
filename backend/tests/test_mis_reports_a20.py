"""A-20: MIS reports. Totals must equal the sums of the underlying records."""
import uuid
from datetime import date, datetime, timezone
from decimal import Decimal

import pytest
from fastapi import HTTPException

from app.api.v1 import mis_reports as api
from app.core.dependencies import require_role
from app.models.tenant.appointment import Appointment
from app.models.tenant.department import Department
from app.models.tenant.doctor import Doctor
from app.models.tenant.invoice import CreditNote, CreditNoteLine, Invoice, InvoiceLine, Payment, Refund
from app.models.tenant.patient import Patient
from app.models.tenant.pharmacy_location import PharmacyLocation
from app.models.tenant.pharmacy_retail_sale import (
    PharmacyRetailInvoice,
    PharmacyRetailPayment,
    PharmacyRetailReturn,
    PharmacyRetailSale,
)
from app.models.tenant.tariff import Service
from app.models.tenant.visit import Visit
from app.services.tenant_provisioning import run_tenant_migrations_sync
from tests.test_facilities_a06 import _drop, _fetch, _register, _run
from tests.test_walkins_a09 import _with_session

D = Decimal
DAY = date(2026, 11, 10)   # tenant-local (Asia/Kolkata)


def _at(hour, day=10):
    return datetime(2026, 11, day, hour, 0, tzinfo=timezone.utc)   # 04:00 UTC = 09:30 IST


@pytest.fixture(scope="module")
def tenant():
    schema = f"a20_{uuid.uuid4().hex[:8]}"
    _run(_register(schema))
    try:
        run_tenant_migrations_sync(schema)
        [fac] = _run(_fetch(schema, "SELECT id FROM facilities WHERE is_default"))
        ids = _run(_with_session(schema, lambda s: _seed(s, fac["id"])))
        yield schema, fac["id"], ids
    finally:
        _run(_drop(schema))


async def _seed(s, facility_id):
    ids = {}
    cardio, ortho = Department(id=uuid.uuid4(), name="Cardiology"), Department(id=uuid.uuid4(), name="Orthopaedics")
    s.add_all([cardio, ortho])
    await s.flush()
    dr_a = Doctor(id=uuid.uuid4(), user_id=uuid.uuid4(), full_name="Dr A", specialization="Cardio", department_id=cardio.id)
    dr_b = Doctor(id=uuid.uuid4(), user_id=uuid.uuid4(), full_name="Dr B", specialization="Ortho", department_id=ortho.id)
    consult = Service(id=uuid.uuid4(), code="CONS-A20", name="Consultation A20", category="consultation")
    s.add_all([dr_a, dr_b, consult])
    patients = [Patient(id=uuid.uuid4(), uhid=f"A20-{i}", first_name="P", last_name=str(i), gender="other",
                        phone=f"900000000{i}") for i in range(4)]
    s.add_all(patients)
    await s.flush()

    def appt(patient, doctor, dept, channel, status, hour, day=10):
        a = Appointment(id=uuid.uuid4(), patient_id=patient.id, uhid=patient.uhid, doctor_id=doctor.id,
                        department_id=dept.id, facility_id=facility_id, slot_time=_at(hour, day),
                        channel=channel, appt_type="opd", type="online", status=status)
        s.add(a)
        return a

    def visit(patient, doctor, dept, hour, day=10, appointment=None, status="CLOSED"):
        v = Visit(id=uuid.uuid4(), patient_id=patient.id, uhid=patient.uhid, doctor_id=doctor.id,
                  department_id=dept.id, facility_id=facility_id, appointment_id=appointment.id if appointment else None,
                  status=status, registered_at=_at(hour, day), created_at=_at(hour, day))
        s.add(v)
        return v

    p0, p1, p2, p3 = patients
    # Appointments on 10 Nov: 3 attended (2 web, 1 phone), 2 no-shows, 1 still scheduled, 1 cancelled, 1 held.
    a_web1 = appt(p0, dr_a, cardio, "web", "completed", 4)
    a_web2 = appt(p1, dr_a, cardio, "web", "checked_in", 5)
    a_phone = appt(p2, dr_b, ortho, "phone", "completed", 6)
    appt(p3, dr_a, cardio, "web", "no_show", 7)
    appt(p3, dr_b, ortho, "phone", "no_show", 8)
    appt(p3, dr_b, ortho, "desk", "scheduled", 9)
    appt(p3, dr_a, cardio, "web", "cancelled", 10)
    appt(p3, dr_a, cardio, "web", "held", 11)
    appt(p3, dr_a, cardio, "web", "no_show", 5, day=9)   # previous day: outside the window
    await s.flush()

    # Visits: p0 seen before (9 Nov) so its 10 Nov visit is a repeat; p1/p2 are new; p3 walks in (no appt).
    visit(p0, dr_a, cardio, 4, day=9)                     # outside the window, makes p0 a repeat
    v0 = visit(p0, dr_a, cardio, 4, appointment=a_web1)
    v1 = visit(p1, dr_a, cardio, 5, appointment=a_web2)
    v2 = visit(p2, dr_b, ortho, 6, appointment=a_phone)
    v3 = visit(p3, dr_b, ortho, 9)
    visit(p2, dr_b, ortho, 10, status="CANCELLED")         # cancelled: not counted
    await s.flush()

    async def bill(v, lines, status="paid", hour=6, day=10):
        inv = Invoice(id=uuid.uuid4(), visit_id=v.id, uhid=v.uhid, source="visit", status="pending",
                      subtotal=0, discount=0, tax=0, total=sum(l[3] for l in lines), paid_amount=0,
                      created_at=_at(hour, day))
        s.add(inv)
        await s.flush()
        out = []
        for n, (source, service, discount, total, tax) in enumerate(lines, 1):
            line = InvoiceLine(id=uuid.uuid4(), invoice_id=inv.id, line_no=n, source=source, service_id=service,
                               description=source, qty=D("1"), rate=total + discount - tax, discount=discount,
                               taxable_value=total - tax, cgst=tax / 2, sgst=tax / 2, total=total)
            s.add(line)
            out.append(line)
        await s.flush()
        inv.status = status   # lines first: a cancelled bill's lines cannot be changed (trigger)
        await s.flush()
        return inv, out

    # (source, service_id, discount, total, tax)
    inv0, lines0 = await bill(v0, [("consultation", consult.id, D("50"), D("450"), D("0")),
                                  ("lab", None, D("0"), D("300"), D("0"))])
    inv1, _ = await bill(v1, [("consultation", consult.id, D("0"), D("500"), D("0")),
                              ("pharmacy", None, D("0"), D("112"), D("12"))])
    await bill(v2, [("consultation", consult.id, D("0"), D("700"), D("0"))])
    await bill(v3, [("consultation", consult.id, D("0"), D("999"), D("0"))], status="cancelled")   # excluded
    await bill(v3, [("consultation", consult.id, D("0"), D("400"), D("0"))], hour=4, day=9)       # other day

    # Credit note on the lab line of inv0 (₹100), refunded the same day.
    cn = CreditNote(id=uuid.uuid4(), credit_note_number="CN-A20-1", invoice_id=inv0.id, reason="test",
                    taxable_value=D("100"), total=D("100"), created_at=_at(8))
    s.add(cn)
    await s.flush()
    s.add(CreditNoteLine(id=uuid.uuid4(), credit_note_id=cn.id, invoice_line_id=lines0[1].id, description="lab",
                         taxable_value=D("100"), total=D("100")))
    s.add(Refund(id=uuid.uuid4(), invoice_id=inv0.id, amount=D("100"), reason="test", status="completed",
                 credit_note_id=cn.id, refunded_at=_at(8)))
    # Payments: cash 750 + upi 612 on the 10th; a card payment on the 9th is outside.
    s.add_all([
        Payment(id=uuid.uuid4(), invoice_id=inv0.id, amount=D("750"), payment_method="cash", status="captured", paid_at=_at(6)),
        Payment(id=uuid.uuid4(), invoice_id=inv1.id, amount=D("612"), payment_method="upi", status="captured", paid_at=_at(7)),
        Payment(id=uuid.uuid4(), invoice_id=inv1.id, amount=D("1"), payment_method="card", status="captured", paid_at=_at(7, day=9)),
    ])

    # Pharmacy counter sale ₹200 (cash), ₹40 returned.
    loc = PharmacyLocation(id=uuid.uuid4(), tenant_id=uuid.uuid4(), facility_id=facility_id, location_code="A20",
                           location_name="Counter", location_type="PHARMACY", active=True)
    s.add(loc)
    await s.flush()
    sale = PharmacyRetailSale(id=uuid.uuid4(), tenant_id=loc.tenant_id, facility_id=facility_id, pharmacy_location_id=loc.id,
                              classification="OTC", status="FULLY_DISPENSED", customer_reference="W1",
                              idempotency_key="k", request_hash="h", created_by=uuid.uuid4())
    s.add(sale)
    await s.flush()
    rinv = PharmacyRetailInvoice(id=uuid.uuid4(), sale_id=sale.id, tenant_id=loc.tenant_id, facility_id=facility_id,
                                 pharmacy_location_id=loc.id, invoice_number="RI-1", classification="OTC",
                                 subtotal=D("190"), tax=D("10"), discount=D("0"), total=D("200"), created_at=_at(7))
    s.add(rinv)
    await s.flush()
    s.add_all([
        PharmacyRetailPayment(id=uuid.uuid4(), invoice_id=rinv.id, tenant_id=loc.tenant_id, amount=D("200"),
                              payment_method="CASH", transaction_reference="T1", paid_at=_at(7)),
        PharmacyRetailReturn(id=uuid.uuid4(), sale_id=sale.id, invoice_id=rinv.id, tenant_id=loc.tenant_id,
                             facility_id=facility_id, pharmacy_location_id=loc.id, return_number="RR-1",
                             classification="OTC", reason="test", total_quantity=D("1"), refund_amount=D("40"),
                             idempotency_key="k", request_hash="h", processed_by=uuid.uuid4(), processed_at=_at(9)),
    ])
    await s.commit()
    ids.update(cardio=str(cardio.id), ortho=str(ortho.id), dr_a=str(dr_a.id), dr_b=str(dr_b.id), consult=str(consult.id))
    return ids


def _report(tenant, handler, role="hospital_admin", start=DAY, end=DAY, facility=None):
    schema, _, _ = tenant
    user = {"sub": str(uuid.uuid4()), "role": role, "tenant_schema": schema}
    return _run(_with_session(schema, lambda s: handler(start_date=start, end_date=end, facility_id=facility,
                                                        session=s, current_user=user)))


def _by(rows):
    return {r["key"]: r for r in rows}


def test_opd_census_new_repeat_by_department_doctor_channel(tenant):
    _, _, ids = tenant
    r = _report(tenant, api.opd_census)
    assert (r["total"], r["new"], r["repeat"]) == (4, 3, 1)
    dept = _by(r["by_department"])
    assert (dept[ids["cardio"]]["total"], dept[ids["cardio"]]["new"], dept[ids["cardio"]]["repeat"]) == (2, 1, 1)
    assert (dept[ids["ortho"]]["total"], dept[ids["ortho"]]["new"]) == (2, 2)
    assert {k: v["total"] for k, v in _by(r["by_channel"]).items()} == {"web": 2, "phone": 1, "desk": 1}
    assert sum(g["total"] for g in r["by_doctor"]) == r["total"]
    # Two days: the 9 Nov visit is p0's first, so it is new and the 10 Nov one is still a repeat.
    two = _report(tenant, api.opd_census, start=date(2026, 11, 9))
    assert (two["total"], two["new"], two["repeat"]) == (5, 4, 1)


def test_revenue_by_department_doctor_service_less_credit_notes(tenant):
    _, _, ids = tenant
    r = _report(tenant, api.revenue)
    # Billed on 10 Nov: 450 + 300 + 500 + 112 + 700 hospital lines + 200 counter; cancelled 999 and 9 Nov 400 out.
    assert r["totals"]["billed"] == D("2262.00")
    assert r["totals"]["credited"] == D("140.00")          # credit note 100 + counter return 40
    assert r["totals"]["net"] == D("2122.00")
    assert r["totals"]["discount"] == D("50.00")
    assert r["totals"]["tax"] == D("22.00")
    dept = _by(r["by_department"])
    assert dept[ids["cardio"]]["billed"] == D("950.00")    # consultation lines of v0 and v1
    assert dept[ids["ortho"]]["billed"] == D("700.00")
    assert (dept["lab"]["billed"], dept["lab"]["credited"], dept["lab"]["net"]) == (D("300.00"), D("100.00"), D("200.00"))
    assert dept["pharmacy"]["billed"] == D("112.00")
    assert (dept["pharmacy_counter"]["billed"], dept["pharmacy_counter"]["credited"]) == (D("200.00"), D("40.00"))
    doctors = _by(r["by_doctor"])
    assert doctors[ids["dr_a"]]["net"] == D("1262.00")     # 450 + 300 - 100 + 500 + 112
    assert doctors[ids["dr_b"]]["net"] == D("700.00")
    assert _by(r["by_service"])[ids["consult"]]["billed"] == D("1650.00")
    for group in ("by_department", "by_doctor", "by_service"):
        assert sum(g["net"] for g in r[group]) == r["totals"]["net"]


def test_collections_by_mode_less_refunds(tenant):
    r = _report(tenant, api.collections)
    modes = {m["mode"]: m for m in r["by_mode"]}
    assert set(modes) == {"cash", "upi"}
    assert (modes["cash"]["hospital"], modes["cash"]["pharmacy_counter"], modes["cash"]["total"]) == (
        D("750.00"), D("200.00"), D("950.00"))
    assert modes["upi"]["total"] == D("612.00")
    assert r["collected"] == {"hospital": D("1362.00"), "pharmacy_counter": D("200.00"), "total": D("1562.00")}
    assert r["refunded"] == {"hospital": D("100.00"), "pharmacy_counter": D("40.00"), "total": D("140.00")}
    assert r["net"] == D("1422.00")


def test_no_show_rate_by_doctor_and_channel(tenant):
    _, _, ids = tenant
    r = _report(tenant, api.no_shows, role="operations_manager")
    assert r["totals"] == {"booked": 6, "attended": 3, "no_show": 2, "pending": 1, "no_show_rate": D("40.0")}
    doctors = _by(r["by_doctor"])
    assert (doctors[ids["dr_a"]]["no_show"], doctors[ids["dr_a"]]["no_show_rate"]) == (1, D("33.3"))
    assert (doctors[ids["dr_b"]]["no_show"], doctors[ids["dr_b"]]["no_show_rate"]) == (1, D("50.0"))
    channels = _by(r["by_channel"])
    assert channels["desk"]["no_show_rate"] is None        # only a pending appointment
    assert sum(c["booked"] for c in r["by_channel"]) == r["totals"]["booked"]


def test_roles_and_range():
    finance = require_role(*api.FINANCE_ROLES)
    with pytest.raises(HTTPException) as exc:
        _run(finance(current_user={"role": "operations_manager"}))
    assert exc.value.status_code == 403
    assert "operations_manager" in api.OPERATIONS_ROLES
    assert "receptionist" not in api.OPERATIONS_ROLES


def test_range_validation(tenant):
    with pytest.raises(HTTPException) as exc:
        _report(tenant, api.opd_census, start=date(2026, 11, 11), end=DAY)
    assert exc.value.status_code == 422
    with pytest.raises(HTTPException):
        _report(tenant, api.revenue, start=date(2025, 11, 1), end=DAY)
