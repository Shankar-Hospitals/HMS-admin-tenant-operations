"""A-47: consultation version history, provisional/final diagnosis and advice (PostgreSQL).

* amending without a reason is refused (422); a completed or amended consultation cannot be changed without
  status="amended";
* completion stores version 1; two amendments give versions 2 and 3 with the right authors and reasons, and the
  earlier text is returned unchanged;
* provisional and final diagnosis are stored separately; advice is stored;
* an amendment retakes the prescription PDF snapshot: the next PDF is a new document version with the advice
  and the final diagnosis, and the earlier PDF stays;
* migration 0118 keeps existing consultations (final diagnosis in place, version 1 backfilled) and downgrades.
"""
import uuid
from datetime import datetime, timezone

import pytest
from sqlalchemy import select
from sqlalchemy.orm import selectinload
from fastapi import HTTPException
from pydantic import ValidationError

from app.api.v1 import consultations as consultations_api
from app.api.v1.consultations import (
    create_consultation, get_consultation, list_consultation_versions, update_consultation,
)
from app.models.tenant.document import DocumentVersion
from app.models.tenant.document_request import PrescriptionDocumentRequest
from app.models.tenant.prescription import Prescription
from app.models.tenant.visit import Visit
from app.services.consultation_completion import _document_snapshot
from app.services.prescription_clinical import clinical_sections
from app.schemas.consultation import ConsultationCreate, ConsultationUpdate
from app.services.document_service import read_document_bytes
from app.services.prescription_document import ensure_prescription_document, prescription_document_storage
from app.services.tenant_provisioning import run_tenant_migrations_sync
from tests.test_allergies_follow_up_a17 import _pdf_text
from tests.test_facilities_a06 import _alembic, _drop, _exec, _fetch, _register, _run
from tests.test_walkins_a09 import _with_session


@pytest.fixture(scope="module")
def tenant():
    schema = f"a47_{uuid.uuid4().hex[:8]}"
    tenant_id = _run(_register(schema))
    users: list[uuid.UUID] = []
    try:
        run_tenant_migrations_sync(schema)
        [fac] = _run(_fetch(schema, "SELECT id FROM facilities WHERE is_default"))
        icd = {}
        for code, desc in (("R50.9", "Fever, unspecified"), ("A01.0", "Typhoid fever"), ("A90", "Dengue fever")):
            icd[code] = uuid.uuid4()
            _run(_exec(schema, "INSERT INTO icd10_codes (id, code, description, is_active) VALUES (:i, :c, :d, true)",
                       i=icd[code], c=code, d=desc))
        yield {"schema": schema, "facility": fac["id"], "icd": icd, "users": users, "tenant_id": tenant_id}
    finally:
        for user_id in users:
            _run(_exec(schema, "DELETE FROM public.users WHERE id = :u", u=user_id))
        _run(_drop(schema))


@pytest.fixture(autouse=True)
def _quiet(monkeypatch):
    async def _none(*_a, **_k):
        return None
    monkeypatch.setattr(consultations_api.ws_manager, "broadcast", _none)


def _call(t, fn):
    return _run(_with_session(t["schema"], fn))


def _staff(t, role: str, name: str) -> dict:
    user_id = uuid.uuid4()
    _run(_exec(t["schema"], "INSERT INTO public.users (id, username, hashed_password, full_name, role, is_active,"
                            " must_change_password, session_version, created_at, updated_at)"
                            " VALUES (:i, :u, 'x', :n, :r, true, false, 0, now(), now())",
               i=user_id, u=f"a47-{user_id.hex[:10]}", n=name, r=role))
    t["users"].append(user_id)
    return {"sub": str(user_id), "role": role, "tenant_schema": t["schema"], "tenant_id": str(t["tenant_id"]),
            "timezone": "Asia/Kolkata",
            "facility_id": str(t["facility"])}


def _visit_in_consultation(t) -> tuple[uuid.UUID, dict]:
    doctor_user = _staff(t, "doctor", "Dr Original")
    doctor_id, patient_id, visit_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    uhid = f"A47-{uuid.uuid4().hex[:6]}"
    _run(_exec(t["schema"], "INSERT INTO doctors (id, user_id, full_name, specialization) VALUES (:d, :u, 'Dr Original', 'GM')",
               d=doctor_id, u=uuid.UUID(doctor_user["sub"])))
    _run(_exec(t["schema"], "INSERT INTO patients (id, uhid, first_name, last_name, gender, phone)"
                            " VALUES (:p, :u, 'Test', 'Version', 'female', '9000000047')", p=patient_id, u=uhid))
    _run(_exec(t["schema"], "INSERT INTO visits (id, facility_id, patient_id, uhid, doctor_id, status)"
                            " VALUES (:v, :f, :p, :u, :d, 'IN_CONSULTATION')",
               v=visit_id, f=t["facility"], p=patient_id, u=uhid, d=doctor_id))
    return visit_id, doctor_user


