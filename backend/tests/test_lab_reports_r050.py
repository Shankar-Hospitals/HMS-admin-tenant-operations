"""HMS-R050: the lab report with its versions, corrections of verified results, the sample label (PostgreSQL)."""
import asyncio
import json
import uuid
from types import SimpleNamespace

import pytest
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.api.public.v1.documents import load_document_bytes
from app.api.v1 import lab as api
from app.core.lab_report_pdf_service import build_lab_report_pdf, build_sample_label_pdf, flag_text
from app.schemas.lab import LabCorrectionCreate
from app.schemas.lab_critical import LabVerify
from app.services import lab_report_document
from app.services.document_storage import LocalFileDocumentStorage
from tests.test_consultation_versions_a47 import _call, _staff
from tests.test_facilities_a06 import _alembic, _drop, _engine, _exec, _fetch, _register, _run
from tests.test_lab_critical_r017 import _acknowledge, _alerts, _critical, _enter, _order, _verify, events, lab  # noqa: F401
from tests.test_opd_record_safety_r001_r003 import _colleague, _refused, tenant  # noqa: F401
from tests.test_reception_payments_a29b import _allowed

pytestmark = pytest.mark.usefixtures("events")


@pytest.fixture(autouse=True)
def drawn(tmp_path, monkeypatch, lab):  # noqa: F811
    """Files in a folder of the test's own; what was drawn can be looked at without reading a PDF."""
    storage = LocalFileDocumentStorage()
    storage._root = tmp_path / "documents"
    monkeypatch.setattr(lab_report_document, "storage", storage)
    monkeypatch.setattr("app.api.public.v1.documents.prescription_document_storage", storage)
    _run(_exec(lab.t["schema"], "DELETE FROM hospital_settings WHERE key = 'lab_verification'"))
    _run(_exec(lab.t["schema"], "DELETE FROM notification_templates WHERE template_key = 'lab_report_ready'"))
    snapshots = []
    monkeypatch.setattr(lab_report_document, "build_lab_report_pdf",
                        lambda snapshot, logo=None: snapshots.append(snapshot) or build_lab_report_pdf(snapshot, logo))
    return snapshots


def _as(lab, call, user=None, **kw):  # noqa: F811
    kw.setdefault("facility_id", lab.t["facility"])
    return _call(lab.t, lambda s: call(session=s, current_user=user or lab.tech, **kw))


def _print(lab, order_id, user=None, version=None, **kw):  # noqa: F811
    return _as(lab, api.print_lab_report, user, order_id=order_id, version=version, **kw)


def _correct(lab, order_id, value, user=None, reason="Wrong tube read", **kw):  # noqa: F811
    return _as(lab, api.enter_lab_correction, user, order_id=order_id, payload=LabCorrectionCreate(results={lab.code: value}, reason=reason, **kw))


def _confirm(lab, order_id, user=None, confirmed=False):  # noqa: F811
    return _as(lab, api.verify_lab_correction, user, order_id=order_id, payload=LabVerify(critical_confirmed=confirmed))


def _verified(lab, value="11"):  # noqa: F811
    order_id, visit_id, doctor = _order(lab)
    _enter(lab, order_id, value)
    _verify(lab, order_id)
    return order_id, visit_id, doctor


# ── the report ───────────────────────────────────────────────────────────────

def test_a_verified_order_prints_one_report_with_marks_and_names(lab, drawn):  # noqa: F811
    order_id, visit_id, doctor = _order(lab)
    _refused(409, lambda: _print(lab, order_id))
    _enter(lab, order_id, "11")
    _refused(409, lambda: _print(lab, order_id))                 # typed but not verified
    _verify(lab, order_id)
    first = _print(lab, order_id)
    assert first.body.startswith(b"%PDF") and first.media_type == "application/pdf" and first.headers["cache-control"] == "no-store"
    assert _print(lab, order_id, doctor).body == first.body and len(drawn) == 1          # made once
    [snapshot] = drawn
    [test] = snapshot["tests"]
    assert (test["name"], test["value"], test["unit"], test["reference_range"]) == ("Haemoglobin", "11", "g/dL", "12-16")
    assert flag_text(test["flag"]) == "LOW"
    assert snapshot["report"]["reported_by"] and snapshot["report"]["verified_by"] and snapshot["patient"]["uhid"]
    assert snapshot["report"]["correction"] is None and snapshot["report"]["verified_at"].endswith("+05:30")
    assert [v.version for v in _as(lab, api.lab_report_versions, order_id=order_id)] == [1]


