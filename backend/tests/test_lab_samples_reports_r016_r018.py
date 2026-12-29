"""HMS-R016 report files inside the hospital; HMS-R018 samples, reasons, second-person verification (PostgreSQL)."""
import asyncio
import io
import uuid
from datetime import datetime, timezone

import pytest
from fastapi import HTTPException, UploadFile
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.api.v1 import lab_critical as settings_api
from app.api.v1.lab import (
    download_lab_report, list_lab_orders, reject_lab_order, update_lab_order_status, upload_lab_report,
)
from app.schemas.lab import LabReject, LabVerificationSettings
from app.services import lab_reports, lab_samples
from app.services.document_storage import LocalFileDocumentStorage
from tests.test_consultation_versions_a47 import _call, _staff
from tests.test_facilities_a06 import _alembic, _drop, _engine, _exec, _fetch, _register, _run
from tests.test_lab_critical_r017 import _enter, _order, _verify, events, lab  # noqa: F401
from tests.test_opd_record_safety_r001_r003 import _colleague, _refused, tenant  # noqa: F401
from tests.test_reception_payments_a29b import _allowed

PDF = b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\ntrailer\n<<>>\n%%EOF\n"


def _png() -> bytes:
    from PIL import Image

    out = io.BytesIO()
    Image.new("RGB", (4, 4), "white").save(out, "PNG")
    return out.getvalue()


@pytest.fixture(autouse=True)
def _folder(tmp_path, monkeypatch):
    storage = LocalFileDocumentStorage("lab-reports")
    storage._root = tmp_path / "lab-reports"
    monkeypatch.setattr(lab_reports, "storage", storage)
    return storage._root


@pytest.fixture(autouse=True)
def _one_person(lab):  # noqa: F811
    _run(_exec(lab.t["schema"], "DELETE FROM hospital_settings WHERE key = 'lab_verification'"))


def _upload(lab, order_id, data=PDF, name="report.pdf", user=None):  # noqa: F811
    return _call(lab.t, lambda s: upload_lab_report(order_id, UploadFile(io.BytesIO(data), filename=name), session=s,
                                                    current_user=user or lab.tech, facility_id=lab.t["facility"]))


def _open(lab, order_id, user=None, facility=None):  # noqa: F811
    return _call(lab.t, lambda s: download_lab_report(order_id, session=s, current_user=user or lab.tech,
                                                      facility_id=facility or lab.t["facility"]))


def _ready(lab, value="13"):  # noqa: F811
    order_id, visit_id, doctor = _order(lab)
    _enter(lab, order_id, value)
    return order_id, visit_id, doctor


def _move(lab, order_id, status):  # noqa: F811
    return _call(lab.t, lambda s: update_lab_order_status(order_id, status, session=s, current_user=lab.tech, facility_id=lab.t["facility"]))


def _reject(lab, order_id, reason="Clotted"):  # noqa: F811
    return _call(lab.t, lambda s: reject_lab_order(order_id, LabReject(reason=reason), session=s, current_user=lab.tech,
                                                   facility_id=lab.t["facility"]))


def _waiting(lab, status="sample_pending"):  # noqa: F811
    order_id, visit_id, doctor = _order(lab)
    _run(_exec(lab.t["schema"], "UPDATE lab_orders SET status = :s WHERE id = :o", s=status, o=order_id))
    return order_id, visit_id, doctor


# ── R016 ─────────────────────────────────────────────────────────────────────

