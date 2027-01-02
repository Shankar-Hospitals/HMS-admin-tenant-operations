"""HMS-R053: a health card is sold for a period and lowers later bills by itself."""
import uuid
from datetime import date, timedelta
from decimal import Decimal as D

import pytest

from app.api.v1 import tariff as api
from app.api.v1.billing import cancel_invoice
from app.api.v1.patient_clinical import follow_up_eligibility
from app.api.v1.patient_packages import patient_cards
from app.schemas.invoice import RefundCreate
from app.schemas.tariff import CardTermsIn, ServiceCreate, ServicePriceChange
from app.services import prepayments
from app.services.health_cards import last_day
from tests.test_billing_carryovers_a50 import _call, _no_gateway, _open, _pay, _user, tenant  # noqa: F401
from tests.test_facilities_a06 import _alembic, _columns, _drop, _exec, _fetch, _register, _run
from tests.test_lab_payment_r070 import _bill, _order
from tests.test_packages_r053 import _bill_of, _cash, _doctor, _hospital, _issue_in, _package, _sell, _test  # noqa: F401
from tests.test_tariff_screens_r043 import _charge, _lines, _new, _today
from tests.test_token_desk_r011_r012 import _cancel, _edit, _issue, _refused, _set_visit, _together
from tests.test_walkins_a09 import _patient


def _terms(t, card, **gives):
    values = {"months": 12, "consultation_percent": 20, "lab_percent": 10, "free_consultations": 0} | gives
    return _call(t, lambda s: api.save_card(card, CardTermsIn(**values), session=s, current_user=_user(t, "hospital_admin")))


def _card(t, price=1000, **gives):
    code, today = f"HC{uuid.uuid4().hex[:6]}".upper(), _today(t)
    card = _call(t, lambda s: api.create_service(ServiceCreate(code=code, name=f"Gold {code}", category="card"), session=s,
                                                 current_user=_user(t, "hospital_admin")))
    _call(t, lambda s: api.change_service_price(card.id, ServicePriceChange(price=D(price), effective_from=today), session=s,
                                                current_user=_user(t, "hospital_admin")))
    _terms(t, card.id, **gives)
    return card


def _cards(t, patient):
    return _call(t, lambda s: patient_cards(patient, session=s, _={}))


def _holder(t, **gives):
    """A patient with a paid card, bought without seeing a doctor."""
    patient, card = _patient(t[0]), _card(t, **gives)
    token = _issue(t, _doctor(t, 0)[0], patient)
    _cash(t, _sell(t, token.visit_id, card).id)
    _set_visit(t, token, "CLOSED")
    return patient, card


def test_the_percentage_comes_off_the_fee_at_check_in(tenant):  # noqa: F811
    patient, card = _holder(tenant)
    bill = _bill_of(tenant, _issue(tenant, _doctor(tenant, 500)[0], patient))
    assert (bill["total"], bill["discount"], bill["status"]) == (D("400.00"), D("100.00"), "draft")
    [line] = _lines(tenant, bill["id"])
    assert f"{card.name}, 20% off" in line.description


def test_free_consultations_come_first_and_come_back_when_cancelled(tenant):  # noqa: F811
    patient, card = _holder(tenant, free_consultations=1)
    doctor = _doctor(tenant, 500)[0]
    first = _issue(tenant, doctor, patient)
    assert (_bill_of(tenant, first)["total"], _bill_of(tenant, first)["payment_method"]) == (0, "card")
    assert _cards(tenant, patient)[0]["free_left"] == 0
    _cancel(tenant, first)
    assert _cards(tenant, patient)[0]["free_left"] == 1
    _set_visit(tenant, _issue(tenant, doctor, patient), "CLOSED")
    assert _bill_of(tenant, _issue(tenant, doctor, patient))["total"] == D("400.00")


def test_two_check_ins_at_once_use_one_free_consultation(tenant):  # noqa: F811
    for _ in range(3):
        patient, _card_ = _holder(tenant, free_consultations=1, consultation_percent=0)
        made = _run(_together(tenant[0], *((lambda d: lambda s: _issue_in(s, tenant, patient, d, None))(_doctor(tenant, 300)[0]) for _ in range(2))))
        assert not any(isinstance(m, Exception) for m in made), made
        assert sorted(_bill_of(tenant, m)["total"] for m in made) == [0, D("300.00")]