def test_marks():
    assert [flag_text(f) for f in (None, {"level": "unchecked"}, {"level": "abnormal", "direction": "high"},
                                   {"level": "critical", "direction": "low"}, {"level": "critical", "direction": None})] \
        == ["", "", "HIGH", "CRITICAL LOW", "CRITICAL"]


def test_an_order_with_only_a_file_has_no_report_of_its_own(lab):  # noqa: F811
    order_id, _, _ = _verified(lab)
    _run(_exec(lab.t["schema"], "UPDATE lab_results SET results = NULL WHERE lab_order_id = :o", o=order_id))
    _refused(404, lambda: _print(lab, order_id))


def test_only_the_patients_doctor_and_the_lab_open_it(lab):  # noqa: F811
    order_id, _, _ = _verified(lab)
    _refused(404, lambda: _print(lab, order_id, _colleague(lab.t)))
    _refused(404, lambda: _print(lab, order_id, facility_id=uuid.uuid4()))
    staff = {"lab_technician", "hospital_admin"}
    for method, path, roles in (("GET", "report.pdf", staff | {"doctor"}), ("GET", "report/versions", staff | {"doctor"}), ("GET", "label.pdf", staff),
                                ("POST", "report/send", staff), ("POST", "correction", staff), ("POST", "correction/verify", staff),
                                ("POST", "correction/withdraw", staff)):
        everyone = ("doctor", "nurse", "receptionist", "pharmacist", "billing_officer", "auditor", "lab_technician", "hospital_admin")
        assert {r for r in everyone if _allowed(method, f"/api/v1/lab/{{order_id}}/{path}", r)} == roles


def test_two_people_opening_it_at_once_make_one_report(lab):  # noqa: F811
    order_id, _, _ = _verified(lab)

    async def both():
        engine = _engine(lab.t["schema"])
        make = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

        async def one():
            async with make() as s:
                return await api.print_lab_report(order_id, version=None, session=s, current_user=lab.tech, facility_id=lab.t["facility"])
        try:
            return await asyncio.gather(one(), one(), one())
        finally:
            await engine.dispose()
    assert len({r.body for r in _run(both())}) == 1
    assert len(_as(lab, api.lab_report_versions, order_id=order_id)) == 1


def test_odd_signs_long_values_and_a_damaged_logo_do_not_stop_it(tmp_path, monkeypatch):
    from PIL import Image

    (tmp_path / "tenant-logos").mkdir()
    Image.new("RGB", (30, 10), "blue").save(tmp_path / "tenant-logos" / "a.webp")
    (tmp_path / "tenant-logos" / "b.png").write_bytes(b"not a picture")
    monkeypatch.setattr(lab_report_document, "get_uploads_dir", lambda: tmp_path)
    logo = lab_report_document._logo("/uploads/tenant-logos/a.webp?v=1")
    assert logo.startswith(b"\x89PNG")
    assert lab_report_document._logo("/uploads/tenant-logos/b.png") is lab_report_document._logo("/../../etc/passwd") is None
    tests = [{"name": f"<b>Test & {n}", "value": "≤ 5 " + "x" * 190, "unit": "µL", "reference_range": "≥ 2 – 7",
              "flag": {"level": "critical", "direction": "high"}, "earlier": "3"} for n in range(60)]
    report = {"revision": 2, "notes": "a < b\nsecond line", "correction": {"reason": "R&D <i>", "at": "2027-01-01T10:00:00+05:30"}}
    assert build_lab_report_pdf({"patient": {}, "report": report, "tests": tests}, logo).startswith(b"%PDF")


