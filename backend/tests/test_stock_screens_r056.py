"""HMS-R056: a correction of stock needs a reason and a second person, and then shows in the ledger; retail counter settings."""
import uuid
from datetime import date, timedelta
from decimal import Decimal as D

import pytest
from pydantic import ValidationError

from app.api.v1 import pharmacy, pharmacy_retail
from app.models.tenant import DosageForm, GenericMedicine, MedicineProduct, PharmacyLocation
from app.schemas.inventory import InventoryBatchRead, StockAdjustmentCreate, StockAdjustmentDecision, StockTransactionRead
from app.schemas.pharmacy_retail import PharmacistAuthorizationCreate
from app.schemas.p33 import CountCreate
from app.services.p33_service import create_count, start_count
from app.services.inventory_service import create_inventory_from_grn_item
from app.services.stock_ledger_service import create_stock_ledger_transaction
from tests.test_billing_carryovers_a50 import _call, _no_gateway, _user, tenant  # noqa: F401
from tests.test_facilities_a06 import _alembic, _columns, _drop, _exec, _fetch, _register, _run
from tests.test_token_desk_r011_r012 import _refused, _together


def _person(t, name, role="store_manager"):
    user = _user(t, role)
    _run(_exec(t[0], "INSERT INTO public.users (id, tenant_id, tenant_name, email, username, hashed_password, full_name, role, is_active,"
                     " must_change_password, created_at, updated_at) VALUES (:i, :t, :s, :e, :u, 'x', :n, :r, true, false, now(), now())",
               i=user["sub"], t=str(t[2]), s=t[0], e=f"{user['sub']}@test.invalid", u=f"u{user['sub'][:12]}", n=name, r=role))
    return user


def _stock(t, quantity=100, *, days=365, name=None):
    """A received batch: (location id, batch id)."""
    async def go(s):
        code = uuid.uuid4().hex[:8]
        generic, form = GenericMedicine(code=f"G{code}", name=f"Generic {code}"), DosageForm(code=f"F{code}", name="Tablet", calculation_type="UNIT")
        place = PharmacyLocation(tenant_id=t[2], facility_id=t[1], location_code=code, location_name="Store", location_type="PHARMACY", active=True)
        s.add_all([generic, form, place])
        await s.flush()
        product = MedicineProduct(code=f"P{code}", generic_medicine_id=generic.id, brand_name=name or f"Brand {code}", strength="5 mg", dosage_form_id=form.id)
        s.add(product)
        await s.flush()
        batch = await create_inventory_from_grn_item(
            s, tenant_id=t[2], facility_id=t[1], pharmacy_location_id=place.id, medicine_id=product.id, supplier_id=None, goods_receipt_id=None,
            goods_receipt_item_id=uuid.uuid4(), batch_number=f"B-{code}", received_quantity=quantity, purchase_rate=2,
            expiry_date=date.today() + timedelta(days=days))
        return place.id, batch.id
    return _call(t, go)


def _ask(t, user, batch, quantity=-3, reason="Three strips broken", reference=None):
    payload = StockAdjustmentCreate(inventory_batch_id=batch, quantity=D(quantity), reason=reason, reference_id=reference or uuid.uuid4())
    return _call(t, lambda s: pharmacy.ask_for_stock_adjustment(payload, facility_id=t[1], session=s, current_user=user))


def _decide(t, user, row, approve=True, note=None):
    return _call(t, lambda s: pharmacy.decide_stock_adjustment(row["id"], StockAdjustmentDecision(approve=approve, note=note), facility_id=t[1], session=s, current_user=user))


def _batches(t, place, **kw):
    kw = {"medicine_id": None, "dispensable_only": False, "limit": 100, **kw}
    rows = _call(t, lambda s: pharmacy.list_inventory_batches(place, facility_id=t[1], session=s, current_user=_user(t), **kw))
    return [InventoryBatchRead.model_validate(r) for r in rows]


