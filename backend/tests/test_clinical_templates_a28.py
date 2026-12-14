"""A-28: doctor templates, favourites and order sets (PostgreSQL).

* a doctor creates, sees and edits only their own templates; shared ones are read-only to doctors;
* hospital_admin manages department and hospital-wide sets; a doctor sees their department's and hospital-wide
  sets but not another department's;
* content is validated per kind;
* applying an Rx set returns prescribable items and reports an inactive medicine; the items save as normal
  prescription items (A-26 checks still apply);
* applying an order set returns active lab tests and the follow-up interval;
* migration 0117 downgrades and re-applies.
"""
import uuid

import pytest
import pytest_asyncio
from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.api.v1 import prescriptions as prescriptions_api
from app.api.v1.clinical_templates import apply_template, create_template, list_templates, update_template
from app.api.v1.prescriptions import create_prescription
from app.core.config import settings
from app.db.base import Base
from app.models.tenant.audit_log import AuditLog
from app.models.tenant.department import Department
from app.models.tenant.doctor import Doctor
from app.models.tenant.dosage_form import DosageForm
from app.models.tenant.generic_medicine import GenericMedicine
from app.models.tenant.lab_test_master import LabTestMaster
from app.models.tenant.medicine_product import MedicineProduct
from app.models.tenant.patient import Patient
from app.models.tenant.visit import Visit, VisitStatus
from app.schemas.clinical_template import ClinicalTemplateCreate, ClinicalTemplateUpdate
from app.schemas.prescription import MedicineItem, PrescriptionCreate
from tests.test_facilities_a06 import _alembic, _drop, _fetch, _register, _run


@pytest.fixture(autouse=True)
def _quiet(monkeypatch):
    async def _none(*_a, **_k):
        return None
    monkeypatch.setattr(prescriptions_api.ws_manager, "broadcast", _none)


def _user(role, user_id=None):
    return {"sub": str(user_id or uuid.uuid4()), "role": role, "tenant_schema": "a28"}


@pytest_asyncio.fixture(loop_scope="function")
async def ctx():
    engine = create_async_engine(settings.DATABASE_URL, pool_pre_ping=True)
    schema = f"a28_{uuid.uuid4().hex[:8]}"
    async with engine.begin() as conn:
        await conn.execute(text(f'CREATE SCHEMA "{schema}"'))
        await conn.execute(text(f'SET search_path TO "{schema}", public'))
        tables = [t for t in Base.metadata.sorted_tables if t.schema is None]
        await conn.run_sync(lambda sync: Base.metadata.create_all(sync, tables=tables))
    session = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)()
    await session.execute(text(f'SET search_path TO "{schema}", public'))

    ent, cardio = Department(id=uuid.uuid4(), name="ENT"), Department(id=uuid.uuid4(), name="Cardiology")
    session.add_all([ent, cardio])
    await session.flush()
    doctors = {}
    for key, dept in (("ent1", ent), ("ent2", ent), ("cardio", cardio)):
        user_id = uuid.uuid4()
        doctors[key] = (Doctor(id=uuid.uuid4(), user_id=user_id, full_name=f"Dr {key}", specialization="X",
                               department_id=dept.id), _user("doctor", user_id))
        session.add(doctors[key][0])
    form = DosageForm(id=uuid.uuid4(), code="TAB", name="Tablet", calculation_type="UNIT")
    session.add(form)
    await session.flush()
    products = {}
    for code, name, active in (("PCM", "Paracetamol", True), ("CET", "Cetirizine", True), ("OLD", "Discontinued", False)):
        generic = GenericMedicine(id=uuid.uuid4(), code=code, name=name)
        session.add(generic)
        await session.flush()
        products[code] = MedicineProduct(id=uuid.uuid4(), code=f"P-{code}", generic_medicine_id=generic.id,
                                         brand_name=f"{name} brand", strength="1", unit="tab",
                                         dosage_form_id=form.id, is_active=active)
        session.add(products[code])
    tests = {code: LabTestMaster(id=uuid.uuid4(), code=code, name=name, is_active=active)
             for code, name, active in (("CBC", "Complete blood count", True), ("ESR", "ESR", False))}
    session.add_all(tests.values())
    await session.commit()
    yield {"s": session, "doctors": doctors, "ent": ent, "cardio": cardio, "products": products, "tests": tests}
    await session.close()
    async with engine.begin() as conn:
        await conn.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
    await engine.dispose()


