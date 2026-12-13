"""A-18: internal referrals with a linked appointment, the receiving doctor's view, external referral letters."""
import re
import uuid
import zlib
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest
from fastapi import HTTPException

from app.api.v1 import appointments as appointments_api
from app.api.v1.referrals import (
    cancel_referral, create_referral, incoming_referrals, referral_letter, visit_referrals,
)
from app.schemas.referral import ReferralCancel, ReferralCreate
from app.services import referrals
from app.services.tenant_provisioning import run_tenant_migrations_sync
from tests.test_facilities_a06 import _alembic, _drop, _exec, _fetch, _register, _run
from tests.test_walkins_a09 import _with_session

IST = ZoneInfo("Asia/Kolkata")


@pytest.fixture(scope="module")
def tenant():
    schema = f"a18_{uuid.uuid4().hex[:8]}"
    _run(_register(schema))
    try:
        run_tenant_migrations_sync(schema)
        yield schema
    finally:
        _run(_drop(schema))


@pytest.fixture(autouse=True)
def _quiet(monkeypatch):
    async def _none(*_a, **_k):
        return None

    monkeypatch.setattr(appointments_api.ws_manager, "broadcast", _none)


def _call(schema, fn):
    return _run(_with_session(schema, fn))


def _day(offset=3) -> date:
    return datetime.now(IST).date() + timedelta(days=offset)


def _doctor(schema, name, day=None, capacity=1):
    doctor_id, user_id = uuid.uuid4(), uuid.uuid4()
    _run(_exec(schema, "INSERT INTO doctors (id, user_id, full_name, specialization, consultation_fee)"
                       " VALUES (:d, :u, :n, 'Cardiology', 0)", d=doctor_id, u=user_id, n=name))
    if day is not None:   # one 30-minute slot, 09:00–09:30
        _run(_exec(schema, "INSERT INTO doctor_schedules (id, doctor_id, weekday, start_time, end_time,"
                           " slot_duration_minutes, capacity, overflow_capacity, is_active, effective_from,"
                           " effective_to, facility_id) VALUES (:s, :d, :w, '09:00', '09:30', 30, :c, 0, true,"
                           " :day, :day, (SELECT id FROM facilities WHERE is_default))",
                   s=uuid.uuid4(), d=doctor_id, w=day.weekday(), c=capacity, day=day))
    return doctor_id, {"sub": str(user_id), "role": "doctor", "tenant_schema": schema, "timezone": "Asia/Kolkata"}


def _visit(schema, doctor_id, appointment_id=None):
    patient_id, visit_id = uuid.uuid4(), uuid.uuid4()
    uhid = f"RF-{uuid.uuid4().hex[:8]}"
    _run(_exec(schema, "INSERT INTO patients (id, uhid, first_name, last_name, gender, phone, dob)"
                       " VALUES (:p, :u, 'Test', 'Referral', 'female', '9000000019', '1980-05-01')",
               p=patient_id, u=uhid))
    _run(_exec(schema, "INSERT INTO visits (id, facility_id, patient_id, uhid, doctor_id, status, appointment_id)"
                       " VALUES (:v, (SELECT id FROM facilities WHERE is_default), :p, :u, :d, 'IN_CONSULTATION', :a)",
               v=visit_id, p=patient_id, u=uhid, d=doctor_id, a=appointment_id))
    return visit_id, patient_id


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