def _ledger(t, place, **kw):
    kw = {"medicine_id": None, "inventory_batch_id": None, "transaction_type": None, "limit": 100, **kw}
    rows = _call(t, lambda s: pharmacy.list_inventory_ledger(place, facility_id=t[1], session=s, current_user=_user(t), **kw))
    return [StockTransactionRead.model_validate(r) for r in rows]


def _requests(t, place, **kw):
    return _call(t, lambda s: pharmacy.list_stock_adjustments(place, facility_id=t[1], page=1, page_size=100, session=s, current_user=_user(t), **kw))


def test_stock_changes_only_when_another_person_approves_and_the_ledger_says_who(tenant):  # noqa: F811
    asker, manager = _person(tenant, "Asha Pharmacist", "pharmacist"), _person(tenant, "Mohan Manager")
    place, batch = _stock(tenant)
    row = _ask(tenant, asker, batch)
    assert (row["status"], row["balance_when_asked"], row["requested_by_name"]) == ("PENDING", D(100), "Asha Pharmacist")
    assert _batches(tenant, place)[0].available_quantity == 100 and len(_ledger(tenant, place)) == 1
    assert "Another person" in _refused(lambda: _decide(tenant, asker, row), 403)
    done = _decide(tenant, manager, row)
    assert (done["status"], done["decided_by_name"]) == ("APPROVED", "Mohan Manager")
    [moved, _receipt] = _ledger(tenant, place)
    assert (moved.transaction_type, moved.quantity, moved.previous_balance, moved.new_balance, moved.reason) == (
        "STOCK_ADJUSTMENT", D(-3), D(100), D(97), "Three strips broken")
    assert (moved.performed_by_name, moved.approved_by_name) == ("Asha Pharmacist", "Mohan Manager")
    assert moved.medicine_name.endswith("5 mg") and moved.batch_number.startswith("B-")
    [now] = _batches(tenant, place)
    assert (now.available_quantity, now.ledger_difference) == (D(97), 0)
    checked = _call(tenant, lambda s: pharmacy.inventory_batch_reconciliation(batch, tenant[1], session=s, current_user=manager))
    assert checked["is_consistent"]
    _refused(lambda: _decide(tenant, manager, row), 409)
    audits = _run(_fetch(tenant[0], "SELECT action, user_id FROM audit_logs WHERE resource_id = :i ORDER BY timestamp", i=str(row["id"])))
    assert [(a["action"], str(a["user_id"])) for a in audits] == [("REQUEST", asker["sub"]), ("APPROVE", manager["sub"])]


def test_a_reason_is_needed_to_ask_and_to_refuse(tenant):  # noqa: F811
    for reason in ("", "    ", "ab "):
        with pytest.raises(ValidationError):
            StockAdjustmentCreate(inventory_batch_id=uuid.uuid4(), quantity=1, reference_id=uuid.uuid4(), reason=reason)
    with pytest.raises(ValidationError):
        StockAdjustmentDecision(approve=False, note="  ")
    asker, manager = _person(tenant, "Asker"), _person(tenant, "Manager")
    place, batch = _stock(tenant)
    refused = _decide(tenant, manager, _ask(tenant, asker, batch), approve=False, note="Count again")
    assert (refused["status"], refused["decision_note"]) == ("REJECTED", "Count again")
    assert len(_ledger(tenant, place)) == 1


def test_one_request_at_a_time_for_a_batch_and_a_repeat_asks_once(tenant):  # noqa: F811
    asker, other = _person(tenant, "Asker"), _person(tenant, "Other")
    place, batch = _stock(tenant)
    reference = uuid.uuid4()
    first = _ask(tenant, asker, batch, reference=reference)
    assert _ask(tenant, asker, batch, reference=reference)["id"] == first["id"]
    assert "already used" in _refused(lambda: _ask(tenant, asker, batch, -4, reference=reference), 409)
    assert "already waiting" in _refused(lambda: _ask(tenant, other, batch), 409)
    withdraw = lambda who: _call(tenant, lambda s: pharmacy.withdraw_stock_adjustment(first["id"], facility_id=tenant[1], session=s, current_user=who))  # noqa: E731
    _refused(lambda: withdraw(other), 403)
    assert withdraw(asker)["status"] == "WITHDRAWN"
    second = _ask(tenant, other, batch)
    assert [r["id"] for r in _requests(tenant, place, waiting=True)] == [second["id"]]
    assert [r["status"] for r in _requests(tenant, place, waiting=False)] == ["PENDING", "WITHDRAWN"]