def test_report_is_stored_opened_and_replaced(lab, _folder):  # noqa: F811
    order_id, visit_id, doctor = _ready(lab)
    _refused(404, lambda: _open(lab, order_id))
    assert _upload(lab, order_id).report_url == f"/api/v1/lab/{order_id}/results/report"
    opened = _open(lab, order_id, doctor)
    assert opened.body == PDF and opened.media_type == "application/pdf"
    assert opened.headers["x-content-type-options"] == "nosniff" and opened.headers["cache-control"] == "no-store"

    _upload(lab, order_id)                                   # the same file again changes nothing
    picture = _png()
    _upload(lab, order_id, picture, "scan.jpg")              # named .jpg, is a PNG: the content decides
    opened = _open(lab, order_id)
    assert opened.body == picture and opened.media_type == "image/png"
    rows = _run(_fetch(lab.t["schema"], "SELECT replaced_at IS NULL AS now, file_key FROM lab_report_files"
                                        " WHERE lab_order_id = :o ORDER BY uploaded_at", o=order_id))
    assert [r["now"] for r in rows] == [False, True]
    assert all((_folder / r["file_key"]).is_file() for r in rows)          # the replaced file is kept
    patient = _run(_fetch(lab.t["schema"], "SELECT uhid FROM visits WHERE id = :v", v=visit_id))[0]
    assert all(patient["uhid"] not in r["file_key"] for r in rows)
    audits = _run(_fetch(lab.t["schema"], "SELECT action FROM audit_logs WHERE resource_type = 'lab_report_file' AND visit_id = :v"
                                          " ORDER BY timestamp", v=visit_id))
    assert "UPDATE" in {a["action"] for a in audits}


@pytest.mark.parametrize("data,name,code", [
    (b"", "empty.pdf", 422), (b"<html><script>alert(1)</script></html>", "report.pdf", 422), (b"MZ\x90\x00", "report.png", 422),
    (b"\x89PNG\r\n\x1a\nbroken", "scan.png", 422), (PDF + b"0" * lab_reports.MAX_BYTES, "big.pdf", 413),
])
def test_wrong_type_or_size_is_refused(lab, data, name, code):  # noqa: F811
    order_id, _, _ = _ready(lab)
    _refused(code, lambda: _upload(lab, order_id, data, name))
    _refused(404, lambda: _open(lab, order_id))


def test_a_verified_report_cannot_be_changed(lab):  # noqa: F811
    order_id, _, _ = _ready(lab)
    _upload(lab, order_id)
    _verify(lab, order_id)
    _refused(409, lambda: _upload(lab, order_id, _png()))
    assert _open(lab, order_id).body == PDF


def test_only_this_hospital_and_the_patients_doctor_open_it(lab):  # noqa: F811
    order_id, _, _ = _ready(lab)
    _upload(lab, order_id)
    _refused(404, lambda: _open(lab, order_id, _colleague(lab.t)))
    _refused(404, lambda: _open(lab, order_id, facility=uuid.uuid4()))

    schema = f"r016_{uuid.uuid4().hex[:8]}"                  # another hospital, asking for the same order
    _run(_register(schema))
    try:
        _alembic(schema, "upgrade", "head")
        other = {**lab.t, "schema": schema}
        with pytest.raises(HTTPException) as refused:
            _call(other, lambda s: download_lab_report(order_id, session=s, current_user=lab.tech, facility_id=lab.t["facility"]))
        assert refused.value.status_code == 404
    finally:
        _run(_drop(schema))


def test_a_damaged_file_is_not_shown(lab, _folder):  # noqa: F811
    order_id, _, _ = _ready(lab)
    _upload(lab, order_id)
    [stored] = _folder.rglob("*.pdf")
    stored.write_bytes(b"%PDF-1.4 changed")
    _refused(503, lambda: _open(lab, order_id))


# ── R018 ─────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("reason", ["", "  ", "x"])
def test_a_rejection_needs_a_reason(reason):
    with pytest.raises(ValidationError):
        LabReject(reason=reason)