# ── corrections ──────────────────────────────────────────────────────────────

def test_a_correction_makes_a_new_version_and_keeps_the_earlier_one(lab, drawn, events):  # noqa: F811
    order_id, visit_id, doctor = _verified(lab)                   # nobody opened the first report yet
    waiting = _correct(lab, order_id, "14")
    assert waiting.result.results == {lab.code: "11"} and waiting.corrections[0].verified_at is None      # the old value still counts
    _refused(409, lambda: _correct(lab, order_id, "15"))
    del events[:]
    done = _confirm(lab, order_id)
    assert done.status == "verified" and done.result.results == {lab.code: "14"} and done.result.flags == {}
    assert done.result.revision == 2 and done.result.corrected_at and done.corrections[0].verified_at
    assert ("visit:update", "lab_results_corrected") in {(c, m["event"]) for c, m in events}

    assert [v.version for v in _as(lab, api.lab_report_versions, order_id=order_id)] == [1, 2]
    assert [s["tests"][0]["value"] for s in drawn] == ["11", "14"]
    assert drawn[1]["tests"][0]["earlier"] == "11" and drawn[1]["report"]["correction"]["reason"] == "Wrong tube read"
    assert _print(lab, order_id).body != _print(lab, order_id, version=1).body
    assert len(drawn) == 2
    _refused(404, lambda: _print(lab, order_id, version=3))
    [row] = _run(_fetch(lab.t["schema"], "SELECT before FROM lab_result_corrections WHERE lab_order_id = :o", o=order_id))
    assert row["before"]["results"] == {lab.code: "11"} and row["before"]["flags"][lab.code]["direction"] == "low"
    [audit] = _run(_fetch(lab.t["schema"], "SELECT reason, old_value FROM audit_logs WHERE resource_type = 'lab_result' AND visit_id = :v"
                                           " AND reason IS NOT NULL", v=visit_id))
    assert audit["reason"] == "Wrong tube read"


def test_a_withdrawn_correction_changes_nothing(lab):  # noqa: F811
    order_id, _, _ = _verified(lab)
    _refused(409, lambda: _confirm(lab, order_id))
    _correct(lab, order_id, "14")
    after = _as(lab, api.withdraw_lab_correction, order_id=order_id)
    assert after.result.results == {lab.code: "11"} and after.result.revision == 1 and after.corrections == []
    _correct(lab, order_id, "15")                                 # a new one can be entered


def test_only_verified_results_are_corrected_and_only_with_a_reason(lab):  # noqa: F811
    order_id, _, _ = _order(lab)
    _enter(lab, order_id, "11")
    _refused(409, lambda: _correct(lab, order_id, "14"))
    for bad in ({"results": {}, "reason": "Typing error"}, {"results": {"HB": " "}, "reason": "Typing error"}, {"results": {"HB": "1"}, "reason": " x "}):
        with pytest.raises(ValidationError):
            LabCorrectionCreate(**bad)


def test_another_person_verifies_a_correction_where_the_hospital_wants_it(lab):  # noqa: F811
    order_id, _, _ = _verified(lab)
    _run(_exec(lab.t["schema"], "INSERT INTO hospital_settings (key, value) VALUES ('lab_verification', CAST(:v AS jsonb))",
               v=json.dumps({"second_person": True, "alone_from": None, "alone_to": None})))
    _correct(lab, order_id, "14")
    _refused(403, lambda: _confirm(lab, order_id))
    assert _confirm(lab, order_id, _staff(lab.t, "lab_technician", "Second Tech")).result.revision == 2


def test_a_corrected_critical_value_alerts_the_doctor_again(lab):  # noqa: F811
    order_id, _, doctor = _critical(lab, "3.1")
    _acknowledge(lab, _alerts(lab, doctor)[0]["id"], doctor)
    assert _alerts(lab, doctor) == []
    _correct(lab, order_id, "25")
    _refused(409, lambda: _confirm(lab, order_id))               # the lab must confirm the new critical value
    done = _confirm(lab, order_id, confirmed=True)
    assert done.critical_alert.acknowledged_at is None
    [alert] = _alerts(lab, doctor)
    assert alert["values"][0]["value"] == "25"


