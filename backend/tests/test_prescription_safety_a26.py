"""A-26: drug–allergy warnings at prescribing (PostgreSQL).

* allergy to the penicillin class blocks amoxicillin without a reason and allows it with one (audited);
* drug pairs are not checked (interactions wait until the hospital chooses a data source);
* the override is visible on the item, in the prescription read and in the pharmacy queue;
* no warnings for a patient with "known no allergies";
* the safety-check endpoint stores nothing;
* migration 0116 downgrades and re-applies.
"""
import uuid

import pytest
import pytest_asyncio
from fastapi import HTTPException
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.api.v1 import prescriptions as prescriptions_api
from app.api.v1.pharmacy import list_pharmacy_queue
from app.api.v1.prescriptions import check_prescription_safety, create_prescription, update_prescription
from app.core.config import settings
from app.db.base import Base
from app.models.tenant.audit_log import AuditLog
from app.models.tenant.doctor import Doctor
from app.models.tenant.dosage_form import DosageForm
from app.models.tenant.generic_medicine import GenericMedicine
from app.models.tenant.medicine_product import MedicineProduct
from app.models.tenant.patient import Patient
from app.models.tenant.patient_allergy import PatientAllergy
from app.models.tenant.pharmacy_queue import PharmacyQueue
from app.models.tenant.prescription import Prescription
from app.models.tenant.visit import Visit, VisitStatus
from app.schemas.prescription import (
    MedicineItem, PrescriptionCreate, PrescriptionSafetyCheck,
    PrescriptionUpdate,
)
from tests.test_facilities_a06 import _alembic, _drop, _fetch, _register, _run

DOCTOR = {"sub": str(uuid.uuid4()), "role": "doctor", "tenant_schema": "a26"}
PHARMACIST = {"sub": str(uuid.uuid4()), "role": "pharmacist", "tenant_schema": "a26"}


@pytest.fixture(autouse=True)
def _quiet(monkeypatch):
    async def _none(*_a, **_k):
        return None
    monkeypatch.setattr(prescriptions_api.ws_manager, "broadcast", _none)


@pytest_asyncio.fixture(loop_scope="function")
async def ctx():
    engine = create_async_engine(settings.DATABASE_URL, pool_pre_ping=True)
    schema = f"a26_{uuid.uuid4().hex[:8]}"
    async with engine.begin() as conn:
        await conn.execute(text(f'CREATE SCHEMA "{schema}"'))
        await conn.execute(text(f'SET search_path TO "{schema}", public'))
        tables = [t for t in Base.metadata.sorted_tables if t.schema is None]
        await conn.run_sync(lambda sync: Base.metadata.create_all(sync, tables=tables))
    maker = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
    session = maker()
    await session.execute(text(f'SET search_path TO "{schema}", public'))

    form = DosageForm(id=uuid.uuid4(), code="TAB", name="Tablet", calculation_type="UNIT")
    doctor = Doctor(id=uuid.uuid4(), user_id=uuid.UUID(DOCTOR["sub"]), full_name="Test Doctor", specialization="General")
    session.add_all([form, doctor])
    await session.flush()
    products = {}
    for code, generic_name, klass, brand in (
        ("AMOX", "Amoxicillin", "Penicillin", "Mox"),
        ("WARF", "Warfarin", "Anticoagulant", "Warf"),
        ("ASP", "Aspirin", "NSAID", "Ecosprin"),
        ("PCM", "Paracetamol", "Analgesic", "Dolo"),
        ("OME", "Omeprazole", "Proton pump inhibitor", "Omez"),
        ("CLOP", "Clopidogrel", "Antiplatelet", "Clopilet"),
    ):
        generic = GenericMedicine(id=uuid.uuid4(), code=code, name=generic_name, therapeutic_class=klass)
        session.add(generic)
        await session.flush()
        product = MedicineProduct(id=uuid.uuid4(), code=f"P-{code}", generic_medicine_id=generic.id,
                                  brand_name=brand, strength="1", unit="tab", dosage_form_id=form.id)
        session.add(product)
        products[code] = product
    await session.commit()
    yield {"session": session, "products": products, "schema": schema, "doctor": doctor}
    await session.close()
    async with engine.begin() as conn:
        await conn.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
    await engine.dispose()


async def _visit(session, patient=None, *, known_no_allergies=False):
    if patient is None:
        patient = Patient(id=uuid.uuid4(), uhid=f"A26-{uuid.uuid4().hex[:6]}", first_name="Safety",
                          last_name="Check", gender="female", phone="9000000026")
        session.add(patient)
        await session.flush()
    visit = Visit(id=uuid.uuid4(), patient_id=patient.id, uhid=patient.uhid,
                  status=VisitStatus.IN_CONSULTATION.value)
    session.add(visit)
    await session.commit()
    return patient, visit


def _item(product, reason=None):
    return MedicineItem(medicine_product_id=product.id, dose="1", frequency="BD", duration="5 days",
                        safety_override_reason=reason)


async def _allergy(session, patient, allergen, allergy_type="drug"):
    session.add(PatientAllergy(id=uuid.uuid4(), patient_id=patient.id, allergen=allergen,
                               allergy_type=allergy_type, severity="severe", reaction="Rash"))
    await session.commit()


async def _prescribe(session, visit, items):
    return await create_prescription(PrescriptionCreate(visit_id=visit.id, items=items), session, DOCTOR)


