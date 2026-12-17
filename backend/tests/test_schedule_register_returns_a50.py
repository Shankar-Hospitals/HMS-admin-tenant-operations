"""A-50: scheduled-drug returns appear in the Schedule H/H1/X register (negative quantity)."""
import uuid
from datetime import date, datetime, timezone
from decimal import Decimal

import pytest
from sqlalchemy import select

from app.models.tenant.inventory_batch import InventoryBatch
from app.models.tenant.pharmacy_dispense import PharmacyDispenseAllocation, PharmacyDispenseItem
from app.models.tenant.pharmacy_retail_sale import (
    PharmacyRetailInvoice,
    PharmacyRetailReturn,
    PharmacyRetailReturnAllocation,
    PharmacyRetailSale,
    PharmacyRetailSaleAllocation,
    PharmacyRetailSaleItem,
)
from app.models.tenant.returns import PatientReturn, PatientReturnBatchAllocation, PatientReturnItem
from app.models.tenant.stock_transaction import StockTransaction
from app.services.pharmacy_dashboard_service import report_rows
from tests.test_schedule_register_a19 import TZ, ctx, pytestmark  # noqa: F401  (shared fixture and skip marker)

RETURN_DAY = date(2026, 11, 12)


def _at(hour, day=12):
    return datetime(2026, 11, day, hour, tzinfo=timezone.utc)


async def _register(ctx, day=RETURN_DAY, **kw):
    return await report_rows(ctx["session"], report="scheduled-drugs", tenant_id=ctx["tenant"],
                             facility_id=ctx["facility"], pharmacy_location_id=kw.get("location"),
                             timezone_name=TZ, start_date=day, end_date=day, page=1, page_size=200,
                             schedule=kw.get("schedule"))


async def _patient_return(ctx, status, accepted_at, quantity, item_status="ACCEPTED", ref=None):
    s = ctx["session"]
    d1 = ctx["d1"]
    allocation, item, batch = (await s.execute(
        select(PharmacyDispenseAllocation, PharmacyDispenseItem, InventoryBatch)
        .join(PharmacyDispenseItem, PharmacyDispenseItem.id == PharmacyDispenseAllocation.dispense_item_id)
        .join(InventoryBatch, InventoryBatch.id == PharmacyDispenseAllocation.inventory_batch_id)
        .where(PharmacyDispenseItem.dispense_id == d1.id, InventoryBatch.batch_number == "H-001"))).one()
    ret = PatientReturn(id=uuid.uuid4(), tenant_id=ctx["tenant"], facility_id=ctx["facility"],
                        pharmacy_location_id=ctx["loc"].id, patient_id=d1.patient_id, visit_id=d1.visit_id,
                        dispense_id=d1.id, status=status, reference_key=ref or f"RET-{uuid.uuid4().hex[:6]}",
                        return_reason="Adverse reaction", total_return_quantity=quantity,
                        total_return_amount=Decimal("10"), accepted_at=accepted_at)
    s.add(ret)
    await s.flush()
    ret_item = PatientReturnItem(id=uuid.uuid4(), return_id=ret.id, dispense_item_id=item.id,
                                 prescribed_quantity=item.prescribed_quantity, returned_quantity=quantity,
                                 original_unit_price=Decimal("5"), return_amount=Decimal("10"), status=item_status,
                                 restockable=item_status == "ACCEPTED")
    s.add(ret_item)
    await s.flush()
    s.add(PatientReturnBatchAllocation(id=uuid.uuid4(), tenant_id=ctx["tenant"], patient_return_item_id=ret_item.id,
                                       dispense_allocation_id=allocation.id, inventory_batch_id=batch.id,
                                       returned_quantity=quantity, unit_cost=Decimal("1")))
    await s.flush()
    return ret