def test_an_alert_about_a_wrong_value_is_closed(lab):  # noqa: F811
    order_id, _, doctor = _critical(lab, "3.1")
    _correct(lab, order_id, "13.1", reason="Decimal point")
    done = _confirm(lab, order_id)
    assert _alerts(lab, doctor) == []
    assert "Decimal point" in done.critical_alert.acknowledgement_note and "laboratory" in done.critical_alert.acknowledged_by_name


def test_two_people_cannot_both_correct_the_same_results(lab):  # noqa: F811
    order_id, _, _ = _verified(lab)

    async def both():
        engine = _engine(lab.t["schema"])
        make = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

        async def one(value):
            async with make() as s:
                return await api.enter_lab_correction(order_id, LabCorrectionCreate(results={lab.code: value}, reason="Typing error"),
                                                      session=s, current_user=lab.tech, facility_id=lab.t["facility"])
        try:
            return await asyncio.gather(one("13"), one("14"), return_exceptions=True)
        finally:
            await engine.dispose()
    results = _run(both())
    assert sorted(getattr(r, "status_code", 201) for r in results) == [201, 409]


# ── sending ──────────────────────────────────────────────────────────────────

def _template(lab):  # noqa: F811
    _run(_exec(lab.t["schema"], "INSERT INTO notification_templates (id, template_key, channel, language, provider, provider_template_ref, variables,"
                                " buttons, has_document, is_active) VALUES (:i, 'lab_report_ready', 'sms', 'en', 'msg91', 'ref',"
                                " CAST('[\"document_link\"]' AS jsonb), CAST('[]' AS jsonb), false, true)", i=uuid.uuid4()))


def _send(lab, order_id):  # noqa: F811
    return _as(lab, api.send_lab_report, order_id=order_id)


def test_the_report_is_sent_only_when_it_is_safe(lab):  # noqa: F811
    order_id, visit_id, doctor = _critical(lab, "3.1")
    _refused(409, lambda: _send(lab, order_id))                  # no doctor has seen the critical value
    _acknowledge(lab, _alerts(lab, doctor)[0]["id"], doctor)
    _refused(409, lambda: _send(lab, order_id))                  # no text registered
    _template(lab)
    _correct(lab, order_id, "3.2")
    _refused(409, lambda: _send(lab, order_id))                  # a correction is waiting
    _as(lab, api.withdraw_lab_correction, order_id=order_id)
    assert _send(lab, order_id) == {"status": "queued", "version": 1}
    [note] = _run(_fetch(lab.t["schema"], "SELECT n.attachment, n.variables FROM notifications n JOIN visits v ON v.patient_id = n.patient_id"
                                          " WHERE v.id = :v AND n.template_key = 'lab_report_ready'", v=visit_id))
    assert note["attachment"] == {"type": "lab_report", "lab_order_id": str(order_id)}
    assert "3.1" not in json.dumps(note["variables"])            # no result in the message


def test_the_worker_makes_the_link(lab, monkeypatch):  # noqa: F811
    from app.core.config import settings
    from app.services.document_links import verify_document_token
    from app.services.notification_delivery import NotificationDelivery

    monkeypatch.setattr(settings, "PUBLIC_BASE_URL", "https://hms.example.test")
    order_id, _, _ = _verified(lab)
    n = SimpleNamespace(attachment={"type": "lab_report", "lab_order_id": str(order_id)})
    link = _call(lab.t, lambda s: NotificationDelivery._document_link(
        SimpleNamespace(_lab_report_link=lambda *a: NotificationDelivery._lab_report_link(None, *a)), s, lab.t["schema"], n))
    schema, document_id = verify_document_token(link.rsplit("/", 1)[1])
    assert schema == lab.t["schema"] and document_id


