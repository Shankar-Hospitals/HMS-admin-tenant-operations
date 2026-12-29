"""A-17: patient allergies, banner data, free follow-up rule, prescription PDF sections and the patient copy."""
import asyncio
import re
import uuid
import zlib
from datetime import date, datetime, timedelta, timezone

import pytest
from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.models.tenant.document import PATIENT_DOCUMENT_TYPES
from app.services.document_service import read_document_bytes
from app.api.v1 import queue as queue_api
from app.api.v1.patient_clinical import (
    create_allergy, follow_up_eligibility, inactivate_allergy, put_clinical_document_settings, visit_banner,
)
from app.api.v1.queue import issue_token
from app.api.v1.visits import get_visit
from app.core.prescription_pdf_service import build_prescription_pdf, canonical_prescription_snapshot
from app.models.tenant.document_request import PrescriptionDocumentRequest
from app.models.tenant.prescription import Prescription
from app.schemas.patient_allergy import AllergyCreate, AllergyInactivate, ClinicalDocumentSettings
from app.schemas.queue import QueueTokenCreate
from app.services.prescription_clinical import clinical_sections, patient_copy
from app.services.prescription_document import ensure_patient_copy_document, prescription_document_storage
from app.services.tenant_provisioning import run_tenant_migrations_sync
from tests.test_facilities_a06 import _alembic, _drop, _engine, _exec, _fetch, _register, _run
from tests.test_walkins_a09 import _with_session


@pytest.fixture(scope="module")
def tenant():
    schema = f"a17_{uuid.uuid4().hex[:8]}"
    _run(_register(schema))
    try:
        run_tenant_migrations_sync(schema)
        [fac] = _run(_fetch(schema, "SELECT id FROM facilities WHERE is_default"))
        yield schema, fac["id"]
    finally:
        _run(_drop(schema))


@pytest.fixture(autouse=True)
def _no_gateway(monkeypatch):
    async def _none(*_a, **_k):
        return None

    monkeypatch.setattr(queue_api, "tenant_razorpay_keys", _none)
    monkeypatch.setattr(queue_api.ws_manager, "broadcast", _none)
    monkeypatch.setattr(queue_api, "ensure_feature_enabled", _none)


def _user(tenant, role="receptionist"):
    schema, facility_id = tenant
    return {"sub": str(uuid.uuid4()), "role": role, "tenant_schema": schema, "timezone": "Asia/Kolkata",
            "facility_id": str(facility_id)}


def _call(tenant, fn):
    return _run(_with_session(tenant[0], fn))


def _doctor(tenant, fee=500, days=7, visits=1):
    doctor_id = uuid.uuid4()
    _run(_exec(tenant[0], "INSERT INTO doctors (id, user_id, full_name, specialization, consultation_fee,"
                          " free_follow_up_days, free_follow_up_visits)"
                          " VALUES (:d, :u, 'Dr Follow', 'GM', :f, :days, :visits)",
               d=doctor_id, u=uuid.uuid4(), f=fee, days=days, visits=visits))
    return doctor_id


def _patient(tenant):
    patient_id = uuid.uuid4()
    _run(_exec(tenant[0], "INSERT INTO patients (id, uhid, first_name, last_name, gender, phone)"
                          " VALUES (:p, :u, 'Test', 'Allergy', 'female', '9000000017')",
               p=patient_id, u=f"AL-{uuid.uuid4().hex[:8]}"))
    return patient_id


def _check_in(tenant, patient_id, doctor_id, waive=False):
    payload = QueueTokenCreate(patient_id=patient_id, doctor_id=doctor_id, waive_fee=waive,
                               walkin_override_reason="test", second_visit_reason="test")
    token = _call(tenant, lambda s: issue_token(payload, session=s, current_user=_user(tenant)))
    [visit] = _run(_fetch(tenant[0], "SELECT id, follow_up_of_visit_id FROM visits WHERE id = :v", v=token.visit_id))
    [bill] = _run(_fetch(tenant[0], "SELECT total, status, payment_method FROM invoices WHERE visit_id = :v",
                         v=token.visit_id))
    return visit, bill