def _dx(t, code: str, desc: str) -> dict:
    return {"code": code, "description": desc, "master_id": str(t["icd"][code])}


def _complete(t, visit_id, doctor) -> None:
    _call(t, lambda s: create_consultation(ConsultationCreate(
        visit_id=visit_id, chief_complaint="Fever 4 days", examination="Temp 101F",
        provisional_diagnosis_icd10=[_dx(t, "R50.9", "Fever, unspecified")],
        diagnosis_icd10=[_dx(t, "A01.0", "Typhoid fever")], advice="Plenty of oral fluids"),
        session=s, current_user=doctor))
    _call(t, lambda s: update_consultation(visit_id, ConsultationUpdate(status="completed"), session=s,
                                           current_user=doctor))


def _amend(t, visit_id, user, reason=None, **changes):
    return _call(t, lambda s: update_consultation(
        visit_id, ConsultationUpdate(status="amended", amendment_reason=reason, **changes), session=s, current_user=user))


def test_provisional_and_final_diagnosis_and_advice_are_stored_separately(tenant):
    visit_id, doctor = _visit_in_consultation(tenant)
    _complete(tenant, visit_id, doctor)
    consult = _call(tenant, lambda s: get_consultation(visit_id, session=s, _=doctor))
    assert [d["code"] for d in consult.provisional_diagnosis_icd10] == ["R50.9"]
    assert [d["code"] for d in consult.diagnosis_icd10] == ["A01.0"]
    assert consult.advice == "Plenty of oral fluids" and consult.status == "completed"

    other_visit, other_doctor = _visit_in_consultation(tenant)
    with pytest.raises(HTTPException) as exc:   # provisional diagnosis goes through the same ICD-10 master check
        _call(tenant, lambda s: create_consultation(ConsultationCreate(
            visit_id=other_visit, provisional_diagnosis_icd10=[{"code": "R50.9", "description": "x", "master_id": str(uuid.uuid4())}]),
            session=s, current_user=other_doctor))
    assert exc.value.status_code == 422


def test_amendment_needs_status_amended_and_a_reason(tenant):
    visit_id, doctor = _visit_in_consultation(tenant)
    _complete(tenant, visit_id, doctor)

    with pytest.raises(HTTPException) as exc:
        _call(tenant, lambda s: update_consultation(visit_id, ConsultationUpdate(notes="quiet edit"), session=s,
                                                    current_user=doctor))
    assert exc.value.status_code == 400
    for reason in (None, "   "):
        with pytest.raises(HTTPException) as exc:
            _amend(tenant, visit_id, doctor, reason, notes="no reason")
        assert exc.value.status_code == 422 and "reason" in exc.value.detail
    with pytest.raises(ValidationError):
        ConsultationUpdate(status="amended", amendment_reason="x" * 1001)

    _amend(tenant, visit_id, doctor, "Typo in examination", examination="Temp 102F")
    # an amended consultation is still locked: a later change needs its own amendment and reason
    with pytest.raises(HTTPException) as exc:
        _call(tenant, lambda s: update_consultation(visit_id, ConsultationUpdate(notes="quiet edit"), session=s,
                                                    current_user=doctor))
    assert exc.value.status_code == 400
    with pytest.raises(HTTPException) as exc:
        _amend(tenant, visit_id, doctor, None, notes="still no reason")
    assert exc.value.status_code == 422
    [row] = _run(_fetch(tenant["schema"], "SELECT notes FROM consultations WHERE visit_id = :v", v=visit_id))
    assert row["notes"] is None


def test_draft_cannot_be_marked_amended(tenant):
    visit_id, doctor = _visit_in_consultation(tenant)
    with pytest.raises(HTTPException) as exc:
        _call(tenant, lambda s: create_consultation(ConsultationCreate(visit_id=visit_id, status="amended"),
                                                    session=s, current_user=doctor))
    assert exc.value.status_code == 422
    _call(tenant, lambda s: create_consultation(ConsultationCreate(visit_id=visit_id, chief_complaint="Cough"),
                                                session=s, current_user=doctor))
    with pytest.raises(HTTPException) as exc:
        _amend(tenant, visit_id, doctor, "why not", chief_complaint="Cough and cold")
    assert exc.value.status_code == 422
    assert _call(tenant, lambda s: list_consultation_versions(visit_id, session=s, _=doctor)) == []


