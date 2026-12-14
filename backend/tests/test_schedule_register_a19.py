"""A-19: Schedule H/H1/X register built from dispensing and retail sale records."""
import csv
import io
import os
import socket
import uuid
from datetime import date, datetime, timezone
from decimal import Decimal
from urllib.parse import urlparse

import pytest
import pytest_asyncio
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.api.v1.pharmacy_dashboard import export_report, report_catalogue, schedule_register_pdf
from app.db.base import Base
from app.models.tenant import InventoryBatch, PharmacyLocation
from app.models.tenant.doctor import Doctor
from app.models.tenant.dosage_form import DosageForm
from app.models.tenant.generic_medicine import GenericMedicine
from app.models.tenant.medicine_product import MedicineProduct
from app.models.tenant.patient import Patient
from app.models.tenant.pharmacy_dispense import PharmacyDispense, PharmacyDispenseAllocation, PharmacyDispenseItem
from app.models.tenant.pharmacy_retail_sale import PharmacyRetailSale, PharmacyRetailSaleAllocation, PharmacyRetailSaleItem
from app.models.tenant.prescription import Prescription, PrescriptionItem
from app.models.tenant.stock_transaction import StockTransaction
from app.models.tenant.visit import Visit
from app.services.pharmacy_dashboard_service import report_rows

PG_URL = os.environ.get("DATABASE_URL", "postgresql+asyncpg://hospital_user:hospital_pass@localhost:5433/hospital")
TZ = "Asia/Kolkata"
DAY = date(2026, 11, 10)


def _reachable():
    parsed = urlparse(PG_URL.replace("+asyncpg", ""))
    try:
        with socket.create_connection((parsed.hostname or "localhost", parsed.port or 5432), timeout=1.5):
            return True
    except OSError:
        return False


pytestmark = pytest.mark.skipif(not _reachable(), reason="PostgreSQL is not reachable")


def _utc(hour, minute=0, day=10):
    return datetime(2026, 11, day, hour, minute, tzinfo=timezone.utc)