def test_bought_today_it_lowers_todays_fee_on_the_same_bill(tenant):  # noqa: F811
    patient, card = _patient(tenant[0]), _card(tenant)
    token = _issue(tenant, _doctor(tenant, 500)[0], patient)
    assert _sell(tenant, token.visit_id, card).total == D("1400.00")
    order = _order(tenant, token.visit_id, 200)
    lab = _bill(tenant, order).invoice_id
    assert _run(_fetch(tenant[0], "SELECT total FROM invoices WHERE id = :i", i=lab))[0]["total"] == 200     # the card is not paid yet


def test_lab_tests_are_lowered_on_both_ways_to_the_bill(tenant):  # noqa: F811
    patient, card = _holder(tenant)
    token = _issue(tenant, _doctor(tenant, 0)[0], patient)
    lab = _bill(tenant, _order(tenant, token.visit_id, 200, 55)).invoice_id
    assert [(li.discount, li.total) for li in _lines(tenant, lab)] == [(D("20.00"), D("180.00")), (D("5.50"), D("49.50"))]
    assert all(f"{card.name}, 10% off" in li.description for li in _lines(tenant, lab))
    _charge(tenant, token.visit_id, {"service_id": _test(tenant, 300)[1]})
    assert _lines(tenant, lab)[-1].total == D("270.00")


def test_it_does_not_lower_procedures_packages_or_a_typed_price(tenant):  # noqa: F811
    patient, _card_ = _holder(tenant)
    token = _issue(tenant, _doctor(tenant, 0)[0], patient)
    bill = _charge(tenant, token.visit_id, {"service_id": _new(tenant, 300).id})
    assert bill.total == 300
    assert _sell(tenant, token.visit_id, _package(tenant, {"service_id": _test(tenant)[1]}, price=900)).total == 1200


def test_the_package_and_the_free_follow_up_come_before_the_card(tenant):  # noqa: F811
    patient, _card_ = _holder(tenant, free_consultations=1)
    doctor, service = _doctor(tenant, 500, days=7, visits=1)
    token = _issue(tenant, _doctor(tenant, 0)[0], patient)
    _cash(tenant, _sell(tenant, token.visit_id, _package(tenant, {"service_id": service})).id)
    first = _issue(tenant, doctor, patient)
    assert _bill_of(tenant, first)["payment_method"] == "package"
    _set_visit(tenant, first, "CLOSED")
    assert _bill_of(tenant, _issue(tenant, doctor, patient))["payment_method"] == "follow_up"
    assert _cards(tenant, patient)[0]["free_left"] == 1


def test_an_expired_unpaid_or_cancelled_card_gives_nothing(tenant):  # noqa: F811
    doctor = _doctor(tenant, 500)[0]
    patient, _card_ = _holder(tenant)
    _run(_exec(tenant[0], "UPDATE patient_cards SET valid_until = :d WHERE patient_id = :p", d=_today(tenant) - timedelta(days=1), p=patient))
    assert _cards(tenant, patient)[0]["state"] == "expired"
    assert _bill_of(tenant, _issue(tenant, doctor, patient))["total"] == 500

    other, card = _patient(tenant[0]), _card(tenant)
    bill = _sell(tenant, _issue(tenant, _doctor(tenant, 0)[0], other).visit_id, card)
    assert _cards(tenant, other)[0]["state"] == "unpaid"
    assert _bill_of(tenant, _issue(tenant, doctor, other))["total"] == 500
    _call(tenant, lambda s: cancel_invoice(bill.id, RefundCreate(reason="Changed mind"), session=s, current_user=_user(tenant, "hospital_admin")))
    assert _cards(tenant, other) == []


def test_a_renewal_starts_when_the_old_card_ends(tenant):  # noqa: F811
    patient, card = _holder(tenant)
    _terms(tenant, card.id, months=6, consultation_percent=50)         # new terms, for the new sale only
    token = _issue(tenant, _doctor(tenant, 0)[0], patient)
    _cash(tenant, _sell(tenant, token.visit_id, card).id)
    new, old = _cards(tenant, patient)
    assert (new["valid_from"], new["state"], old["state"]) == (old["valid_until"] + timedelta(days=1), "later", "active")
    assert (new["consultation_percent"], old["consultation_percent"]) == (50, 20)
    assert _bill_of(tenant, _issue(tenant, _doctor(tenant, 500)[0], patient))["total"] == D("400.00")


