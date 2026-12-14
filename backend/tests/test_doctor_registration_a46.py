"""A-46: doctor registration number and council.

* migration adds the columns to tenant schemas and downgrades cleanly;
* doctor master API stores, returns and clears them;
* prescription PDF prints the number when present and never prints "None" without it;
* snapshots taken before A-46 (no registration keys) keep their shape, so their checksum is unchanged;
* external referral letter prints the referring doctor's number;
* (Schedule H/H1/X register: see tests/test_schedule_register_a19.py, OPD prescriber number.)
"""
import uuid
from datetime import datetime, timezone

import pytest
from pydantic import ValidationError

from app.api.v1.doctors import get_doctor, update_doctor
from app.api.v1.referrals import create_referral, referral_letter
from app.core.prescription_pdf_service import build_prescription_pdf, canonical_prescription_snapshot
from app.schemas.doctor import DoctorCreate, DoctorUpdate
from app.schemas.referral import ReferralCreate
from app.services.consultation_completion import _document_snapshot
from app.services.tenant_provisioning import run_tenant_migrations_sync
from tests.test_facilities_a06 import _alembic, _drop, _exec, _fetch, _register, _run
from tests.test_referrals_a18 import _doctor, _pdf_text, _visit
from tests.test_walkins_a09 import _with_session

ADMIN = {"sub": str(uuid.uuid4()), "role": "hospital_admin"}


@pytest.fixture(scope="module")
def tenant():
    schema = f"a46_{uuid.uuid4().hex[:8]}"
    _run(_register(schema))
    try:
        run_tenant_migrations_sync(schema)
        yield schema
    finally:
        _run(_drop(schema))


def _call(schema, fn):
    return _run(_with_session(schema, fn))


def _admin(schema):
    return {**ADMIN, "tenant_schema": schema}


def test_doctor_master_stores_returns_and_clears_the_registration(tenant):
    doctor_id, _ = _doctor(tenant, "Dr Registered")
    before = _call(tenant, lambda s: get_doctor(doctor_id, session=s, _=_admin(tenant)))
    assert before.registration_number is None and before.registration_council is None

    updated = _call(tenant, lambda s: update_doctor(doctor_id, DoctorUpdate(
        registration_number=" KMC-54321 ", registration_council="Karnataka Medical Council"),
        session=s, current_user=_admin(tenant)))
    assert (updated.registration_number, updated.registration_council) == ("KMC-54321", "Karnataka Medical Council")
    row = _run(_fetch(tenant, "SELECT registration_number, registration_council FROM doctors WHERE id = :d",
                      d=doctor_id))
    assert row == [{"registration_number": "KMC-54321", "registration_council": "Karnataka Medical Council"}]

    cleared = _call(tenant, lambda s: update_doctor(doctor_id, DoctorUpdate(registration_number=""),
                                                    session=s, current_user=_admin(tenant)))
    assert cleared.registration_number is None
    assert cleared.registration_council == "Karnataka Medical Council"


def test_registration_fields_are_validated():
    with pytest.raises(ValidationError):
        DoctorUpdate(registration_number="X" * 51)
    with pytest.raises(ValidationError):
        DoctorUpdate(registration_council="C" * 101)
    created = DoctorCreate(user_id=uuid.uuid4(), full_name="Dr New", specialization="ENT",
                           registration_number="NMC-1", registration_council="NMC")
    assert created.registration_number == "NMC-1"


def _snapshot(**doctor):
    return canonical_prescription_snapshot({
        "id": uuid.uuid4(), "visit_id": uuid.uuid4(), "uhid": "X", "status": "finalized", "instructions": None,
        "medicines": [{"medicine": "Paracetamol 500", "dose": "1", "frequency": "TDS", "duration": "3d"}],
        "created_at": datetime.now(timezone.utc), "patient_id": None, "patient_name": "Test Patient",
        "doctor_id": None, "doctor_name": "Dr Print", **doctor})


def test_prescription_pdf_prints_the_registration_when_present():
    text = _pdf_text(build_prescription_pdf(_snapshot(
        doctor_registration_number="KMC-54321", doctor_registration_council="Karnataka Medical Council")))
    # the PDF text stream escapes parentheses, so check the parts
    assert "Reg. No. KMC-54321 \\(Karnataka Medical Council\\)" in text

    without = _pdf_text(build_prescription_pdf(_snapshot(doctor_registration_number=None,
                                                         doctor_registration_council=None)))
    assert "Dr Print" in without and "Reg. No." not in without and "None" not in without


def test_snapshots_from_before_a46_keep_their_shape():
    old = _snapshot()
    assert old["doctor"] == {"id": None, "name": "Dr Print"}
    new = _snapshot(doctor_registration_number="KMC-1", doctor_registration_council=None)
    assert new["doctor"] == {"id": None, "name": "Dr Print", "registration_number": "KMC-1",
                             "registration_council": None}


def test_completion_snapshot_carries_the_doctors_registration():
    from types import SimpleNamespace
    doctor = SimpleNamespace(id=uuid.uuid4(), full_name="Dr Snap", registration_number="TNMC-9",
                             registration_council="Tamil Nadu Medical Council")
    rx = SimpleNamespace(id=uuid.uuid4(), uhid="X", status="finalized", instructions=None, items=[],
                         created_at=datetime.now(timezone.utc), doctor_id=doctor.id, version=1)
    snap = _document_snapshot(rx, SimpleNamespace(id=uuid.uuid4()), None, doctor)
    assert snap["doctor"]["registration_number"] == "TNMC-9"
    assert snap["doctor"]["registration_council"] == "Tamil Nadu Medical Council"


def test_external_referral_letter_prints_the_registration(tenant):
    from_id, from_user = _doctor(tenant, "Dr Letter Reg")
    _run(_exec(tenant, "UPDATE doctors SET registration_number = 'KMC-777', registration_council = 'KMC'"
                       " WHERE id = :d", d=from_id))
    visit_id, _ = _visit(tenant, from_id)
    referral = _call(tenant, lambda s: create_referral(ReferralCreate(
        visit_id=visit_id, kind="external", external_doctor_name="Rao", external_facility="City Centre",
        reason="Opinion"), session=s, current_user=from_user))
    response = _call(tenant, lambda s: referral_letter(referral["id"], session=s, current_user=from_user))
    assert "Reg. No. KMC-777 \\(KMC\\)" in _pdf_text(response.body)


def test_migration_is_reversible():
    schema = f"a46m_{uuid.uuid4().hex[:8]}"
    _run(_register(schema))
    columns = ("SELECT column_name FROM information_schema.columns WHERE table_schema = :s"
               " AND table_name = 'doctors' AND column_name LIKE 'registration_%' ORDER BY column_name")
    try:
        _alembic(schema, "upgrade", "head")
        assert [r["column_name"] for r in _run(_fetch(schema, columns, s=schema))] == [
            "registration_council", "registration_number"]
        _alembic(schema, "downgrade", "0114")
        assert _run(_fetch(schema, columns, s=schema)) == []
        _alembic(schema, "upgrade", "head")
    finally:
        _run(_drop(schema))