@pytest_asyncio.fixture(scope="module", loop_scope="module")
async def ctx():
    engine = create_async_engine(PG_URL, pool_pre_ping=True)
    schema = f"a19_{uuid.uuid4().hex[:8]}"
    async with engine.begin() as connection:
        await connection.execute(text(f'CREATE SCHEMA "{schema}"'))
        await connection.execute(text(f'SET search_path TO "{schema}", public'))
        tables = [table for table in Base.metadata.sorted_tables if table.schema is None]
        await connection.run_sync(lambda sync: Base.metadata.create_all(sync, tables=tables))
    maker = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
    session = maker()
    await session.execute(text(f'SET search_path TO "{schema}", public'))

    tenant, facility, other_facility, actor = (uuid.uuid4() for _ in range(4))
    loc = PharmacyLocation(id=uuid.uuid4(), tenant_id=tenant, facility_id=facility, location_code="A19", location_name="Main", location_type="PHARMACY", active=True)
    other_loc = PharmacyLocation(id=uuid.uuid4(), tenant_id=tenant, facility_id=other_facility, location_code="A19-B", location_name="Other", location_type="PHARMACY", active=True)
    generic = GenericMedicine(id=uuid.uuid4(), code="GEN", name="Generic")
    form = DosageForm(id=uuid.uuid4(), code="TAB", name="Tablet", calculation_type="UNIT")
    session.add_all([loc, other_loc, generic, form])
    await session.flush()

    def product(code, category, brand):
        return MedicineProduct(id=uuid.uuid4(), code=code, generic_medicine_id=generic.id, dosage_form_id=form.id,
                               brand_name=brand, strength="10 mg", schedule_category=category)

    p_h = product("P-H", "SCHEDULE_H", "Hdrug")
    p_h1 = product("P-H1", "Schedule H1", "Hone")
    p_x = product("P-X", "x", "Xdrug")
    p_otc = product("P-OTC", "OTC", "Overthecounter")
    p_none = product("P-NONE", None, "Unclassified")
    session.add_all([p_h, p_h1, p_x, p_otc, p_none])
    await session.flush()

    def batch(prod, number, location=loc, fac=facility):
        return InventoryBatch(id=uuid.uuid4(), tenant_id=tenant, facility_id=fac, pharmacy_location_id=location.id,
                              medicine_id=prod.id, batch_number=number, expiry_date=date(2028, 1, 31),
                              purchase_rate=Decimal("1"), received_quantity=Decimal("100"),
                              available_quantity=Decimal("100"), reserved_quantity=Decimal("0"), status="ACTIVE")

    b_h, b_h_2, b_h1, b_x, b_otc, b_other = (batch(p_h, "H-001"), batch(p_h, "H-002"), batch(p_h1, "H1-001"),
                                              batch(p_x, "X-001"), batch(p_otc, "OTC-001"),
                                              batch(p_h, "H-OTHER", other_loc, other_facility))
    doctor = Doctor(id=uuid.uuid4(), user_id=uuid.uuid4(), full_name="Dr Test Prescriber", specialization="General",
                    registration_number="KMC-24680")  # A-46
    patient = Patient(id=uuid.uuid4(), uhid="A19-00001", first_name="Test", last_name="Patient", gender="other", phone="9000000000")
    session.add_all([b_h, b_h_2, b_h1, b_x, b_otc, b_other, doctor, patient])
    await session.flush()

    async def dispense(lines, completed_at, *, fac=facility, location=loc):
        """lines: (product, batch, qty, allocation_status)."""
        visit = Visit(id=uuid.uuid4(), patient_id=patient.id, uhid=patient.uhid)
        session.add(visit)
        await session.flush()
        rx = Prescription(id=uuid.uuid4(), visit_id=visit.id, uhid=patient.uhid, doctor_id=doctor.id)
        session.add(rx)
        await session.flush()
        d = PharmacyDispense(id=uuid.uuid4(), tenant_id=tenant, facility_id=fac, pharmacy_location_id=location.id,
                             prescription_id=rx.id, visit_id=visit.id, patient_id=patient.id,
                             status="CONFIRMED", completed_at=completed_at)
        session.add(d)
        await session.flush()
        for prod, inv, qty, status in lines:
            rx_item = PrescriptionItem(id=uuid.uuid4(), prescription_id=rx.id, medicine=prod.brand_name, medicine_product_id=prod.id)
            session.add(rx_item)
            await session.flush()
            item = PharmacyDispenseItem(id=uuid.uuid4(), dispense_id=d.id, prescription_item_id=rx_item.id,
                                        prescribed_medicine_product_id=prod.id, prescribed_name_snapshot=prod.brand_name,
                                        prescribed_quantity=qty, internal_confirmed_quantity=qty)
            session.add(item)
            await session.flush()
            txn_id = None
            if status == "CONSUMED":
                txn = StockTransaction(id=uuid.uuid4(), tenant_id=tenant, facility_id=fac, pharmacy_location_id=location.id,
                                       medicine_id=prod.id, inventory_batch_id=inv.id, transaction_type="DISPENSE",
                                       quantity=-qty, reference_type="pharmacy_dispense", reference_id=uuid.uuid4())
                session.add(txn)
                await session.flush()
                txn_id = txn.id
            session.add(PharmacyDispenseAllocation(
                id=uuid.uuid4(), dispense_item_id=item.id, tenant_id=tenant, facility_id=fac,
                pharmacy_location_id=location.id, inventory_batch_id=inv.id, allocated_quantity=qty,
                confirmed_dispensed_quantity=qty if status == "CONSUMED" else Decimal("0"),
                stock_transaction_id=txn_id, status=status))
        await session.flush()
        return d

    # In range (10 Nov IST): H split over two batches, H1, OTC (must be excluded), a proposed H line (not issued).
    d1 = await dispense([(p_h, b_h, Decimal("4"), "CONSUMED"), (p_h1, b_h1, Decimal("2"), "CONSUMED"),
                         (p_otc, b_otc, Decimal("10"), "CONSUMED"), (p_none, b_otc, Decimal("1"), "CONSUMED")], _utc(5))
    d2 = await dispense([(p_h, b_h_2, Decimal("3"), "CONSUMED"), (p_h1, b_h1, Decimal("5"), "PROPOSED")], _utc(9, 15))
    # 9 Nov 18:00 UTC is 9 Nov 23:30 IST, so it belongs to the 9 Nov register, not 10 Nov.
    await dispense([(p_h, b_h, Decimal("7"), "CONSUMED")], _utc(18, 0, day=9))
    # Other facility of the same tenant.
    await dispense([(p_h, b_other, Decimal("9"), "CONSUMED")], _utc(6), fac=other_facility, location=other_loc)

    # Retail counter sale of a Schedule X drug, fully dispensed, plus one that was never dispensed.
    async def retail(prod, inv, qty, status, dispensed_at, receipt):
        sale = PharmacyRetailSale(id=uuid.uuid4(), tenant_id=tenant, facility_id=facility, pharmacy_location_id=loc.id,
                                  classification="EXTERNAL_PRESCRIPTION", status=status, controlled_sale=True,
                                  customer_reference="WALKIN-1", patient_name="Walk In Customer",
                                  prescriber_name="Dr Outside", prescriber_registration_number="KMC-12345",
                                  dispensed_at=dispensed_at, receipt_number=receipt, idempotency_key=uuid.uuid4().hex,
                                  request_hash="h", created_by=actor)
        session.add(sale)
        await session.flush()
        item = PharmacyRetailSaleItem(id=uuid.uuid4(), sale_id=sale.id, medicine_product_id=prod.id,
                                      medicine_name_snapshot=prod.brand_name, quantity=qty, requires_prescription=True,
                                      is_controlled_drug=True, unit_price=Decimal("1"), line_subtotal=qty,
                                      line_tax=Decimal("0"), line_total=qty)
        txn = StockTransaction(id=uuid.uuid4(), tenant_id=tenant, facility_id=facility, pharmacy_location_id=loc.id,
                               medicine_id=prod.id, inventory_batch_id=inv.id, transaction_type="RETAIL_SALE",
                               quantity=-qty, reference_type="pharmacy_retail_sale", reference_id=sale.id)
        session.add_all([item, txn])
        await session.flush()
        session.add(PharmacyRetailSaleAllocation(id=uuid.uuid4(), sale_item_id=item.id, inventory_batch_id=inv.id,
                                                 quantity=qty, unit_price=Decimal("1"), stock_transaction_id=txn.id))
        await session.flush()

    await retail(p_x, b_x, Decimal("1"), "FULLY_DISPENSED", _utc(7), "RCPT-1")
    await retail(p_x, b_x, Decimal("6"), "VERIFIED", None, "RCPT-2")
    await session.commit()

    yield {"session": session, "tenant": tenant, "facility": facility, "actor": actor, "loc": loc,
           "d1": d1, "d2": d2, "p_h": p_h}
    await session.close()
    async with engine.begin() as connection:
        await connection.execute(text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))
    await engine.dispose()


