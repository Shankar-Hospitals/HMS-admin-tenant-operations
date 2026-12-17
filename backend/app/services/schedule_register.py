"""A-19: Schedule H / H1 / X drug register.

Built from what actually left the shelf: OPD dispense allocations that were consumed (stock
transaction written) and fully dispensed retail sales. Only products whose ``schedule_category``
normalises to H, H1 or X are included.

A-50: returns are shown too, with a negative quantity: OPD patient returns once accepted back into stock (source
``OPD_RETURN``, the original prescriber, the return reference) and counter-sale returns (``RETAIL_RETURN``). ``schedule_category`` is free text in the product master
("SCHEDULE_H", "Schedule H1", "H-1", "X" ...), so it is normalised in SQL rather than matched
exactly.
"""
from __future__ import annotations

import io
from datetime import datetime
from decimal import Decimal
from typing import Any
from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.tenant.doctor import Doctor
from app.models.tenant.inventory_batch import InventoryBatch
from app.models.tenant.medicine_product import MedicineProduct
from app.models.tenant.patient import Patient
from app.models.tenant.pharmacy_dispense import (
    PharmacyDispense,
    PharmacyDispenseAllocation,
    PharmacyDispenseItem,
)
from app.models.tenant.pharmacy_retail_sale import (
    PharmacyRetailSale,
    PharmacyRetailSaleAllocation,
    PharmacyRetailSaleItem,
)
from app.models.tenant.prescription import Prescription
from app.models.tenant.pharmacy_retail_sale import PharmacyRetailReturn, PharmacyRetailReturnAllocation
from app.models.tenant.returns import PatientReturn, PatientReturnBatchAllocation, PatientReturnItem

# Patient returns whose medicine came back into the pharmacy's stock.
ACCEPTED_RETURN_STATUSES = ("ACCEPTED", "REFUND_PENDING", "REFUNDED", "RESTOCKED")

SCHEDULES = ("H", "H1", "X")

REGISTER_COLUMNS = (
    "dispensed_at", "schedule", "source", "reference", "patient_name", "patient_uhid",
    "prescriber_name", "prescriber_registration_number", "product_name", "strength",
    "batch_number", "expiry_date", "quantity",
)


def schedule_code(column):
    """SQL expression turning 'SCHEDULE_H1' / 'Schedule H-1' / 'h1' into 'H1'."""
    stripped = func.regexp_replace(func.coalesce(column, ""), r"^\s*schedule", "", "i")
    return func.upper(func.regexp_replace(stripped, r"[\s_-]", "", "g"))


def _name(first: str | None, last: str | None) -> str:
    return " ".join(part for part in (first, last) if part).strip()