def test_two_amendments_give_three_versions_with_authors_and_unchanged_earlier_text(tenant):
    visit_id, doctor = _visit_in_consultation(tenant)
    _complete(tenant, visit_id, doctor)
    admin = _staff(tenant, "hospital_admin", "Admin Amender")

    _amend(tenant, visit_id, doctor, "Widal report received", diagnosis_icd10=[_dx(tenant, "A01.0", "Typhoid fever")],
           examination="Temp 102F, coated tongue")
    _amend(tenant, visit_id, admin, "Dengue NS1 positive, typhoid ruled out",
           diagnosis_icd10=[_dx(tenant, "A90", "Dengue fever")], advice="Watch for bleeding; return if vomiting")

    versions = _call(tenant, lambda s: list_consultation_versions(visit_id, session=s, _=doctor))
    assert [v.version for v in versions] == [1, 2, 3]
    assert [v.created_by_name for v in versions] == ["Dr Original", "Dr Original", "Admin Amender"]
    assert [v.created_by_role for v in versions] == ["doctor", "doctor", "hospital_admin"]
    assert [v.reason for v in versions] == [None, "Widal report received", "Dengue NS1 positive, typhoid ruled out"]
    assert versions[0].snapshot["status"] == "completed"
    assert versions[0].snapshot["examination"] == "Temp 101F"
    assert versions[0].snapshot["advice"] == "Plenty of oral fluids"
    assert [d["code"] for d in versions[0].snapshot["diagnosis_icd10"]] == ["A01.0"]
    assert [d["code"] for d in versions[0].snapshot["provisional_diagnosis_icd10"]] == ["R50.9"]
    assert versions[1].snapshot["examination"] == "Temp 102F, coated tongue"
    assert versions[1].snapshot["advice"] == "Plenty of oral fluids"
    assert [d["code"] for d in versions[2].snapshot["diagnosis_icd10"]] == ["A90"]
    assert versions[2].snapshot["examination"] == "Temp 102F, coated tongue"

    consult = _call(tenant, lambda s: get_consultation(visit_id, session=s, _=doctor))
    assert consult.status == "amended" and consult.amended_at is not None
    assert [d["code"] for d in consult.diagnosis_icd10] == ["A90"]
    audits = _run(_fetch(tenant["schema"], "SELECT action, reason FROM audit_logs WHERE visit_id = :v"
                                           " AND action = 'AMEND' ORDER BY timestamp", v=visit_id))
    assert [a["reason"] for a in audits] == ["Widal report received", "Dengue NS1 positive, typhoid ruled out"]


def test_legacy_completed_consultation_keeps_its_text_as_version_1(tenant):
    visit_id, doctor = _visit_in_consultation(tenant)
    _run(_exec(tenant["schema"], "INSERT INTO consultations (id, visit_id, uhid, status, chief_complaint)"
                                 " VALUES (:i, :v, 'L', 'completed', 'Legacy text')", i=uuid.uuid4(), v=visit_id))
    _amend(tenant, visit_id, doctor, "Correct complaint", chief_complaint="Corrected text")
    versions = _call(tenant, lambda s: list_consultation_versions(visit_id, session=s, _=doctor))
    assert [(v.version, v.snapshot["chief_complaint"], v.created_by) for v in versions] == [
        (1, "Legacy text", None), (2, "Corrected text", uuid.UUID(doctor["sub"]))]


def test_amendment_retakes_the_pdf_snapshot_and_keeps_the_earlier_pdf(tenant):
    visit_id, doctor = _visit_in_consultation(tenant)
    _complete(tenant, visit_id, doctor)
    rx_id = uuid.uuid4()

    async def add_rx(s):
        s.add(Prescription(id=rx_id, visit_id=visit_id, uhid="X", status="finalized", medicines=[],
                           created_at=datetime.now(timezone.utc)))
        await s.flush()
        rx = (await s.execute(select(Prescription).options(selectinload(Prescription.items))
                              .where(Prescription.id == rx_id))).scalar_one()
        visit = await s.get(Visit, visit_id)
        s.add(PrescriptionDocumentRequest(id=uuid.uuid4(), prescription_id=rx_id, visit_id=visit_id,
                                          snapshot_json=_document_snapshot(rx, visit, None, None,
                                                                           await clinical_sections(s, visit)),
                                          status="PENDING_GENERATION"))
        await s.commit()
    _call(tenant, add_rx)

    async def document(s):
        rx = await s.get(Prescription, rx_id)
        doc, _ = await ensure_prescription_document(s, rx)
        await s.commit()
        return doc

    first = _call(tenant, document)
    first_text = _pdf_text(read_document_bytes(prescription_document_storage, first))
    assert "Typhoid fever" in first_text and "Plenty of oral fluids" in first_text
    assert "Fever, unspecified" not in first_text   # provisional is not printed once a final diagnosis exists

    _amend(tenant, visit_id, doctor, "Dengue confirmed", diagnosis_icd10=[_dx(tenant, "A90", "Dengue fever")],
           advice="Watch for bleeding")
    [req] = _run(_fetch(tenant["schema"], "SELECT status, document_version_id FROM prescription_document_requests"
                                          " WHERE prescription_id = :r", r=rx_id))
    assert req["status"] == "PENDING_GENERATION" and req["document_version_id"] is None

    second = _call(tenant, document)
    assert second.id != first.id and second.version == first.version + 1
    text = _pdf_text(read_document_bytes(prescription_document_storage, second))
    assert "Dengue fever" in text and "Watch for bleeding" in text and "Typhoid fever" not in text
    rows = _run(_fetch(tenant["schema"], "SELECT version, is_current FROM document_versions WHERE parent_id = :r"
                                         " ORDER BY version", r=rx_id))
    assert rows == [{"version": first.version, "is_current": False}, {"version": second.version, "is_current": True}]
    assert _call(tenant, lambda s: s.get(DocumentVersion, first.id)).checksum_sha256 == first.checksum_sha256


