"""A-21: UHID series from a PostgreSQL sequence (format per hospital) and encrypted Aadhaar."""
import asyncio
import uuid

import pytest
from fastapi import HTTPException

from app.api.v1.patients import list_patients, register_patient, update_patient
from app.api.v1.uhid_settings import UhidSettingsUpdate, get_uhid_settings, put_uhid_settings
from app.core import pii_crypto
from app.schemas.patient import PatientCreate, PatientUpdate
from app.services import patient_identity
from app.services.tenant_provisioning import run_tenant_migrations_sync
from tests.test_facilities_a06 import _alembic, _drop, _exec, _fetch, _register, _run
from tests.test_walkins_a09 import _with_session

AADHAAR = "234567891234"      # synthetic


@pytest.fixture(scope="module")
def schema():
    name = f"a21_{uuid.uuid4().hex[:8]}"
    _run(_register(name))
    try:
        run_tenant_migrations_sync(name)
        yield name
    finally:
        _run(_drop(name))


def _admin(schema_name):
    return {"sub": str(uuid.uuid4()), "role": "hospital_admin", "tenant_schema": schema_name}


def _payload(n: int, **kw) -> PatientCreate:
    return PatientCreate(first_name="Test", last_name=f"P{n}", gender="other", phone=f"8{n:09d}",
                         override_duplicate=True, **kw)


def _set_format(schema_name, **kw):
    body = UhidSettingsUpdate(**{"prefix": "SSSH", "separator": "-", "digits": 5, **kw})
    return _run(_with_session(schema_name, lambda s: put_uhid_settings(body, session=s, current_user=_admin(schema_name))))


def _new_patient(schema_name, n, **kw):
    return _run(_with_session(schema_name, lambda s: register_patient(
        _payload(n, **kw), session=s, current_user=_admin(schema_name))))


def test_concurrent_registrations_get_unique_sequential_uhids(schema):
    assert _set_format(schema)["next_uhid"] == "SSSH-00001"

    async def burst():
        async def one(n):
            return await _with_session(schema, lambda s: register_patient(
                _payload(n), session=s, current_user=_admin(schema)))
        return await asyncio.gather(*(one(n) for n in range(1, 13)))

    patients = _run(burst())
    assert sorted(p.uhid for p in patients) == [f"SSSH-{n:05d}" for n in range(1, 13)]
    audit = _run(_fetch(schema, "SELECT count(*) AS n FROM audit_logs WHERE action = 'UHID_SETTINGS_UPDATED'"))
    assert audit[0]["n"] == 1


def test_series_continues_from_a_set_number_and_skips_taken_uhids(schema):
    _set_format(schema, next_number=4500)
    _run(_exec(schema, "INSERT INTO patients (id, uhid, first_name, last_name, gender, phone)"
                       " VALUES (:i, 'SSSH-04500', 'Old', 'Record', 'other', '7000000000')", i=uuid.uuid4()))
    assert _new_patient(schema, 100).uhid == "SSSH-04501"
    with pytest.raises(HTTPException) as exc:            # never backwards
        _set_format(schema, next_number=10)
    assert exc.value.status_code == 422
    with pytest.raises(HTTPException) as exc:            # invalid separator
        _set_format(schema, separator="_")
    assert exc.value.status_code == 422
    view = _run(_with_session(schema, lambda s: get_uhid_settings(session=s, _=_admin(schema))))
    assert (view["next_number"], view["next_uhid"]) == (4502, "SSSH-04502")