async def register_rows(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    facility_id: UUID,
    start: datetime,
    end: datetime,
    zone: ZoneInfo,
    pharmacy_location_id: UUID | None = None,
    schedule: str | None = None,
    medicine_id: UUID | None = None,
    batch_number: str | None = None,
) -> list[dict[str, Any]]:
    """All register rows in [start, end), oldest first. One row per batch issued."""
    wanted = (schedule,) if schedule else SCHEDULES

    # OPD prescriptions dispensed by the hospital pharmacy.
    product_id = func.coalesce(
        PharmacyDispenseItem.dispensed_medicine_product_id,
        PharmacyDispenseItem.prescribed_medicine_product_id,
    )
    code = schedule_code(MedicineProduct.schedule_category)
    opd = (
        select(
            PharmacyDispense.completed_at, code, PharmacyDispense.id,
            Patient.first_name, Patient.last_name, Patient.uhid, Doctor.full_name, Doctor.registration_number,
            MedicineProduct.brand_name, MedicineProduct.code, MedicineProduct.strength,
            PharmacyDispenseItem.prescribed_name_snapshot,
            InventoryBatch.batch_number, InventoryBatch.expiry_date,
            PharmacyDispenseAllocation.confirmed_dispensed_quantity,
        )
        .select_from(PharmacyDispenseAllocation)
        .join(PharmacyDispenseItem, PharmacyDispenseItem.id == PharmacyDispenseAllocation.dispense_item_id)
        .join(PharmacyDispense, PharmacyDispense.id == PharmacyDispenseItem.dispense_id)
        .join(MedicineProduct, MedicineProduct.id == product_id)
        .join(InventoryBatch, InventoryBatch.id == PharmacyDispenseAllocation.inventory_batch_id)
        .join(Patient, Patient.id == PharmacyDispense.patient_id)
        .join(Prescription, Prescription.id == PharmacyDispense.prescription_id)
        .outerjoin(Doctor, Doctor.id == Prescription.doctor_id)
        .where(
            PharmacyDispense.tenant_id == tenant_id,
            PharmacyDispense.facility_id == facility_id,
            PharmacyDispenseAllocation.status == "CONSUMED",
            PharmacyDispenseAllocation.stock_transaction_id.is_not(None),
            PharmacyDispenseAllocation.confirmed_dispensed_quantity > 0,
            PharmacyDispense.completed_at >= start,
            PharmacyDispense.completed_at < end,
            code.in_(wanted),
        )
    )
    # Walk-in / external-prescription counter sales.
    retail = (
        select(
            PharmacyRetailSale.dispensed_at, code, PharmacyRetailSale.receipt_number, PharmacyRetailSale.id,
            PharmacyRetailSale.patient_name, Patient.first_name, Patient.last_name, Patient.uhid,
            PharmacyRetailSale.customer_reference,
            PharmacyRetailSale.prescriber_name, PharmacyRetailSale.prescriber_registration_number,
            MedicineProduct.brand_name, MedicineProduct.code, MedicineProduct.strength,
            PharmacyRetailSaleItem.medicine_name_snapshot,
            InventoryBatch.batch_number, InventoryBatch.expiry_date,
            PharmacyRetailSaleAllocation.quantity,
        )
        .select_from(PharmacyRetailSaleAllocation)
        .join(PharmacyRetailSaleItem, PharmacyRetailSaleItem.id == PharmacyRetailSaleAllocation.sale_item_id)
        .join(PharmacyRetailSale, PharmacyRetailSale.id == PharmacyRetailSaleItem.sale_id)
        .join(MedicineProduct, MedicineProduct.id == PharmacyRetailSaleItem.medicine_product_id)
        .join(InventoryBatch, InventoryBatch.id == PharmacyRetailSaleAllocation.inventory_batch_id)
        .outerjoin(Patient, Patient.id == PharmacyRetailSale.patient_id)
        .where(
            PharmacyRetailSale.tenant_id == tenant_id,
            PharmacyRetailSale.facility_id == facility_id,
            PharmacyRetailSale.status == "FULLY_DISPENSED",
            PharmacyRetailSale.dispensed_at >= start,
            PharmacyRetailSale.dispensed_at < end,
            code.in_(wanted),
        )
    )
    # A-50: OPD patient returns accepted back into stock (only the items accepted as restockable).
    opd_returns = (
        select(
            PatientReturn.accepted_at, code, PatientReturn.reference_key,
            Patient.first_name, Patient.last_name, Patient.uhid, Doctor.full_name, Doctor.registration_number,
            MedicineProduct.brand_name, MedicineProduct.code, MedicineProduct.strength,
            PharmacyDispenseItem.prescribed_name_snapshot,
            InventoryBatch.batch_number, InventoryBatch.expiry_date,
            PatientReturnBatchAllocation.returned_quantity,
        )
        .select_from(PatientReturnBatchAllocation)
        .join(PatientReturnItem, PatientReturnItem.id == PatientReturnBatchAllocation.patient_return_item_id)
        .join(PatientReturn, PatientReturn.id == PatientReturnItem.return_id)
        .join(PharmacyDispenseAllocation,
              PharmacyDispenseAllocation.id == PatientReturnBatchAllocation.dispense_allocation_id)
        .join(PharmacyDispenseItem, PharmacyDispenseItem.id == PharmacyDispenseAllocation.dispense_item_id)
        .join(PharmacyDispense, PharmacyDispense.id == PharmacyDispenseItem.dispense_id)
        .join(MedicineProduct, MedicineProduct.id == product_id)
        .join(InventoryBatch, InventoryBatch.id == PatientReturnBatchAllocation.inventory_batch_id)
        .join(Patient, Patient.id == PatientReturn.patient_id)
        .join(Prescription, Prescription.id == PharmacyDispense.prescription_id)
        .outerjoin(Doctor, Doctor.id == Prescription.doctor_id)
        .where(
            PatientReturn.tenant_id == tenant_id,
            PatientReturn.facility_id == facility_id,
            PatientReturn.status.in_(ACCEPTED_RETURN_STATUSES),
            PatientReturnItem.status == "ACCEPTED",
            PatientReturn.accepted_at >= start,
            PatientReturn.accepted_at < end,
            code.in_(wanted),
        )
    )
    # A-50: counter-sale returns.
    retail_returns = (
        select(
            PharmacyRetailReturn.processed_at, code, PharmacyRetailReturn.return_number,
            PharmacyRetailSale.patient_name, Patient.first_name, Patient.last_name, Patient.uhid,
            PharmacyRetailSale.customer_reference,
            PharmacyRetailSale.prescriber_name, PharmacyRetailSale.prescriber_registration_number,
            MedicineProduct.brand_name, MedicineProduct.code, MedicineProduct.strength,
            PharmacyRetailSaleItem.medicine_name_snapshot,
            InventoryBatch.batch_number, InventoryBatch.expiry_date,
            PharmacyRetailReturnAllocation.quantity,
        )
        .select_from(PharmacyRetailReturnAllocation)
        .join(PharmacyRetailReturn, PharmacyRetailReturn.id == PharmacyRetailReturnAllocation.return_id)
        .join(PharmacyRetailSaleAllocation,
              PharmacyRetailSaleAllocation.id == PharmacyRetailReturnAllocation.sale_allocation_id)
        .join(PharmacyRetailSaleItem, PharmacyRetailSaleItem.id == PharmacyRetailSaleAllocation.sale_item_id)
        .join(PharmacyRetailSale, PharmacyRetailSale.id == PharmacyRetailSaleItem.sale_id)
        .join(MedicineProduct, MedicineProduct.id == PharmacyRetailSaleItem.medicine_product_id)
        .join(InventoryBatch, InventoryBatch.id == PharmacyRetailReturnAllocation.inventory_batch_id)
        .outerjoin(Patient, Patient.id == PharmacyRetailSale.patient_id)
        .where(
            PharmacyRetailReturn.tenant_id == tenant_id,
            PharmacyRetailReturn.facility_id == facility_id,
            PharmacyRetailReturn.processed_at >= start,
            PharmacyRetailReturn.processed_at < end,
            code.in_(wanted),
        )
    )
    if pharmacy_location_id:
        opd = opd.where(PharmacyDispense.pharmacy_location_id == pharmacy_location_id)
        retail = retail.where(PharmacyRetailSale.pharmacy_location_id == pharmacy_location_id)
        opd_returns = opd_returns.where(PatientReturn.pharmacy_location_id == pharmacy_location_id)
        retail_returns = retail_returns.where(PharmacyRetailReturn.pharmacy_location_id == pharmacy_location_id)
    if medicine_id:
        opd = opd.where(product_id == medicine_id)
        retail = retail.where(PharmacyRetailSaleItem.medicine_product_id == medicine_id)
        opd_returns = opd_returns.where(product_id == medicine_id)
        retail_returns = retail_returns.where(PharmacyRetailSaleItem.medicine_product_id == medicine_id)
    if batch_number:
        opd = opd.where(InventoryBatch.batch_number == batch_number)
        retail = retail.where(InventoryBatch.batch_number == batch_number)
        opd_returns = opd_returns.where(InventoryBatch.batch_number == batch_number)
        retail_returns = retail_returns.where(InventoryBatch.batch_number == batch_number)

    rows: list[dict[str, Any]] = []
    for (at, sched, dispense_id, first, last, uhid, doctor, doctor_reg, brand, code_, strength, snapshot,
         batch, expiry, qty) in (await session.execute(opd)).all():
        rows.append({
            "dispensed_at": at.astimezone(zone), "schedule": sched, "source": "OPD",
            "reference": str(dispense_id), "patient_name": _name(first, last), "patient_uhid": uhid,
            "prescriber_name": doctor or "", "prescriber_registration_number": doctor_reg or "",  # A-46
            "product_name": brand or snapshot or code_, "strength": strength or "",
            "batch_number": batch, "expiry_date": expiry, "quantity": Decimal(qty),
        })
    for (at, sched, receipt, sale_id, sale_patient, first, last, uhid, customer_ref, prescriber,
         prescriber_reg, brand, code_, strength, snapshot, batch, expiry, qty) in (await session.execute(retail)).all():
        rows.append({
            "dispensed_at": at.astimezone(zone), "schedule": sched, "source": "RETAIL",
            "reference": receipt or str(sale_id),
            "patient_name": sale_patient or _name(first, last),
            "patient_uhid": uhid or customer_ref,
            "prescriber_name": prescriber or "", "prescriber_registration_number": prescriber_reg or "",
            "product_name": brand or snapshot or code_, "strength": strength or "",
            "batch_number": batch, "expiry_date": expiry, "quantity": Decimal(qty),
        })
    for (at, sched, reference, first, last, uhid, doctor, doctor_reg, brand, code_, strength, snapshot,
         batch, expiry, qty) in (await session.execute(opd_returns)).all():
        rows.append({
            "dispensed_at": at.astimezone(zone), "schedule": sched, "source": "OPD_RETURN",
            "reference": reference, "patient_name": _name(first, last), "patient_uhid": uhid,
            "prescriber_name": doctor or "", "prescriber_registration_number": doctor_reg or "",
            "product_name": brand or snapshot or code_, "strength": strength or "",
            "batch_number": batch, "expiry_date": expiry, "quantity": -Decimal(qty),
        })
    for (at, sched, return_number, sale_patient, first, last, uhid, customer_ref, prescriber, prescriber_reg,
         brand, code_, strength, snapshot, batch, expiry, qty) in (await session.execute(retail_returns)).all():
        rows.append({
            "dispensed_at": at.astimezone(zone), "schedule": sched, "source": "RETAIL_RETURN",
            "reference": return_number, "patient_name": sale_patient or _name(first, last),
            "patient_uhid": uhid or customer_ref,
            "prescriber_name": prescriber or "", "prescriber_registration_number": prescriber_reg or "",
            "product_name": brand or snapshot or code_, "strength": strength or "",
            "batch_number": batch, "expiry_date": expiry, "quantity": -Decimal(qty),
        })
    rows.sort(key=lambda row: (row["dispensed_at"], row["source"], row["reference"], row["batch_number"]))
    return rows