def test_stock_that_is_held_gone_expired_or_counted_is_not_adjusted(tenant):  # noqa: F811
    asker, manager = _person(tenant, "Asker"), _person(tenant, "Manager")
    place, batch = _stock(tenant, 10)
    change = lambda sql: _run(_exec(tenant[0], f"UPDATE inventory_batches SET {sql} WHERE id = :i", i=batch))  # noqa: E731
    assert "exceeds" in _refused(lambda: _ask(tenant, asker, batch, -11), 422)
    row = _ask(tenant, asker, batch, -5)
    change("reserved_quantity = 6")                                   # kept for a patient after it was asked
    assert "held" in _refused(lambda: _decide(tenant, manager, row), 409)
    change("reserved_quantity = 0")

    async def count(s):
        where = {"tenant_id": tenant[2], "facility_id": tenant[1], "current_user": asker}
        made = await create_count(s, payload=CountCreate(pharmacy_location_id=place, count_type="FULL"), idempotency_key=uuid.uuid4().hex, **where)
        await start_count(s, count_id=uuid.UUID(made["id"]), idempotency_key=uuid.uuid4().hex, **where)
        await s.commit()
    _call(tenant, count)
    assert "count" in _refused(lambda: _decide(tenant, manager, row), 409)
    change("frozen_by_count_id = NULL")
    assert _requests(tenant, place, waiting=True)
    assert _decide(tenant, manager, row)["status"] == "APPROVED"
    assert "expired" in _refused(lambda: _ask(tenant, asker, _stock(tenant, days=-2)[1]), 422)
    elsewhere = (tenant[0], uuid.uuid4(), tenant[2])
    _refused(lambda: _ask(elsewhere, asker, batch), 404)


def test_two_who_decide_or_ask_at_once_move_the_stock_once(tenant):  # noqa: F811
    asker, *managers = (_person(tenant, n) for n in ("Asker", "One", "Two"))
    place, batch = _stock(tenant)
    row = _ask(tenant, asker, batch)
    body = StockAdjustmentDecision(approve=True)
    answers = _run(_together(tenant[0], *(lambda s, m=m: pharmacy.decide_stock_adjustment(row["id"], body, facility_id=tenant[1], session=s, current_user=m) for m in managers)))
    assert sorted(getattr(a, "status_code", 200) for a in answers) == [200, 409]
    assert _batches(tenant, place)[0].available_quantity == 97 and len(_ledger(tenant, place)) == 2
    asks = [StockAdjustmentCreate(inventory_batch_id=batch, quantity=1, reason="Found one more", reference_id=uuid.uuid4()) for _ in managers]
    answers = _run(_together(tenant[0], *(lambda s, a=a, m=m: pharmacy.ask_for_stock_adjustment(a, facility_id=tenant[1], session=s, current_user=m) for a, m in zip(asks, managers))))
    assert sorted(getattr(a, "status_code", 200) for a in answers) == [200, 409]