def test_internal_referral_books_the_receiving_doctor_who_sees_it(tenant):
    day = _day()
    from_id, from_user = _doctor(tenant, "Dr Ref From")
    to_id, to_user = _doctor(tenant, "Dr Ref To", day=day)
    _, other_user = _doctor(tenant, "Dr Other")
    visit_id, patient_id = _visit(tenant, from_id)

    with pytest.raises(HTTPException) as exc:                        # only the visit's own doctor refers
        _call(tenant, lambda s: create_referral(ReferralCreate(
            visit_id=visit_id, kind="internal", to_doctor_id=to_id, on_date=day, reason="Chest pain, ECG changes"),
            session=s, current_user=other_user))
    assert exc.value.status_code == 403

    referral = _call(tenant, lambda s: create_referral(ReferralCreate(
        visit_id=visit_id, kind="internal", to_doctor_id=to_id, on_date=day, reason="Chest pain, ECG changes",
        urgency="urgent"), session=s, current_user=from_user))
    assert referral["status"] == "BOOKED" and referral["referral_number"].startswith("REF-")
    [appt] = _run(_fetch(tenant, "SELECT doctor_id, patient_id, slot_time, notes FROM appointments WHERE id = :a",
                         a=referral["appointment_id"]))
    assert (appt["doctor_id"], appt["patient_id"]) == (to_id, patient_id)
    assert appt["slot_time"] == datetime.combine(day, time(9, 0), tzinfo=IST).astimezone(timezone.utc)
    assert appt["notes"] == f"Referral {referral['referral_number']}"

    incoming = _call(tenant, lambda s: incoming_referrals(session=s, current_user=to_user))
    assert [r["id"] for r in incoming] == [referral["id"]] and incoming[0]["from_doctor_name"] == "Dr Ref From"
    assert _call(tenant, lambda s: incoming_referrals(session=s, current_user=other_user)) == []

    with pytest.raises(HTTPException) as exc:                        # the only slot that day is taken
        _call(tenant, lambda s: create_referral(ReferralCreate(
            visit_id=visit_id, kind="internal", to_doctor_id=to_id, on_date=day, reason="Second opinion"),
            session=s, current_user=from_user))
    assert exc.value.status_code == 409
    assert _run(_fetch(tenant, "SELECT count(*) AS n FROM referrals WHERE visit_id = :v", v=visit_id))[0]["n"] == 1

    # the receiving doctor's visit (checked in from the appointment) shows the referral; completing it marks it seen
    new_visit, _ = _visit(tenant, to_id, appointment_id=referral["appointment_id"])
    shown = _call(tenant, lambda s: visit_referrals(new_visit, session=s, _=to_user))
    assert shown["received"]["reason"] == "Chest pain, ECG changes" and shown["received"]["urgency"] == "urgent"

    async def seen(s):
        from app.models.tenant.visit import Visit
        result = await referrals.mark_seen(s, await s.get(Visit, new_visit))
        await s.commit()
        return result
    assert _call(tenant, seen).status == "SEEN"
    audit = _run(_fetch(tenant, "SELECT action FROM audit_logs WHERE resource_id = :r", r=str(referral["id"])))
    assert [a["action"] for a in audit] == ["CREATE"]


def test_external_referral_letter_and_cancellation(tenant):
    from_id, from_user = _doctor(tenant, "Dr Letter")
    _, other_user = _doctor(tenant, "Dr Not Mine")
    visit_id, _ = _visit(tenant, from_id)
    with pytest.raises(ValueError):
        ReferralCreate(visit_id=visit_id, kind="external", reason="needs a name")
    referral = _call(tenant, lambda s: create_referral(ReferralCreate(
        visit_id=visit_id, kind="external", external_doctor_name="Rao", external_facility="City Heart Centre",
        external_specialty="Cardiothoracic surgery", reason="Triple vessel disease for CABG opinion",
        clinical_summary="Exertional angina for 3 months"), session=s, current_user=from_user))
    assert referral["status"] == "REFERRED" and referral["appointment_id"] is None

    response = _call(tenant, lambda s: referral_letter(referral["id"], session=s, current_user=from_user))
    assert response.media_type == "application/pdf"
    text = _pdf_text(response.body)
    for expected in ("Referral letter", referral["referral_number"], "City Heart Centre", "Triple vessel disease",
                     "Exertional angina", "Dr Letter"):
        assert expected in text, expected
    assert "9000000019" not in text                                    # no phone number on the letter
    _call(tenant, lambda s: referral_letter(referral["id"], session=s, current_user=from_user))
    versions = _run(_fetch(tenant, "SELECT count(*) AS n FROM document_versions WHERE parent_id = :p",
                           p=referral["id"]))
    assert versions[0]["n"] == 1                                       # same content, same version

    with pytest.raises(HTTPException) as exc:
        _call(tenant, lambda s: cancel_referral(referral["id"], ReferralCancel(reason="wrong patient"), session=s,
                                                current_user=other_user))
    assert exc.value.status_code == 403
    cancelled = _call(tenant, lambda s: cancel_referral(referral["id"], ReferralCancel(reason="patient declined"),
                                                        session=s, current_user=from_user))
    assert cancelled["status"] == "CANCELLED"
    with pytest.raises(HTTPException) as exc:
        _call(tenant, lambda s: cancel_referral(referral["id"], ReferralCancel(reason="again"), session=s,
                                                current_user=from_user))
    assert exc.value.status_code == 409


def test_migration_is_reversible():
    schema = f"a18m_{uuid.uuid4().hex[:8]}"
    _run(_register(schema))
    try:
        _alembic(schema, "upgrade", "head")
        _alembic(schema, "downgrade", "0112")
        assert _run(_fetch(schema, "SELECT to_regclass('referrals') AS t")) == [{"t": None}]
        _alembic(schema, "upgrade", "head")
    finally:
        _run(_drop(schema))