def test_aadhaar_is_encrypted_masked_and_searchable_by_last4(schema):
    patient = _new_patient(schema, 200, aadhar_number="2345 6789 1234", legacy_uhid="MD-778")
    assert (patient.aadhaar_last4, patient.aadhaar_masked) == ("1234", "XXXX XXXX 1234")

    [row] = _run(_fetch(schema, "SELECT * FROM patients WHERE id = :i", i=patient.id))
    assert "aadhar_number" not in row
    assert AADHAAR not in str(row)                       # not readable anywhere in the row
    assert row["aadhaar_encrypted"].startswith("v1:")
    assert pii_crypto.decrypt(row["aadhaar_encrypted"]) == AADHAAR
    assert row["aadhaar_hash"] == pii_crypto.lookup_hash(AADHAAR)

    def search(q):
        return _run(_with_session(schema, lambda s: list_patients(
            q=q, include_inactive=False, skip=0, limit=20, session=s, _=_admin(schema))))
    assert [p.id for p in search("1234")] == [patient.id]
    assert [p.id for p in search(AADHAAR)] == [patient.id]
    assert [p.id for p in search("MD-778")] == [patient.id]
    assert search("4567") == []                          # middle digits are not searchable

    # Same Aadhaar, different phone: still flagged as a duplicate.
    with pytest.raises(HTTPException) as exc:
        _run(_with_session(schema, lambda s: register_patient(
            PatientCreate(first_name="X", last_name="Y", gender="other", phone="8999999999", aadhar_number=AADHAAR),
            session=s, current_user=_admin(schema))))
    assert exc.value.status_code == 409
    assert exc.value.detail["duplicates"][0]["matched_on"] == ["aadhar_number"]
    assert "aadhar_number" not in exc.value.detail["duplicates"][0]

    # Changing it re-encrypts and the audit trail holds only the last four digits.
    _run(_with_session(schema, lambda s: update_patient(
        patient.id, PatientUpdate(aadhar_number="999988887777"), session=s, current_user=_admin(schema))))
    audits = _run(_fetch(schema, "SELECT old_value::text AS o, new_value::text AS n FROM audit_logs"
                                 " WHERE resource_id = :r", r=str(patient.id)))
    assert all(AADHAAR not in (a["o"] or "") + (a["n"] or "") and "999988887777" not in (a["n"] or "") for a in audits)
    # The change is recorded; the audit service redacts even the last four digits.
    assert any('"aadhaar_last4": "[REDACTED]"' in (a["n"] or "") for a in audits)


def test_aadhaar_is_optional(schema):
    patient = _new_patient(schema, 300)
    assert patient.aadhaar_last4 is None and patient.aadhaar_masked is None


def test_migration_encrypts_existing_aadhaar_and_is_reversible():
    name = f"a21m_{uuid.uuid4().hex[:8]}"
    _run(_register(name))
    try:
        run_tenant_migrations_sync(name)
        _alembic(name, "downgrade", "0113")
        pid = uuid.uuid4()
        _run(_exec(name, "INSERT INTO patients (id, uhid, first_name, last_name, gender, phone, aadhar_number)"
                         " VALUES (:i, 'UHID-20260101-0001', 'Mig', 'Test', 'other', '7000000001', :a)",
                   i=pid, a=AADHAAR))
        _alembic(name, "upgrade", "head")
        [row] = _run(_fetch(name, "SELECT * FROM patients WHERE id = :i", i=pid))
        assert "aadhar_number" not in row and AADHAAR not in str(row)
        assert (row["aadhaar_last4"], pii_crypto.decrypt(row["aadhaar_encrypted"])) == ("1234", AADHAAR)
        [seq] = _run(_fetch(name, "SELECT last_value FROM uhid_seq"))
        assert seq["last_value"] == 1

        _alembic(name, "downgrade", "0113")
        [row] = _run(_fetch(name, "SELECT * FROM patients WHERE id = :i", i=pid))
        assert row["aadhar_number"] == AADHAAR and "aadhaar_hash" not in row
        _alembic(name, "upgrade", "head")
    finally:
        _run(_drop(name))


def test_format_rules():
    assert patient_identity.render({"prefix": "SSSH", "separator": "-", "digits": 5}, 42) == "SSSH-00042"
    assert patient_identity.render({"prefix": "AB", "separator": "", "digits": 3}, 123456) == "AB123456"
    for bad in (("", "-", 5), ("SS SH", "-", 5), ("SSSH", "_", 5), ("SSSH", "-", 2)):
        with pytest.raises(patient_identity.UhidFormatError):
            patient_identity.validate_format(*bad)