def _age_visit(tenant, visit_id, days):
    _run(_exec(tenant[0], "UPDATE visits SET created_at = now() - make_interval(days => :d) WHERE id = :v",
               d=days, v=visit_id))


# ── follow-up rule ───────────────────────────────────────────────────────────

def test_free_follow_up_applies_within_the_window_only(tenant):
    doctor_id, patient_id = _doctor(tenant), _patient(tenant)
    first, bill = _check_in(tenant, patient_id, doctor_id)
    assert bill["payment_method"] != "follow_up" and first["follow_up_of_visit_id"] is None

    preview = _call(tenant, lambda s: follow_up_eligibility(patient_id, doctor_id, session=s, _=_user(tenant)))
    assert preview["eligible"] and preview["index_visit_id"] == first["id"]

    second, bill = _check_in(tenant, patient_id, doctor_id)        # applied automatically, no flag needed
    assert bill["payment_method"] == "follow_up" and bill["status"] == "paid"
    assert second["follow_up_of_visit_id"] == first["id"]

    with pytest.raises(HTTPException) as exc:                        # one free revisit per paid visit
        _check_in(tenant, patient_id, doctor_id, waive=True)
    assert exc.value.status_code == 422
    third, bill = _check_in(tenant, patient_id, doctor_id)
    assert bill["payment_method"] != "follow_up" and third["follow_up_of_visit_id"] is None

    for visit_row, days in ((first, 10), (second, 9), (third, 8)):  # third, the last paid visit, was 8 days ago
        _age_visit(tenant, visit_row["id"], days)
    with pytest.raises(HTTPException) as exc:
        _check_in(tenant, patient_id, doctor_id, waive=True)
    assert exc.value.status_code == 422 and "8 days" in exc.value.detail
    _, bill = _check_in(tenant, patient_id, doctor_id)
    assert bill["payment_method"] != "follow_up"


def test_doctor_without_free_follow_up_always_charges(tenant):
    doctor_id, patient_id = _doctor(tenant, days=0), _patient(tenant)
    _check_in(tenant, patient_id, doctor_id)
    _, bill = _check_in(tenant, patient_id, doctor_id)
    assert bill["payment_method"] != "follow_up"


def test_two_check_ins_at_once_use_the_last_free_follow_up_only_once(tenant):
    doctor_id, patient_id = _doctor(tenant), _patient(tenant)
    first, _ = _check_in(tenant, patient_id, doctor_id)

    async def go():
        engine = _engine(tenant[0])
        maker = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)

        async def one():
            async with maker() as s:
                payload = QueueTokenCreate(patient_id=patient_id, doctor_id=doctor_id, walkin_override_reason="t", second_visit_reason="t")
                return await issue_token(payload, session=s, current_user=_user(tenant))
        try:
            return await asyncio.gather(one(), one())
        finally:
            await engine.dispose()

    _run(go())
    rows = _run(_fetch(tenant[0], "SELECT count(*) AS n FROM visits WHERE follow_up_of_visit_id = :v", v=first["id"]))
    assert rows[0]["n"] == 1


# ── allergies and banner ─────────────────────────────────────────────────────

def test_allergies_are_on_the_banner_and_the_visit(tenant):
    doctor_id, patient_id = _doctor(tenant), _patient(tenant)
    visit, _ = _check_in(tenant, patient_id, doctor_id)
    nurse = _user(tenant, "nurse")
    penicillin = _call(tenant, lambda s: create_allergy(
        AllergyCreate(patient_id=patient_id, allergen="Penicillin", allergy_type="drug", reaction="Rash",
                      severity="severe"), session=s, current_user=nurse))
    with pytest.raises(HTTPException) as exc:                        # one active row per allergen
        _call(tenant, lambda s: create_allergy(AllergyCreate(patient_id=patient_id, allergen=" penicillin "),
                                               session=s, current_user=nurse))
    assert exc.value.status_code == 409
    with pytest.raises(HTTPException) as exc:                        # pharmacist reads, does not write
        from app.core.dependencies import require_role
        from app.api.v1.patient_clinical import WRITE_ROLES
        _run(require_role(*WRITE_ROLES)(current_user=_user(tenant, "pharmacist")))
    assert exc.value.status_code == 403

    banner = _call(tenant, lambda s: visit_banner(visit["id"], session=s, _=_user(tenant, "pharmacist")))
    assert [a.allergen for a in banner["allergies"]] == ["Penicillin"]
    read = _call(tenant, lambda s: get_visit(visit["id"], session=s, _=_user(tenant, "doctor")))
    assert [a.allergen for a in read.allergies] == ["Penicillin"] and read.allergies[0].severity == "severe"

    _call(tenant, lambda s: inactivate_allergy(penicillin.id, AllergyInactivate(reason="entered in error"),
                                               session=s, current_user=nurse))
    banner = _call(tenant, lambda s: visit_banner(visit["id"], session=s, _=nurse))
    assert banner["allergies"] == []
    audit = _run(_fetch(tenant[0], "SELECT action FROM audit_logs WHERE resource_id = :r ORDER BY action",
                        r=str(penicillin.id)))
    assert [a["action"] for a in audit] == ["CREATE", "INACTIVATE"]