ADMIN = _user("hospital_admin")


def _rx(products, *codes):
    return {"items": [{"medicine_product_id": str(products[c].id), "dose": "1", "frequency": "BD",
                       "duration": "5 days"} for c in codes]}


@pytest.mark.asyncio(loop_scope="function")
async def test_doctor_owns_their_templates_and_cannot_change_others(ctx):
    s = ctx["s"]
    _, ent1 = ctx["doctors"]["ent1"]
    _, ent2 = ctx["doctors"]["ent2"]
    mine = await create_template(ClinicalTemplateCreate(kind="consultation", name="Sore throat",
                                                        content={"chief_complaint": "Sore throat", "examination": "Congested pharynx"}),
                                 session=s, current_user=ent1)
    assert mine.scope == "own"
    assert [t.name for t in await list_templates(kind=None, session=s, current_user=ent1)] == ["Sore throat"]
    assert await list_templates(kind=None, session=s, current_user=ent2) == []

    with pytest.raises(HTTPException) as exc:
        await update_template(mine.id, ClinicalTemplateUpdate(name="Mine now"), session=s, current_user=ent2)
    assert exc.value.status_code == 404
    with pytest.raises(HTTPException) as exc:
        await update_template(mine.id, ClinicalTemplateUpdate(name="Admin edit"), session=s, current_user=ADMIN)
    assert exc.value.status_code == 403
    with pytest.raises(HTTPException) as exc:
        await create_template(ClinicalTemplateCreate(kind="diagnosis", name="x", department_id=ctx["ent"].id,
                                                     content={"code": "J02.9", "description": "Pharyngitis"}),
                              session=s, current_user=ent1)
    assert exc.value.status_code == 403

    renamed = await update_template(mine.id, ClinicalTemplateUpdate(name="Pharyngitis visit"), session=s, current_user=ent1)
    assert renamed.name == "Pharyngitis visit"
    off = await update_template(mine.id, ClinicalTemplateUpdate(is_active=False), session=s, current_user=ent1)
    assert off.is_active is False
    actions = (await s.execute(select(AuditLog.action).where(AuditLog.resource_type == "clinical_template"))).scalars().all()
    assert sorted(actions) == ["CREATE", "UPDATE", "UPDATE"]


@pytest.mark.asyncio(loop_scope="function")
async def test_admin_shares_department_and_hospital_sets(ctx):
    s = ctx["s"]
    _, ent1 = ctx["doctors"]["ent1"]
    _, cardio = ctx["doctors"]["cardio"]
    ent_set = await create_template(ClinicalTemplateCreate(kind="diagnosis", name="Tonsillitis", department_id=ctx["ent"].id,
                                                           content={"code": "j03.9", "description": "Acute tonsillitis"}),
                                    session=s, current_user=ADMIN)
    assert ent_set.scope == "department" and ent_set.content["code"] == "J03.9"
    everyone = await create_template(ClinicalTemplateCreate(kind="order_set", name="Fever work-up",
                                                            content={"lab_test_ids": [str(ctx["tests"]["CBC"].id)], "follow_up_days": 3}),
                                     session=s, current_user=ADMIN)
    assert everyone.scope == "hospital"

    assert {t.name for t in await list_templates(kind=None, session=s, current_user=ent1)} == {"Tonsillitis", "Fever work-up"}
    assert {t.name for t in await list_templates(kind=None, session=s, current_user=cardio)} == {"Fever work-up"}
    assert [t.name for t in await list_templates(kind="diagnosis", session=s, current_user=ent1)] == ["Tonsillitis"]
    with pytest.raises(HTTPException) as exc:
        await update_template(ent_set.id, ClinicalTemplateUpdate(name="x"), session=s, current_user=ent1)
    assert exc.value.status_code == 403
    with pytest.raises(HTTPException) as exc:
        await apply_template(everyone.id, session=s, current_user=_user("doctor"))   # unlinked doctor account
    assert exc.value.status_code == 403

    await update_template(ent_set.id, ClinicalTemplateUpdate(is_active=False), session=s, current_user=ADMIN)
    assert {t.name for t in await list_templates(kind=None, session=s, current_user=ent1)} == {"Fever work-up"}