async def _register(ctx, **kw):
    return await report_rows(ctx["session"], report="scheduled-drugs", tenant_id=ctx["tenant"],
                             facility_id=ctx["facility"], pharmacy_location_id=kw.get("location"),
                             timezone_name=TZ, start_date=DAY, end_date=DAY, page=1, page_size=200,
                             schedule=kw.get("schedule"))


@pytest.mark.asyncio(loop_scope="module")
async def test_register_has_only_issued_scheduled_drugs_and_matches_dispense_records(ctx):
    result = await _register(ctx)
    rows = result["items"]
    assert result["total"] == 4
    got = sorted((r["source"], r["schedule"], r["batch_number"], r["quantity"]) for r in rows)
    assert got == sorted([
        ("OPD", "H", "H-001", Decimal("4")),
        ("OPD", "H1", "H1-001", Decimal("2")),
        ("OPD", "H", "H-002", Decimal("3")),
        ("RETAIL", "X", "X-001", Decimal("1")),
    ])
    # No OTC/unclassified products, nothing proposed but not issued, nothing from 9 Nov IST or another facility.
    assert {r["product_name"] for r in rows} == {"Hdrug", "Hone", "Xdrug"}
    assert [r["dispensed_at"] for r in rows] == sorted(r["dispensed_at"] for r in rows)
    assert str(rows[0]["dispensed_at"].tzinfo) == TZ

    opd = next(r for r in rows if r["batch_number"] == "H-001")
    assert opd["reference"] == str(ctx["d1"].id)
    assert opd["patient_uhid"] == "A19-00001"
    assert opd["prescriber_name"] == "Dr Test Prescriber"
    assert opd["prescriber_registration_number"] == "KMC-24680"   # A-46
    walk_in = next(r for r in rows if r["source"] == "RETAIL")
    assert (walk_in["reference"], walk_in["patient_name"], walk_in["prescriber_registration_number"]) == (
        "RCPT-1", "Walk In Customer", "KMC-12345")


@pytest.mark.asyncio(loop_scope="module")
async def test_register_filters_by_schedule_and_date(ctx):
    only_h1 = await _register(ctx, schedule="H1")
    assert [(r["schedule"], r["quantity"]) for r in only_h1["items"]] == [("H1", Decimal("2"))]

    day_before = await report_rows(ctx["session"], report="scheduled-drugs", tenant_id=ctx["tenant"],
                                   facility_id=ctx["facility"], pharmacy_location_id=None, timezone_name=TZ,
                                   start_date=date(2026, 11, 9), end_date=date(2026, 11, 9), page=1, page_size=50)
    assert [(r["batch_number"], r["quantity"]) for r in day_before["items"]] == [("H-001", Decimal("7"))]


@pytest.mark.asyncio(loop_scope="module")
async def test_catalogue_csv_and_pdf_exports(ctx):
    pharmacist = {"sub": str(ctx["actor"]), "role": "pharmacist", "timezone": TZ}
    assert "scheduled-drugs" in await report_catalogue(current_user=pharmacist)

    common = dict(start_date=DAY, end_date=DAY, pharmacy_location_id=None, medicine_id=None, batch_number=None,
                  session=ctx["session"], current_user=pharmacist, tenant_id=ctx["tenant"], facility_id=ctx["facility"])
    response = await export_report(report="scheduled-drugs", supplier_id=None, report_status=None, alert_type=None,
                                   schedule=None, **common)
    body = "".join([chunk async for chunk in response.body_iterator])
    data_lines = [line for line in body.splitlines() if not line.startswith("#")]
    parsed = list(csv.DictReader(io.StringIO("\n".join(data_lines))))
    assert len(parsed) == 4
    assert sum(Decimal(row["quantity"]) for row in parsed) == Decimal("10")
    assert {row["schedule"] for row in parsed} == {"H", "H1", "X"}

    pdf = await schedule_register_pdf(schedule="X", **common)
    content = b"".join([chunk async for chunk in pdf.body_iterator])
    assert pdf.media_type == "application/pdf"
    assert content.startswith(b"%PDF")