@pytest.mark.parametrize("start, months, end", [
    (date(2027, 1, 1), 12, date(2027, 12, 31)), (date(2027, 3, 1), 12, date(2028, 2, 29)), (date(2027, 1, 31), 1, date(2027, 2, 28)),
    (date(2028, 2, 29), 12, date(2029, 2, 28)), (date(2027, 12, 15), 1, date(2028, 1, 14))])
def test_the_last_day(start, months, end):
    assert last_day(start, months) == end


def test_moving_to_another_doctor_works_the_card_out_again(tenant):  # noqa: F811
    patient, _card_ = _holder(tenant, free_consultations=1)
    token = _issue(tenant, _doctor(tenant, 500)[0], patient)
    _edit(tenant, token, doctor_id=_doctor(tenant, 800)[0])
    assert (_bill_of(tenant, token)["total"], _cards(tenant, patient)[0]["free_left"]) == (0, 0)
    _set_visit(tenant, token, "CLOSED")
    again = _issue(tenant, _doctor(tenant, 500)[0], patient)
    _edit(tenant, again, doctor_id=_doctor(tenant, 800)[0])
    assert (_bill_of(tenant, again)["total"], _bill_of(tenant, again)["discount"]) == (D("640.00"), D("160.00"))


def test_a_paid_fee_is_compared_with_the_lowered_one(tenant):  # noqa: F811
    patient, _card_ = _holder(tenant)
    token = _issue(tenant, _doctor(tenant, 500)[0], patient)
    _cash(tenant, _bill_of(tenant, token)["id"])
    _edit(tenant, token, doctor_id=_doctor(tenant, 800)[0])
    bill = _bill_of(tenant, token)
    assert (bill["total"], bill["paid_amount"], bill["refund_due"]) == (D("640.00"), D("400.00"), 0)
    _edit(tenant, token, doctor_id=_doctor(tenant, 300)[0])
    assert _bill_of(tenant, token)["refund_due"] == D("160.00")         # 400 paid, 240 due


def test_the_desk_and_online_booking_see_the_lowered_fee(tenant):  # noqa: F811
    patient, card = _holder(tenant)
    doctor = _doctor(tenant, 500)[0]
    seen = _call(tenant, lambda s: follow_up_eligibility(patient, doctor, session=s, _={}))
    assert (seen["to_pay"], seen["covered_by"]) == (D("400.00"), f"{card.name}, 20% off")

    async def online(s):
        from datetime import datetime, timezone
        from types import SimpleNamespace as N
        return await prepayments.fee_to_pay(s, tenant[0], N(doctor_id=doctor, patient_id=patient, facility_id=None, slot_time=datetime.now(timezone.utc)))
    assert _call(tenant, online) == 400


def test_a_card_needs_terms_and_is_sold_one_at_a_time(tenant):  # noqa: F811
    bare = _call(tenant, lambda s: api.create_service(ServiceCreate(code=f"B{uuid.uuid4().hex[:6]}", name="Bare", category="card"), session=s,
                                                      current_user=_user(tenant, "hospital_admin")))
    _call(tenant, lambda s: api.change_service_price(bare.id, ServicePriceChange(price=D(10), effective_from=date.today() + timedelta(days=1)),
                                                     session=s, current_user=_user(tenant, "hospital_admin")))
    token = _issue(tenant, _doctor(tenant, 0)[0])
    assert "what Bare gives" in _refused(lambda: _charge(tenant, token.visit_id, {"service_id": bare.id, "amount": 10}, role="billing_officer"), 409)
    card = _card(tenant)
    _refused(lambda: _charge(tenant, token.visit_id, {"service_id": card.id, "qty": 2}), 422)
    _sell(tenant, token.visit_id, card)
    _refused(lambda: _sell(tenant, token.visit_id, card), 409)
    _refused(lambda: _terms(tenant, _new(tenant, 10).id), 404)


def test_the_migration_can_be_undone_while_no_card_exists():
    schema = f"r053c_{uuid.uuid4().hex[:8]}"
    _run(_register(schema))
    try:
        _alembic(schema, "upgrade", "head")
        assert _run(_columns(schema, "patient_cards"))
        _alembic(schema, "downgrade", "0152")
        assert not _run(_columns(schema, "patient_cards"))
        _alembic(schema, "upgrade", "head")
        assert _run(_columns(schema, "patient_cards"))
    finally:
        _run(_drop(schema))