def test_a_link_sent_before_a_correction_opens_the_corrected_report(lab):  # noqa: F811
    order_id, _, _ = _verified(lab)
    _print(lab, order_id)
    [old] = _run(_fetch(lab.t["schema"], "SELECT id FROM document_versions WHERE parent_id = :o", o=order_id))
    _correct(lab, order_id, "14")
    _confirm(lab, order_id)

    async def opened():
        from app.db.engine import engine
        try:
            return await load_document_bytes(lab.t["schema"], old["id"])
        finally:
            await engine.dispose()
    assert _run(opened()) == _print(lab, order_id, version=2).body


# ── the label, and finding an order by it ────────────────────────────────────

def _sampled(lab):  # noqa: F811
    order_id, visit_id, doctor = _order(lab)
    _run(_exec(lab.t["schema"], "UPDATE lab_orders SET status = 'sample_pending' WHERE id = :o", o=order_id))
    _run(_exec(lab.t["schema"], "INSERT INTO hospital_settings (key, value) VALUES ('lab_payment', '\"later\"') ON CONFLICT (key) DO UPDATE"
                                " SET value = excluded.value"))
    order = _as(lab, api.update_lab_order_status, order_id=order_id, new_status="sample_collected")
    return order_id, visit_id, doctor, order.samples[-1].label


def test_the_label_holds_the_sample_number(lab, monkeypatch):  # noqa: F811
    order_id, _, _ = _order(lab)
    _refused(409, lambda: _as(lab, api.print_sample_label, order_id=order_id, copies=1))
    order_id, _, _, number = _sampled(lab)
    seen = []
    monkeypatch.setattr(api, "build_sample_label_pdf", lambda label, copies: seen.append(label) or build_sample_label_pdf(label, copies))
    printed = _as(lab, api.print_sample_label, order_id=order_id, copies=2)
    assert printed.body.startswith(b"%PDF") and printed.body.count(b"/Type /Page\n") == 2
    assert seen[0]["sample"] == number and lab.code in seen[0]["tests"]


def test_the_bars_fit_the_label():
    from reportlab.graphics.barcode import code128
    from reportlab.lib.units import mm
    assert code128.Code128("S-9999999", barWidth=0.33 * mm, quiet=0).width <= 46 * mm


def _find(lab, search, user=None):  # noqa: F811
    return [o.id for o in _as(lab, api.list_lab_orders, user, status_filter=None, visit_id=None, search=search, page=1, page_size=50)]


def test_an_order_is_found_by_its_label_or_uhid_also_when_it_is_old_and_finished(lab):  # noqa: F811
    order_id, _, doctor, number = _sampled(lab)
    _run(_exec(lab.t["schema"], "UPDATE lab_orders SET status = 'completed', ordered_at = now() - interval '40 days' WHERE id = :o", o=order_id))
    [uhid] = _run(_fetch(lab.t["schema"], "SELECT uhid FROM lab_orders WHERE id = :o", o=order_id))
    assert order_id not in _find(lab, "")
    assert _find(lab, f" {number.lower()} ") == [order_id] and order_id in _find(lab, uhid["uhid"].lower())
    assert _find(lab, "S-999999999") == [] and _find(lab, "' OR 1=1") == []
    assert _find(lab, number, _colleague(lab.t)) == [] and _find(lab, number, doctor) == [order_id]


# ── migration ────────────────────────────────────────────────────────────────

def test_migration_0150_goes_back_only_while_nothing_was_corrected(lab):  # noqa: F811
    schema = f"r050_{uuid.uuid4().hex[:8]}"
    _run(_register(schema))
    try:
        for step in (("upgrade", "head"), ("downgrade", "0149"), ("upgrade", "head")):
            _alembic(schema, *step)
        columns = _run(_fetch(schema, "SELECT column_name FROM information_schema.columns WHERE table_schema = :s AND table_name = 'lab_results'", s=schema))
        assert {"revision", "corrected_at"} <= {c["column_name"] for c in columns}
    finally:
        _run(_drop(schema))
    order_id, _, _ = _verified(lab)
    _correct(lab, order_id, "14")
    with pytest.raises(Exception, match="Lab results were corrected"):
        _alembic(lab.t["schema"], "downgrade", "0149")