def test_recollecting_links_the_new_sample_to_the_rejected_one(lab):  # noqa: F811
    order_id, visit_id, _ = _waiting(lab)
    _refused(400, lambda: _reject(lab, order_id))             # nothing has been taken yet
    [first] = _move(lab, order_id, "sample_collected").samples
    assert first.attempt == 1 and first.collected_at and str(first.collected_by_user_id) == lab.tech["sub"]
    _move(lab, order_id, "processing")
    rejected = _reject(lab, order_id, "Haemolysed")
    assert rejected.status == "rejected" and rejected.samples[0].rejection_reason == "Haemolysed"
    [row] = _run(_fetch(lab.t["schema"], "SELECT sample_collected_at, processing_started_at FROM lab_orders WHERE id = :o", o=order_id))
    assert row["sample_collected_at"] is None and row["processing_started_at"] is None

    _run(_exec(lab.t["schema"], "UPDATE lab_orders SET ordered_at = now() - interval '3 days' WHERE id = :o", o=order_id))
    listed = _call(lab.t, lambda s: list_lab_orders(status_filter=None, visit_id=None, page_size=200, session=s, current_user=lab.tech,
                                                    facility_id=lab.t["facility"]))
    assert order_id in {o.id for o in listed}                 # still to be taken again, so it stays on the list
    _move(lab, order_id, "sample_pending")
    old, new = _move(lab, order_id, "sample_collected").samples
    assert new.replaces_sample_id == old.id and new.attempt == 2 and new.label != old.label and new.rejected_at is None
    [audit] = _run(_fetch(lab.t["schema"], "SELECT reason, new_value FROM audit_logs WHERE resource_id = :o AND reason IS NOT NULL", o=str(order_id)))
    assert audit["reason"] == "Haemolysed" and audit["new_value"]["sample"] == old.label


def test_a_sample_taken_before_this_version_can_be_rejected(lab):  # noqa: F811
    order_id, _, _ = _waiting(lab, "sample_collected")
    _run(_exec(lab.t["schema"], "UPDATE lab_orders SET sample_collected_at = now() WHERE id = :o", o=order_id))
    [sample] = _reject(lab, order_id).samples
    assert sample.attempt == 1 and sample.collected_at and sample.collected_by_user_id is None


def test_two_people_collecting_together_make_one_sample(lab):  # noqa: F811
    order_id, _, _ = _waiting(lab)

    async def go():
        engine = _engine(lab.t["schema"])
        maker = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

        async def one():
            async with maker() as session:
                await update_lab_order_status(order_id, "sample_collected", session=session, current_user=lab.tech, facility_id=lab.t["facility"])
        try:
            return await asyncio.gather(one(), one(), return_exceptions=True)
        finally:
            await engine.dispose()
    results = _run(go())
    assert [r.status_code for r in results if isinstance(r, HTTPException)] == [400] and results.count(None) == 1
    assert len(_run(_fetch(lab.t["schema"], "SELECT 1 FROM lab_samples WHERE lab_order_id = :o", o=order_id))) == 1


def _verification(lab, **values):  # noqa: F811
    return _call(lab.t, lambda s: settings_api.put_verification_settings(LabVerificationSettings(**values), session=s, current_user=lab.admin))


def test_second_person_must_verify_when_the_hospital_says_so(lab):  # noqa: F811
    order_id, _, _ = _ready(lab)
    assert _verify(lab, order_id).status == "verified"        # off unless the hospital turns it on
    _verification(lab, second_person=True)
    order_id, _, _ = _ready(lab)
    assert "another person" in _refused(403, lambda: _verify(lab, order_id))
    assert _run(_fetch(lab.t["schema"], "SELECT status FROM lab_orders WHERE id = :o", o=order_id)) == [{"status": "result_ready"}]
    lab.tech, first = _staff(lab.t, "lab_technician", "Second Tech"), lab.tech
    assert _verify(lab, order_id).status == "verified" and first["sub"] != lab.tech["sub"]