def test_disposal_of_quarantined_stock_does_not_count_twice(tenant):  # noqa: F811
    place, batch = _stock(tenant)

    async def leave(s, kind, **kw):
        await create_stock_ledger_transaction(s, tenant_id=tenant[2], facility_id=tenant[1], pharmacy_location_id=place, medicine_id=None, inventory_batch_id=batch,
                                              transaction_type=kind, quantity=-10, reference_type="STOCK_QUARANTINE", reference_id=uuid.uuid4(), reason="Broken", **kw)
        await s.commit()
    _call(tenant, lambda s: leave(s, "QUARANTINE_OUT"))
    _call(tenant, lambda s: leave(s, "QUARANTINE_DISPOSAL", affects_available_balance=False))
    [row] = _batches(tenant, place)
    assert (row.available_quantity, row.ledger_difference) == (D(90), 0)
    balance = _call(tenant, lambda s: pharmacy.inventory_balance(tenant[1], place, row.medicine_id, session=s, current_user=_user(tenant)))
    assert balance["on_hand"] == 90
    _run(_exec(tenant[0], "UPDATE inventory_batches SET available_quantity = 88 WHERE id = :i", i=batch))
    assert _batches(tenant, place)[0].ledger_difference == -2


def test_stock_and_ledger_are_searched_by_name_day_and_page(tenant):  # noqa: F811
    place, batch = _stock(tenant, name="Zyrofen")
    assert [b.id for b in _batches(tenant, place, q="zyro")] == [batch] and not _batches(tenant, place, q="nothing")
    _run(_exec(tenant[0], "UPDATE stock_transactions SET created_at = '2026-05-01T19:00:00Z' WHERE inventory_batch_id = :i", i=batch))   # 2 May, 00:30 in India
    days = lambda a, b: len(_ledger(tenant, place, day_from=date(2026, 5, a), day_to=date(2026, 5, b)))  # noqa: E731
    assert (days(1, 1), days(2, 2), days(1, 3)) == (0, 1, 1)
    assert len(_ledger(tenant, place, limit=1)) == 1 and not _ledger(tenant, place, limit=1, page=2)


def test_who_may_sell_at_a_counter_can_be_given_and_taken_back(tenant):  # noqa: F811
    admin, seller = _user(tenant, "hospital_admin"), _person(tenant, "Counter Pharmacist", "pharmacist")
    place, _ = _stock(tenant)
    where = {"current_user": admin, "tenant_id": tenant[2], "facility_id": tenant[1]}
    listed = lambda: next(p.pharmacy_location_ids for p in _call(tenant, lambda s: pharmacy_retail.list_retail_pharmacists(  # noqa: E731
        session=s, _=admin, tenant_id=tenant[2], facility_id=tenant[1])) if str(p.user_id) == seller["sub"])
    take = lambda: _call(tenant, lambda s: pharmacy_retail.withdraw_authorization(uuid.UUID(seller["sub"]), place, session=s, **where))  # noqa: E731
    assert listed() == []
    _refused(take, 404)
    give = PharmacistAuthorizationCreate(user_id=seller["sub"], pharmacy_location_id=place)
    _call(tenant, lambda s: pharmacy_retail.authorize_pharmacist(give, session=s, **where))
    assert listed() == [place]
    take()
    assert listed() == []
    _call(tenant, lambda s: pharmacy_retail.authorize_pharmacist(give, session=s, **where))
    assert listed() == [place]


def test_permissions_and_migration():
    rows = _run(_fetch("public", "SELECT p.code, rp.role FROM public.role_permissions rp JOIN public.permissions p ON p.id = rp.permission_id"
                                 " WHERE p.code LIKE 'PHARMACY_STOCK_ADJUST%'"))
    allowed = {code: {r["role"] for r in rows if r["code"] == code} for code in {r["code"] for r in rows}}
    assert allowed == {"PHARMACY_STOCK_ADJUST": {"store_manager", "hospital_admin"},
                       "PHARMACY_STOCK_ADJUST_REQUEST": {"pharmacist", "store_manager", "hospital_admin"}}
    schema = f"r056_{uuid.uuid4().hex[:8]}"
    _run(_register(schema))
    try:
        _alembic(schema, "upgrade", "head")
        _alembic(schema, "downgrade", "0155")
        assert not _run(_columns(schema, "stock_adjustment_requests"))
        _alembic(schema, "upgrade", "head")
        assert _run(_columns(schema, "stock_adjustment_requests"))
    finally:
        _run(_drop(schema))