def test_migration_keeps_existing_consultations_and_is_reversible():
    schema = f"a47m_{uuid.uuid4().hex[:8]}"
    _run(_register(schema))
    try:
        _alembic(schema, "upgrade", "0117")
        [fac] = _run(_fetch(schema, "SELECT id FROM facilities WHERE is_default"))
        patient_id, doctor_id = uuid.uuid4(), uuid.uuid4()
        _run(_exec(schema, "INSERT INTO patients (id, uhid, first_name, last_name, gender, phone)"
                           " VALUES (:p, 'M-1', 'Mig', 'Ration', 'male', '9000000048')", p=patient_id))
        _run(_exec(schema, "INSERT INTO doctors (id, user_id, full_name, specialization) VALUES (:d, :u, 'Dr M', 'GM')",
                   d=doctor_id, u=uuid.uuid4()))
        visits = {}
        for status in ("completed", "amended", "draft"):
            visits[status] = uuid.uuid4()
            _run(_exec(schema, "INSERT INTO visits (id, facility_id, patient_id, uhid, doctor_id, status)"
                               " VALUES (:v, :f, :p, 'M-1', :d, 'CLOSED')",
                       v=visits[status], f=fac["id"], p=patient_id, d=doctor_id))
            _run(_exec(schema, "INSERT INTO consultations (id, visit_id, uhid, status, chief_complaint, diagnosis_icd10,"
                               " follow_up_date, completed_at) VALUES (:i, :v, 'M-1', :s, :cc, CAST(:dx AS jsonb),"
                               " DATE '2026-12-30', now())",
                       i=uuid.uuid4(), v=visits[status], s=status, cc=f"{status} complaint",
                       dx='[{"code": "J02.9", "description": "Acute pharyngitis"}]'))

        _alembic(schema, "upgrade", "0118")
        rows = _run(_fetch(schema, "SELECT c.status, c.chief_complaint, c.diagnosis_icd10, c.provisional_diagnosis_icd10,"
                                   " c.advice, v.version, v.snapshot, v.created_by FROM consultations c"
                                   " LEFT JOIN consultation_versions v ON v.consultation_id = c.id ORDER BY c.status"))
        by_status = {r["status"]: r for r in rows}
        assert len(rows) == 3
        for status in ("completed", "amended", "draft"):
            r = by_status[status]
            assert r["chief_complaint"] == f"{status} complaint"
            assert r["diagnosis_icd10"] == [{"code": "J02.9", "description": "Acute pharyngitis"}]
            assert r["provisional_diagnosis_icd10"] is None and r["advice"] is None
        assert by_status["draft"]["version"] is None
        for status in ("completed", "amended"):
            r = by_status[status]
            assert r["version"] == 1 and r["created_by"] is None
            assert r["snapshot"]["chief_complaint"] == f"{status} complaint"
            assert r["snapshot"]["diagnosis_icd10"] == [{"code": "J02.9", "description": "Acute pharyngitis"}]
            assert r["snapshot"]["follow_up_date"] == "2026-12-30"

        _alembic(schema, "downgrade", "0117")
        assert _run(_fetch(schema, "SELECT to_regclass('consultation_versions') AS t")) == [{"t": None}]
        [kept] = _run(_fetch(schema, "SELECT count(*) AS n FROM consultations WHERE diagnosis_icd10 IS NOT NULL"))
        assert kept["n"] == 3
        _alembic(schema, "upgrade", "head")
    finally:
        _run(_drop(schema))