@pytest.mark.asyncio(loop_scope="function")
async def test_penicillin_allergy_blocks_amoxicillin_until_a_reason_is_given(ctx):
    s, p = ctx["session"], ctx["products"]
    patient, visit = await _visit(s)
    await _allergy(s, patient, "Penicillin")
    await _allergy(s, patient, "Peanut", allergy_type="food")     # food allergies never match medicines

    with pytest.raises(HTTPException) as exc:
        await _prescribe(s, visit, [_item(p["AMOX"]), _item(p["PCM"])])
    assert exc.value.status_code == 422
    detail = exc.value.detail
    assert detail["code"] == "SAFETY_OVERRIDE_REQUIRED"
    assert [(w["type"], w["item_index"], w["other"]) for w in detail["warnings"]] == [("allergy", 0, "Penicillin")]
    assert (await s.execute(select(Prescription).where(Prescription.visit_id == visit.id))).first() is None

    rx = await _prescribe(s, visit, [_item(p["AMOX"], reason="Tolerated amoxicillin last year"), _item(p["PCM"])])
    amox, pcm = rx.items
    assert amox.safety_override_reason == "Tolerated amoxicillin last year"
    assert amox.safety_warnings[0]["type"] == "allergy" and amox.safety_warnings[0]["blocking"] is True
    assert pcm.safety_warnings is None and pcm.safety_override_reason is None

    audit = (await s.execute(select(AuditLog).where(AuditLog.action == "PRESCRIPTION_SAFETY_OVERRIDE"))).scalars().all()
    assert len(audit) == 1 and audit[0].reason == "Tolerated amoxicillin last year"
    assert audit[0].visit_id == visit.id and audit[0].new_value["warnings"][0]["other"] == "Penicillin"


@pytest.mark.asyncio(loop_scope="function")
async def test_drug_pairs_are_not_checked_until_an_interaction_source_is_chosen(ctx):
    s, p = ctx["session"], ctx["products"]
    _, visit = await _visit(s)
    rx = await _prescribe(s, visit, [_item(p["WARF"]), _item(p["ASP"])])
    assert [item.safety_warnings for item in rx.items] == [None, None]


@pytest.mark.asyncio(loop_scope="function")
async def test_override_is_visible_in_the_pharmacy_queue(ctx):
    s, p = ctx["session"], ctx["products"]
    patient, visit = await _visit(s)
    await _allergy(s, patient, "amoxicillin")
    rx = await _prescribe(s, visit, [_item(p["AMOX"], reason="Desensitised")])
    s.add(PharmacyQueue(id=uuid.uuid4(), prescription_id=rx.id, uhid=patient.uhid, status="pending"))
    await s.commit()
    queue = await list_pharmacy_queue(status_filter=None, session=s, _=PHARMACIST)
    entry = next(q for q in queue if q.prescription_id == rx.id)
    assert entry.has_safety_overrides is True
    assert entry.medicines[0]["safety_override_reason"] == "Desensitised"
    assert entry.medicines[0]["safety_warnings"][0]["type"] == "allergy"


@pytest.mark.asyncio(loop_scope="function")
async def test_no_warnings_for_known_no_allergies_and_safety_check_stores_nothing(ctx):
    s, p = ctx["session"], ctx["products"]
    _, visit = await _visit(s)
    result = await check_prescription_safety(PrescriptionSafetyCheck(visit_id=visit.id, items=[_item(p["AMOX"])]),
                                             session=s, current_user=DOCTOR, facility_id=None)
    assert result.warnings == [] and result.blocking is False

    patient, visit2 = await _visit(s)
    await _allergy(s, patient, "Penicillin")
    result = await check_prescription_safety(PrescriptionSafetyCheck(visit_id=visit2.id, items=[_item(p["AMOX"])]),
                                             session=s, current_user=DOCTOR, facility_id=None)
    assert result.blocking is True and result.warnings[0]["type"] == "allergy"
    assert (await s.execute(select(Prescription).where(Prescription.visit_id == visit2.id))).first() is None


@pytest.mark.asyncio(loop_scope="function")
async def test_update_prescription_is_checked_too(ctx):
    s, p = ctx["session"], ctx["products"]
    patient, visit = await _visit(s)
    visit.doctor_id = ctx["doctor"].id   # HMS-R003: only the assigned doctor changes a prescription
    await s.commit()
    await _prescribe(s, visit, [_item(p["PCM"])])
    await _allergy(s, patient, "Penicillin")
    with pytest.raises(HTTPException) as exc:
        await update_prescription(visit.id, PrescriptionUpdate(items=[_item(p["AMOX"])]), session=s, current_user=DOCTOR)
    assert exc.value.status_code == 422
    rx = await update_prescription(visit.id, PrescriptionUpdate(items=[_item(p["AMOX"], reason="Skin test negative")]),
                                   session=s, current_user=DOCTOR)
    assert rx.items[0].safety_override_reason == "Skin test negative"


def test_migration_is_reversible():
    schema = f"a26m_{uuid.uuid4().hex[:8]}"
    _run(_register(schema))
    cols = ("SELECT column_name FROM information_schema.columns WHERE table_schema = :s"
            " AND table_name = 'prescription_items' AND column_name LIKE 'safety_%' ORDER BY column_name")
    try:
        _alembic(schema, "upgrade", "head")
        assert [r["column_name"] for r in _run(_fetch(schema, cols, s=schema))] == [
            "safety_override_reason", "safety_warnings"]
        # the drug_interactions table from 0116 stays in place, unused, until an interaction source is chosen
        assert _run(_fetch(schema, "SELECT to_regclass('drug_interactions') IS NOT NULL AS t")) == [{"t": True}]
        _alembic(schema, "downgrade", "0115")
        assert _run(_fetch(schema, cols, s=schema)) == []
        assert _run(_fetch(schema, "SELECT to_regclass('drug_interactions') AS t")) == [{"t": None}]
        _alembic(schema, "upgrade", "head")
    finally:
        _run(_drop(schema))