@pytest.mark.parametrize("utc,alone", [("14:29", False), ("14:30", True), ("20:00", True), ("01:29", True), ("01:30", False)])
def test_night_hours_are_in_hospital_time(lab, utc, alone):  # noqa: F811
    _verification(lab, second_person=True, alone_from="20:00", alone_to="07:00")
    order_id, _, _ = _ready(lab)
    now = datetime.fromisoformat(f"2026-12-29T{utc}").replace(tzinfo=timezone.utc)

    async def check(session):
        from sqlalchemy import select

        from app.models.tenant.lab_order import LabResult
        result = await session.scalar(select(LabResult).where(LabResult.lab_order_id == order_id))
        await lab_samples.require_second_person(session, result, lab.tech, now=now)
    if alone:
        _call(lab.t, check)
    else:
        _refused(403, lambda: _call(lab.t, check))


@pytest.mark.parametrize("values", [{"alone_from": "20:00"}, {"alone_from": "25:00", "alone_to": "07:00"}, {"alone_from": "07:00", "alone_to": "07:00"}])
def test_bad_night_hours_are_refused(values):
    with pytest.raises(ValidationError):
        LabVerificationSettings(second_person=True, **values)


def test_card_shows_whether_the_patient_has_come(lab):  # noqa: F811
    order_id, visit_id, _ = _waiting(lab, "ordered")

    def shown():
        [order] = _call(lab.t, lambda s: list_lab_orders(status_filter=None, visit_id=visit_id, session=s, current_user=lab.tech,
                                                         facility_id=lab.t["facility"]))
        return order.patient_arrival
    assert shown() is None                                    # still with the doctor
    route, step = uuid.uuid4(), uuid.uuid4()
    _run(_exec(lab.t["schema"], "INSERT INTO patient_routes (id, visit_id, patient_id, uhid, facility_id, status, version, created_at, updated_at)"
                                " SELECT :r, id, patient_id, uhid, facility_id, 'AWAITING_PATIENT', 1, now(), now() FROM visits WHERE id = :v", r=route, v=visit_id))
    _run(_exec(lab.t["schema"], "INSERT INTO patient_route_steps (id, route_id, visit_id, destination, source_type, source_record_id, source_record_ids,"
                                " status, late_presentation, version, created_at, updated_at) VALUES (:s, :r, :v, 'LAB', 'lab_order', :o, jsonb_build_array(CAST(:t AS text)),"
                                " 'AWAITING_PATIENT', false, 1, now(), now())", s=step, r=route, v=visit_id, o=order_id, t=str(order_id)))
    assert shown().status == "AWAITING_PATIENT" and shown().presented_at is None
    _move(lab, order_id, "sample_pending")
    _move(lab, order_id, "sample_collected")                  # the sample is taken, so the patient is here (HMS-R007)
    assert shown().presented_at is not None


@pytest.mark.parametrize("method,path,roles", [
    ("POST", "/api/v1/lab/{order_id}/results/upload", {"lab_technician", "hospital_admin"}),
    ("GET", "/api/v1/lab/{order_id}/results/report", {"doctor", "lab_technician", "hospital_admin"}),
    ("POST", "/api/v1/lab/{order_id}/reject", {"lab_technician", "hospital_admin"}),
    ("GET", "/api/v1/lab/verification-settings", {"lab_technician", "hospital_admin"}),
    ("PUT", "/api/v1/lab/verification-settings", {"hospital_admin"}),
])
def test_roles(method, path, roles):
    everyone = ("doctor", "lab_technician", "hospital_admin", "nurse", "receptionist", "pharmacist", "billing_officer")
    assert {role for role in everyone if _allowed(method, path, role)} == roles


def test_migrations_are_reversible():
    schema = f"r018m_{uuid.uuid4().hex[:8]}"
    _run(_register(schema))
    tables = "SELECT table_name FROM information_schema.tables WHERE table_schema = :s AND table_name IN ('lab_report_files', 'lab_samples')"
    try:
        for command, target, count in (("upgrade", "0133", 0), ("upgrade", "0134", 1), ("upgrade", "0135", 2), ("downgrade", "0133", 0), ("upgrade", "head", 2)):
            _alembic(schema, command, target)
            assert len(_run(_fetch(schema, tables, s=schema))) == count
    finally:
        _run(_drop(schema))