def build_register_pdf(rows: list[dict[str, Any]], *, title: str, subtitle: str) -> bytes:
    """Landscape A4 register. Text is escaped; reportlab is CPU-only (run via to_thread)."""
    from xml.sax.saxutils import escape

    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    styles = getSampleStyleSheet()
    cell = styles["BodyText"].clone("cell", fontSize=7, leading=8.5)
    head = cell.clone("head", fontName="Helvetica-Bold")
    headers = ["Date / time", "Sch.", "Src", "Reference", "Patient", "UHID", "Prescriber",
               "Reg. no.", "Product", "Batch", "Expiry", "Qty"]
    data = [[Paragraph(h, head) for h in headers]]
    for row in rows:
        values = [
            row["dispensed_at"].strftime("%d-%m-%Y %H:%M"), row["schedule"], row["source"].replace("_", " "),
            row["reference"], row["patient_name"], row["patient_uhid"] or "", row["prescriber_name"],
            row["prescriber_registration_number"], f"{row['product_name']} {row['strength']}".strip(),
            row["batch_number"], row["expiry_date"].strftime("%m-%Y") if row["expiry_date"] else "",
            f"{row['quantity'].normalize():f}",
        ]
        data.append([Paragraph(escape(str(v)), cell) for v in values])
    if len(data) == 1:
        data.append([Paragraph("No scheduled drugs dispensed in this period.", cell)] + [""] * (len(headers) - 1))
    widths = [24, 9, 12, 30, 34, 22, 30, 20, 44, 20, 13, 12]
    table = Table(data, colWidths=[w * mm for w in widths], repeatRows=1)
    table.setStyle(TableStyle([
        ("GRID", (0, 0), (-1, -1), 0.25, colors.grey),
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#e5e7eb")),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
    ]))
    buffer = io.BytesIO()
    doc = SimpleDocTemplate(buffer, pagesize=landscape(A4), leftMargin=8 * mm, rightMargin=8 * mm,
                            topMargin=10 * mm, bottomMargin=10 * mm, title=title)
    doc.build([Paragraph(escape(title), styles["Title"]), Paragraph(escape(subtitle), styles["Normal"]),
               Spacer(1, 4 * mm), table])
    return buffer.getvalue()