def test_migration_copies_listed_allergies_from_vitals_and_is_reversible():
    schema = f"a17m_{uuid.uuid4().hex[:8]}"
    _run(_register(schema))
    try:
        _alembic(schema, "upgrade", "0111")
        patient_id = uuid.uuid4()
        [fac] = _run(_fetch(schema, "SELECT id FROM facilities WHERE is_default"))
        _run(_exec(schema, "INSERT INTO patients (id, uhid, first_name, last_name, gender, phone) VALUES"
                           " (:p, 'M-1', 'Test', 'Mig', 'male', '9000000018')", p=patient_id))
        for text_value in ("Penicillin, Sulfa; peanuts", "nil", "penicillin",
                           "patient says she had some kind of reaction to an injection years ago maybe"):
            visit_id = uuid.uuid4()
            _run(_exec(schema, "INSERT INTO visits (id, facility_id, patient_id, uhid, status) VALUES"
                               " (:v, :f, :p, 'M-1', 'CLOSED')", v=visit_id, f=fac["id"], p=patient_id))
            _run(_exec(schema, "INSERT INTO vitals (id, visit_id, uhid, allergies, status, recorded_by_user_id)"
                               " VALUES (:i, :v, 'M-1', :a, 'completed', :u)",
                       i=uuid.uuid4(), v=visit_id, a=text_value, u=uuid.uuid4()))
        _alembic(schema, "upgrade", "head")
        rows = _run(_fetch(schema, "SELECT allergen, allergy_type, source FROM patient_allergies ORDER BY allergen"))
        assert sorted(r["allergen"].lower() for r in rows) == ["peanuts", "penicillin", "sulfa"]  # one per allergen
        assert {(r["allergy_type"], r["source"]) for r in rows} == {("other", "vitals")}
        _alembic(schema, "downgrade", "0111")
        assert _run(_fetch(schema, "SELECT to_regclass('patient_allergies') AS t")) == [{"t": None}]
        _alembic(schema, "upgrade", "head")
    finally:
        _run(_drop(schema))


# ── prescription PDF ─────────────────────────────────────────────────────────

def _pdf_text(pdf: bytes) -> str:
    out = []
    for m in re.finditer(rb"stream\r?\n(.*?)\r?\n?endstream", pdf, re.S):
        data = m.group(1).strip()
        if data.endswith(b"~>"):
            import base64
            data = base64.a85decode(data[:-2])
        try:
            data = zlib.decompress(data)
        except zlib.error:
            pass
        out.append(data.decode("latin-1"))
    return "".join(out)