def test_content_is_validated_per_kind():
    with pytest.raises(ValidationError):
        ClinicalTemplateCreate(kind="consultation", name="Empty", content={"history": "  "})
    with pytest.raises(ValidationError):
        ClinicalTemplateCreate(kind="rx_set", name="No items", content={"items": []})
    with pytest.raises(ValidationError):
        ClinicalTemplateCreate(kind="order_set", name="Nothing", content={})
    same = str(uuid.uuid4())
    with pytest.raises(ValidationError):
        ClinicalTemplateCreate(kind="order_set", name="Twice", content={"lab_test_ids": [same, same]})
    with pytest.raises(ValidationError):
        ClinicalTemplateCreate(kind="unknown", name="x", content={})


@pytest.mark.asyncio(loop_scope="function")
async def test_rx_set_applies_active_items_reports_inactive_and_saves_as_normal_items(ctx):
    s, p = ctx["s"], ctx["products"]
    doctor, ent1 = ctx["doctors"]["ent1"]
    rx_set = await create_template(ClinicalTemplateCreate(kind="rx_set", name="Cold", content=_rx(p, "PCM", "OLD", "CET")),
                                   session=s, current_user=ent1)
    applied = await apply_template(rx_set.id, session=s, current_user=ent1)
    assert [i["medicine_product_id"] for i in applied.items] == [str(p["PCM"].id), str(p["CET"].id)]
    assert applied.skipped == [{"medicine": "Discontinued brand", "reason": "Medicine is no longer active"}]

    patient = Patient(id=uuid.uuid4(), uhid="A28-1", first_name="T", last_name="P", gender="male", phone="9000000028")
    s.add(patient)
    await s.flush()
    visit = Visit(id=uuid.uuid4(), patient_id=patient.id, uhid=patient.uhid, doctor_id=doctor.id,
                  status=VisitStatus.IN_CONSULTATION.value)
    s.add(visit)
    await s.commit()
    rx = await create_prescription(PrescriptionCreate(visit_id=visit.id, items=[MedicineItem(**i) for i in applied.items]),
                                   s, ent1)
    assert [i.medicine_product_id for i in rx.items] == [p["PCM"].id, p["CET"].id]
    assert rx.items[0].generic_name_snapshot == "Paracetamol"


@pytest.mark.asyncio(loop_scope="function")
async def test_order_set_applies_active_tests_and_follow_up(ctx):
    s, t = ctx["s"], ctx["tests"]
    _, ent1 = ctx["doctors"]["ent1"]
    order = await create_template(ClinicalTemplateCreate(kind="order_set", name="Fever",
                                                         content={"lab_test_ids": [str(t["CBC"].id), str(t["ESR"].id)],
                                                                  "follow_up_days": 5}),
                                  session=s, current_user=ent1)
    applied = await apply_template(order.id, session=s, current_user=ent1)
    assert applied.items == [{"test_id": str(t["CBC"].id), "test_name": "Complete blood count", "test_code": "CBC"}]
    assert applied.skipped[0]["test_name"] == "ESR" and applied.follow_up_days == 5

    diag = await create_template(ClinicalTemplateCreate(kind="diagnosis", name="URTI",
                                                        content={"code": "J06.9", "description": "URTI"}),
                                 session=s, current_user=ent1)
    with pytest.raises(HTTPException) as exc:
        await apply_template(diag.id, session=s, current_user=ent1)
    assert exc.value.status_code == 422


def test_migration_is_reversible():
    schema = f"a28m_{uuid.uuid4().hex[:8]}"
    _run(_register(schema))
    try:
        _alembic(schema, "upgrade", "head")
        assert _run(_fetch(schema, "SELECT to_regclass('clinical_templates') IS NOT NULL AS t")) == [{"t": True}]
        _alembic(schema, "downgrade", "0116")
        assert _run(_fetch(schema, "SELECT to_regclass('clinical_templates') AS t")) == [{"t": None}]
        _alembic(schema, "upgrade", "head")
    finally:
        _run(_drop(schema))