async def _retail_return(ctx, processed_at, quantity):
    s = ctx["session"]
    sale, allocation = (await s.execute(
        select(PharmacyRetailSale, PharmacyRetailSaleAllocation)
        .join(PharmacyRetailSaleItem, PharmacyRetailSaleItem.sale_id == PharmacyRetailSale.id)
        .join(PharmacyRetailSaleAllocation, PharmacyRetailSaleAllocation.sale_item_id == PharmacyRetailSaleItem.id)
        .where(PharmacyRetailSale.receipt_number == "RCPT-1"))).first()
    invoice = PharmacyRetailInvoice(id=uuid.uuid4(), sale_id=sale.id, tenant_id=ctx["tenant"],
                                    facility_id=ctx["facility"], pharmacy_location_id=ctx["loc"].id,
                                    invoice_number=f"RINV-{uuid.uuid4().hex[:6]}", classification=sale.classification,
                                    subtotal=Decimal("1"), tax=Decimal("0"), discount=Decimal("0"),
                                    total=Decimal("1"))
    s.add(invoice)
    await s.flush()
    ret = PharmacyRetailReturn(id=uuid.uuid4(), sale_id=sale.id, invoice_id=invoice.id, tenant_id=ctx["tenant"],
                               facility_id=ctx["facility"], pharmacy_location_id=ctx["loc"].id,
                               return_number="RRET-1", classification=sale.classification, status="REFUNDED",
                               reason="Wrong strength", total_quantity=quantity, refund_amount=Decimal("1"),
                               idempotency_key=uuid.uuid4().hex, request_hash="h", processed_by=ctx["actor"],
                               processed_at=processed_at)
    txn = StockTransaction(id=uuid.uuid4(), tenant_id=ctx["tenant"], facility_id=ctx["facility"],
                           pharmacy_location_id=ctx["loc"].id, medicine_id=uuid.uuid4(),
                           inventory_batch_id=allocation.inventory_batch_id, transaction_type="RETAIL_RETURN",
                           quantity=quantity, reference_type="pharmacy_retail_return", reference_id=ret.id)
    s.add_all([ret, txn])
    await s.flush()
    s.add(PharmacyRetailReturnAllocation(id=uuid.uuid4(), return_id=ret.id, sale_allocation_id=allocation.id,
                                         inventory_batch_id=allocation.inventory_batch_id, quantity=quantity,
                                         refund_amount=Decimal("1"), stock_transaction_id=txn.id))
    await s.flush()


@pytest.mark.asyncio(loop_scope="module")
async def test_accepted_returns_appear_in_the_register_with_a_negative_quantity(ctx):
    s = ctx["session"]
    await _patient_return(ctx, "REFUNDED", _at(6), Decimal("2"), ref="RET-OPD-1")
    await _patient_return(ctx, "REQUESTED", None, Decimal("1"))                         # not accepted yet
    await _patient_return(ctx, "ACCEPTED", _at(7), Decimal("1"), item_status="REJECTED")  # item not taken back
    await _patient_return(ctx, "RESTOCKED", _at(8, day=13), Decimal("1"))              # another day
    await _retail_return(ctx, _at(9), Decimal("1"))
    await s.commit()

    rows = (await _register(ctx))["items"]
    got = [(r["source"], r["schedule"], r["batch_number"], r["reference"], r["quantity"]) for r in rows]
    assert got == [
        ("OPD_RETURN", "H", "H-001", "RET-OPD-1", Decimal("-2")),
        ("RETAIL_RETURN", "X", "X-001", "RRET-1", Decimal("-1")),
    ]
    opd = rows[0]
    assert (opd["patient_uhid"], opd["prescriber_name"], opd["prescriber_registration_number"]) == (
        "A19-00001", "Dr Test Prescriber", "KMC-24680")
    retail = rows[1]
    assert (retail["patient_name"], retail["prescriber_registration_number"]) == ("Walk In Customer", "KMC-12345")
    assert str(opd["dispensed_at"].tzinfo) == TZ

    only_x = (await _register(ctx, schedule="X"))["items"]
    assert [r["source"] for r in only_x] == ["RETAIL_RETURN"]
    # The dispensing day is unchanged: issues stay positive and returns are listed on the day they came back.
    issued_day = (await _register(ctx, day=date(2026, 11, 10)))["items"]
    assert all(r["quantity"] > 0 for r in issued_day) and len(issued_day) == 4