def _clinical_visit(tenant):
    doctor_id, patient_id = _doctor(tenant), _patient(tenant)
    visit, _ = _check_in(tenant, patient_id, doctor_id)
    schema = tenant[0]
    _run(_exec(schema, "INSERT INTO consultations (id, visit_id, uhid, status, chief_complaint, history, examination,"
                       " diagnosis_icd10, follow_up_date) VALUES (:i, :v, 'X', 'completed', 'Fever 3 days',"
                       " 'No past illness', 'Throat congested', CAST(:dx AS jsonb), :fu)",
               i=uuid.uuid4(), v=visit["id"], dx='[{"code": "J02.9", "description": "Acute pharyngitis"}]',
               fu=date(2026, 12, 20)))
    _run(_exec(schema, "INSERT INTO vitals (id, visit_id, uhid, temperature, pulse, bp_systolic, bp_diastolic,"
                       " status, recorded_by_user_id) VALUES (:i, :v, 'X', 38.5, 96, 120, 80, 'completed', :u)",
               i=uuid.uuid4(), v=visit["id"], u=uuid.uuid4()))
    _run(_exec(schema, "INSERT INTO lab_orders (id, visit_id, uhid, tests, status) VALUES"
                       " (:i, :v, 'X', CAST(:t AS jsonb), 'ordered')",
               i=uuid.uuid4(), v=visit["id"], t='[{"test_name": "CBC"}]'))
    _call(tenant, lambda s: create_allergy(AllergyCreate(patient_id=patient_id, allergen="Sulfa", allergy_type="drug"),
                                           session=s, current_user=_user(tenant, "doctor")))
    return visit, patient_id


def test_prescription_pdf_shows_the_consultation_and_the_patient_copy_can_hide_the_diagnosis(tenant):
    visit, patient_id = _clinical_visit(tenant)

    async def build(s):
        from app.models.tenant.visit import Visit
        v = await s.get(Visit, visit["id"])
        return await clinical_sections(s, v)

    clinical = _call(tenant, build)
    assert clinical["diagnosis"] == [{"code": "J02.9", "description": "Acute pharyngitis"}]
    assert clinical["lab_tests"] == ["CBC"] and clinical["follow_up_date"] == "2026-12-20"
    assert clinical["allergies"][0]["allergen"] == "Sulfa" and clinical["vitals"]["pulse"] == 96

    rx_id = uuid.uuid4()
    snapshot = canonical_prescription_snapshot({
        "id": rx_id, "visit_id": visit["id"], "uhid": "X", "status": "finalized", "instructions": "Rest",
        "medicines": [{"medicine": "Paracetamol 500", "dose": "1", "frequency": "TDS", "duration": "3d"}],
        "created_at": datetime.now(timezone.utc), "patient_id": patient_id, "patient_name": "Test Allergy",
        "doctor_id": None, "doctor_name": "Dr Follow", "clinical": clinical})
    text = _pdf_text(build_prescription_pdf(snapshot))
    for expected in ("Fever 3 days", "No past illness", "Throat congested", "Acute pharyngitis", "CBC", "2026-12-20",
                     "Sulfa", "BP 120/80", "Pulse 96"):
        assert expected in text, expected
    assert "Acute pharyngitis" not in _pdf_text(build_prescription_pdf(patient_copy(snapshot)))

    # the copy sent to the patient follows the hospital setting
    async def add_rx(s):
        s.add(Prescription(id=rx_id, visit_id=visit["id"], uhid="X", status="finalized", medicines=[],
                           created_at=datetime.now(timezone.utc)))
        await s.flush()
        s.add(PrescriptionDocumentRequest(id=uuid.uuid4(), prescription_id=rx_id, visit_id=visit["id"],
                                          snapshot_json=snapshot, status="PENDING_GENERATION"))
        await s.commit()
    _call(tenant, add_rx)

    async def patient_document(s):
        rx = await s.get(Prescription, rx_id)
        doc = await ensure_patient_copy_document(s, rx)
        await s.commit()
        return doc

    shown = _call(tenant, patient_document)
    assert shown.document_type == "prescription"                    # default: the full prescription
    _call(tenant, lambda s: put_clinical_document_settings(
        ClinicalDocumentSettings(show_diagnosis_on_patient_copy=False), session=s,
        current_user=_user(tenant, "hospital_admin")))
    hidden = _call(tenant, patient_document)
    assert hidden.document_type == "prescription_patient" and hidden.id != shown.id
    staff_pdf = read_document_bytes(prescription_document_storage, shown)
    patient_pdf = read_document_bytes(prescription_document_storage, hidden)
    assert hidden.document_type in PATIENT_DOCUMENT_TYPES           # the public link serves the patient copy
    assert "Acute pharyngitis" in _pdf_text(staff_pdf)
    assert patient_pdf and "Acute pharyngitis" not in _pdf_text(patient_pdf) and "CBC" in _pdf_text(patient_pdf)
