"""A-27: medical certificates and procedure consent forms."""
import asyncio
import base64
import io
import uuid
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.api.v1 import certificates as api
from app.schemas.certificate import (
    CancelRequest, CertificateCreate, CertificateTemplateCreate, CertificateTemplateUpdate, ConsentFormCreate,
    ConsentSignature,
)
from app.services import certificates as svc
from app.services.tenant_provisioning import run_tenant_migrations_sync
from tests.test_facilities_a06 import _alembic, _drop, _exec, _fetch, _register, _run
from tests.test_referrals_a18 import _pdf_text as _raw_pdf_text
from tests.test_walkins_a09 import _engine, _with_session


@pytest.fixture(scope="module")
def tenant():
    schema = f"a27_{uuid.uuid4().hex[:8]}"
    _run(_register(schema, hospital="A27 Hospital"))
    try:
        run_tenant_migrations_sync(schema)
        yield schema
    finally:
        _run(_drop(schema))


def _today() -> date:
    """The hospital's date, which the certificate uses. After midnight in India it is still yesterday in UTC."""
    return datetime.now(ZoneInfo("Asia/Kolkata")).date()


@pytest.fixture(autouse=True)
def _consent_files(tmp_path, monkeypatch):
    from app.services.document_storage import LocalFileDocumentStorage

    storage = LocalFileDocumentStorage.__new__(LocalFileDocumentStorage)
    storage._root = tmp_path / "consents"
    monkeypatch.setattr(svc, "consent_file_storage", storage)
    docs = LocalFileDocumentStorage.__new__(LocalFileDocumentStorage)
    docs._root = tmp_path / "documents"
    monkeypatch.setattr(api, "prescription_document_storage", docs)


def _pdf_text(pdf: bytes) -> str:
    return _raw_pdf_text(pdf).replace("\\(", "(").replace("\\)", ")")


def _call(schema, fn):
    return _run(_with_session(schema, fn))


def _doctor(schema, name="Cert Doctor", reg=True):
    doctor_id, user_id = uuid.uuid4(), uuid.uuid4()
    _run(_exec(schema, "INSERT INTO doctors (id, user_id, full_name, specialization, qualification, consultation_fee,"
                       " registration_number, registration_council) VALUES (:d, :u, :n, 'General Medicine', 'MBBS',"
                       " 0, :r, :c)", d=doctor_id, u=user_id, n=name, r="KMC-27001" if reg else None,
               c="Karnataka Medical Council" if reg else None))
    return doctor_id, {"sub": str(user_id), "role": "doctor", "tenant_schema": schema, "timezone": "Asia/Kolkata"}


def _visit(schema, doctor_id, status="IN_CONSULTATION"):
    patient_id, visit_id = uuid.uuid4(), uuid.uuid4()
    uhid = f"MC-{uuid.uuid4().hex[:8]}"
    _run(_exec(schema, "INSERT INTO patients (id, uhid, first_name, last_name, gender, phone, dob)"
                       " VALUES (:p, :u, 'Test', 'Certificate', 'female', '9000000027', '1990-03-15')",
               p=patient_id, u=uhid))
    _run(_exec(schema, "INSERT INTO visits (id, facility_id, patient_id, uhid, doctor_id, status)"
                       " VALUES (:v, (SELECT id FROM facilities WHERE is_default), :p, :u, :d, :s)",
               v=visit_id, p=patient_id, u=uhid, d=doctor_id, s=status))
    return visit_id, patient_id, uhid


def _user(schema, role):
    return {"sub": str(uuid.uuid4()), "role": role, "tenant_schema": schema, "timezone": "Asia/Kolkata"}


def _role_check(router, path, method):
    route = next(r for r in router.routes if r.path == path and method in r.methods)
    [check] = [d.call for d in route.dependant.dependencies if d.name == "current_user"]
    allowed = []
    for role in ("doctor", "nurse", "receptionist", "hospital_admin", "pharmacist", "billing"):
        try:
            _run(check(current_user={"role": role}))
            allowed.append(role)
        except HTTPException as exc:
            assert exc.status_code == 403
    return allowed


def _png() -> bytes:
    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", (120, 40), "white").save(buf, format="PNG")
    return buf.getvalue()


def _sick_leave(visit_id, **kw):
    today = _today()
    return CertificateCreate(visit_id=visit_id, kind="sick_leave", from_date=today, to_date=today + timedelta(days=2),
                             **kw)


# ── roles ─────────────────────────────────────────────────────────────────────

def test_only_doctors_issue_certificates_and_consent_forms():
    assert _role_check(api.certificates_router, "", "POST") == ["doctor"]
    assert _role_check(api.consent_router, "", "POST") == ["doctor"]
    assert _role_check(api.certificates_router, "/{certificate_id}/cancel", "POST") == ["doctor", "hospital_admin"]
    assert _role_check(api.consent_router, "/{consent_id}/signature", "POST") == ["doctor", "nurse", "receptionist"]
    assert _role_check(api.templates_router, "", "POST") == ["hospital_admin"]
    assert _role_check(api.certificates_router, "/patient/{patient_id}", "GET") == [
        "doctor", "nurse", "receptionist", "hospital_admin"]


def test_a_doctor_issues_only_for_their_own_visit(tenant):
    doctor_id, doctor = _doctor(tenant)
    _, other = _doctor(tenant, "Other Doctor")
    visit_id, _, _ = _visit(tenant, doctor_id)
    with pytest.raises(HTTPException) as exc:
        _call(tenant, lambda s: api.issue_certificate(_sick_leave(visit_id), session=s, current_user=other))
    assert exc.value.status_code == 403
    cancelled_visit, _, _ = _visit(tenant, doctor_id, status="CANCELLED")
    with pytest.raises(HTTPException) as exc:
        _call(tenant, lambda s: api.issue_certificate(_sick_leave(cancelled_visit), session=s, current_user=doctor))
    assert exc.value.status_code == 409


def test_certificate_input_rules():
    v = uuid.uuid4()
    today = _today()
    with pytest.raises(ValidationError):
        CertificateCreate(visit_id=v, kind="sick_leave", from_date=today)                       # needs both dates
    with pytest.raises(ValidationError):
        CertificateCreate(visit_id=v, kind="sick_leave", from_date=today, to_date=today - timedelta(days=1))
    with pytest.raises(ValidationError):
        CertificateCreate(visit_id=v, kind="fitness")                                            # fit from when
    with pytest.raises(ValidationError):
        CertificateCreate(visit_id=v, kind="general", from_date=today, to_date=today)            # no to date
    CertificateCreate(visit_id=v, kind="general")


# ── numbering ─────────────────────────────────────────────────────────────────

def test_serial_numbers_are_unique_under_concurrency(tenant):
    doctor_id, doctor = _doctor(tenant)
    visit_id, _, _ = _visit(tenant, doctor_id)

    async def one(kind):
        engine = _engine(tenant)
        try:
            async with async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)() as s:
                if kind == "certificate":
                    return (await api.issue_certificate(_sick_leave(visit_id), session=s,
                                                        current_user=doctor))["certificate_number"]
                return (await api.create_consent_form(ConsentFormCreate(visit_id=visit_id, procedure_name="Suturing"),
                                                      session=s, current_user=doctor))["consent_number"]
        finally:
            await engine.dispose()

    async def all_at_once():
        return await asyncio.gather(*(one(k) for k in ["certificate"] * 10 + ["consent"] * 6))

    numbers = _run(all_at_once())
    certs, consents = numbers[:10], numbers[10:]
    assert len(set(certs)) == 10 and all(n.startswith("MC-") and len(n) == 9 for n in certs)
    assert len(set(consents)) == 6 and all(n.startswith("CF-") for n in consents)
    rows = _run(_fetch(tenant, "SELECT certificate_number FROM medical_certificates WHERE visit_id = :v", v=visit_id))
    assert sorted(r["certificate_number"] for r in rows) == sorted(certs)


def test_numbers_are_per_hospital():
    other = f"a27b_{uuid.uuid4().hex[:8]}"
    _run(_register(other, hospital="A27 Other"))
    try:
        run_tenant_migrations_sync(other)
        doctor_id, doctor = _doctor(other)
        visit_id, _, _ = _visit(other, doctor_id)
        cert = _call(other, lambda s: api.issue_certificate(_sick_leave(visit_id), session=s, current_user=doctor))
        assert cert["certificate_number"] == "MC-000001"
    finally:
        _run(_drop(other))


# ── certificates ──────────────────────────────────────────────────────────────

def test_sick_leave_certificate_text_snapshot_and_pdf(tenant):
    doctor_id, doctor = _doctor(tenant, "Asha Rao")
    visit_id, patient_id, uhid = _visit(tenant, doctor_id)
    today = _today()
    cert = _call(tenant, lambda s: api.issue_certificate(
        _sick_leave(visit_id, diagnosis="Acute viral fever", remarks="Review if fever persists"),
        session=s, current_user=doctor))
    assert cert["status"] == "ISSUED" and cert["days"] == 3 and cert["doctor_name"] == "Asha Rao"
    age = today.year - 1990 - ((today.month, today.day) < (3, 15))
    assert cert["body"] == (
        f"This is to certify that Test Certificate ({age} years, Female), UHID {uhid}, was examined by me on "
        f"{svc.fmt_date(today)} and is advised rest from {svc.fmt_date(today)} to "
        f"{svc.fmt_date(today + timedelta(days=2))} (3 days) on medical grounds.")

    async def snap(s):
        from app.models.tenant.certificate import MedicalCertificate
        return await svc.certificate_snapshot(s, await s.get(MedicalCertificate, cert["id"]), "A27 Hospital")

    snapshot = _call(tenant, snap)
    assert snapshot == {
        "certificate": {"number": cert["certificate_number"], "kind": "sick_leave",
                        "title": "Medical certificate (sick leave)", "issued_on": today.isoformat(),
                        "from_date": today.isoformat(), "to_date": (today + timedelta(days=2)).isoformat(),
                        "days": 3, "addressed_to": None, "body": cert["body"], "diagnosis": "Acute viral fever",
                        "remarks": "Review if fever persists", "status": "ISSUED"},
        "cancelled": None,
        "hospital": "A27 Hospital",
        "patient": {"name": "Test Certificate", "uhid": uhid, "age": age, "gender": "female"},
        "doctor": {"name": "Asha Rao", "qualification": "MBBS", "specialization": "General Medicine",
                   "registration_number": "KMC-27001", "registration_council": "Karnataka Medical Council"},
    }
    response = _call(tenant, lambda s: api.certificate_pdf(cert["id"], session=s, current_user=doctor))
    text = _pdf_text(response.body)
    for expected in (cert["certificate_number"], "Medical certificate (sick leave)", "Test Certificate",
                     "Acute viral fever", "Dr. Asha Rao", "Reg. No. KMC-27001 (Karnataka Medical Council)"):
        assert expected in text
    assert "CANCELLED" not in text


def test_template_wording_is_used_and_kept_after_the_template_changes(tenant):
    doctor_id, doctor = _doctor(tenant)
    admin = _user(tenant, "hospital_admin")
    visit_id, _, uhid = _visit(tenant, doctor_id)
    with pytest.raises(HTTPException) as exc:            # only the kind's own placeholders
        _call(tenant, lambda s: api.create_template(CertificateTemplateCreate(
            kind="fitness", name="Fitness", body="Fit from {from_date}; leave until {procedure}."),
            session=s, current_user=admin))
    assert exc.value.status_code == 422 and "{procedure}" in exc.value.detail
    with pytest.raises(HTTPException):
        _call(tenant, lambda s: api.create_template(CertificateTemplateCreate(
            kind="fitness", name="Fitness", body="Fit from {from_date!r} for {patient_name.__class__}"),
            session=s, current_user=admin))
    template = _call(tenant, lambda s: api.create_template(CertificateTemplateCreate(
        kind="fitness", name="Fitness to join duty", body="{patient_name} (UHID {uhid}) is fit to join duty on "
        "{from_date}. {{Office copy}}"), session=s, current_user=admin))
    fit_from = _today() + timedelta(days=1)
    cert = _call(tenant, lambda s: api.issue_certificate(CertificateCreate(
        visit_id=visit_id, kind="fitness", from_date=fit_from, template_id=template.id), session=s, current_user=doctor))
    expected = f"Test Certificate (UHID {uhid}) is fit to join duty on {svc.fmt_date(fit_from)}. {{Office copy}}"
    assert cert["body"] == expected and cert["template_id"] == template.id

    _call(tenant, lambda s: api.update_template(template.id, CertificateTemplateUpdate(
        body="Changed wording for {patient_name} from {from_date}.", is_active=False), session=s, current_user=admin))
    [row] = _run(_fetch(tenant, "SELECT body FROM medical_certificates WHERE id = :c", c=cert["id"]))
    assert row["body"] == expected
    with pytest.raises(HTTPException) as exc:            # inactive or other-kind templates can't be used
        _call(tenant, lambda s: api.issue_certificate(CertificateCreate(
            visit_id=visit_id, kind="fitness", from_date=fit_from, template_id=template.id),
            session=s, current_user=doctor))
    assert exc.value.status_code == 422
    listed = _call(tenant, lambda s: api.list_templates(kind="fitness", session=s, current_user=doctor))
    assert template.id not in [t.id for t in listed]


def test_general_certificate_is_addressed_to_whom_it_may_concern(tenant):
    doctor_id, doctor = _doctor(tenant)
    visit_id, _, _ = _visit(tenant, doctor_id)
    cert = _call(tenant, lambda s: api.issue_certificate(CertificateCreate(
        visit_id=visit_id, kind="general", remarks="Attended for a dressing change."), session=s, current_user=doctor))
    text = _pdf_text(_call(tenant, lambda s: api.certificate_pdf(cert["id"], session=s, current_user=doctor)).body)
    assert "To whom it may concern" in text and "Attended for a dressing change." in text
    assert "Diagnosis" not in text                       # optional: printed only when given


def test_cancelled_certificate_is_kept_listed_and_marked_on_the_pdf(tenant):
    doctor_id, doctor = _doctor(tenant)
    _, other = _doctor(tenant, "Not Issuer")
    visit_id, patient_id, _ = _visit(tenant, doctor_id)
    cert = _call(tenant, lambda s: api.issue_certificate(_sick_leave(visit_id), session=s, current_user=doctor))
    first = _call(tenant, lambda s: api.certificate_pdf(cert["id"], session=s, current_user=doctor)).body

    with pytest.raises(HTTPException) as exc:
        _call(tenant, lambda s: api.cancel_certificate(cert["id"], CancelRequest(reason="Wrong dates"),
                                                       session=s, current_user=other))
    assert exc.value.status_code == 403
    cancelled = _call(tenant, lambda s: api.cancel_certificate(cert["id"], CancelRequest(reason="Wrong dates entered"),
                                                               session=s, current_user=doctor))
    assert cancelled["status"] == "CANCELLED" and cancelled["cancel_reason"] == "Wrong dates entered"
    with pytest.raises(HTTPException) as exc:
        _call(tenant, lambda s: api.cancel_certificate(cert["id"], CancelRequest(reason="Again"),
                                                       session=s, current_user=doctor))
    assert exc.value.status_code == 409

    listed = _call(tenant, lambda s: api.patient_certificates(patient_id, session=s, current_user=doctor))
    assert [(c["id"], c["status"]) for c in listed["certificates"]] == [(cert["id"], "CANCELLED")]
    text = _pdf_text(_call(tenant, lambda s: api.certificate_pdf(cert["id"], session=s, current_user=doctor)).body)
    assert "CANCELLED" in text and "Wrong dates entered" in text
    assert "CANCELLED" not in _pdf_text(first)
    versions = _run(_fetch(tenant, "SELECT version, is_current FROM document_versions WHERE parent_id = :c"
                                   " ORDER BY version", c=cert["id"]))
    assert [(v["version"], v["is_current"]) for v in versions] == [(1, False), (2, True)]
    audit = _run(_fetch(tenant, "SELECT action FROM audit_logs WHERE resource_id = :c ORDER BY timestamp",
                        c=str(cert["id"])))
    assert [a["action"] for a in audit] == ["ISSUE", "CANCEL"]


# ── consent forms ─────────────────────────────────────────────────────────────

def test_consent_form_signed_on_screen_by_a_guardian(tenant):
    doctor_id, doctor = _doctor(tenant, "Ravi Kumar")
    visit_id, patient_id, _ = _visit(tenant, doctor_id)
    nurse = _user(tenant, "nurse")
    form = _call(tenant, lambda s: api.create_consent_form(ConsentFormCreate(
        visit_id=visit_id, procedure_name="Incision and drainage"), session=s, current_user=doctor))
    assert form["status"] == "PENDING_SIGNATURE" and "Incision and drainage" in form["body"]
    blank = _pdf_text(_call(tenant, lambda s: api.consent_form_pdf(form["id"], session=s, current_user=nurse)).body)
    assert "Signature of patient or guardian" in blank and "Dr. Ravi Kumar" in blank

    with pytest.raises(HTTPException) as exc:            # not a PNG
        _call(tenant, lambda s: api.sign_consent_form(form["id"], ConsentSignature(
            signer_name="Lakshmi", signer_relation="mother",
            signature_png=base64.b64encode(b"GIF89a" + b"\0" * 40).decode()), session=s, current_user=nurse))
    assert exc.value.status_code == 422
    png = _png()
    signed = _call(tenant, lambda s: api.sign_consent_form(form["id"], ConsentSignature(
        signer_name="Lakshmi", signer_relation="Mother", witness_name="Staff Nurse Anu",
        signature_png="data:image/png;base64," + base64.b64encode(png).decode()), session=s, current_user=nurse))
    assert (signed["status"], signed["signed_via"], signed["signer_relation"]) == ("SIGNED", "signature", "mother")
    with pytest.raises(HTTPException) as exc:            # signed once
        _call(tenant, lambda s: api.sign_consent_form(form["id"], ConsentSignature(
            signer_name="Someone", signature_png=base64.b64encode(png).decode()), session=s, current_user=nurse))
    assert exc.value.status_code == 409

    pdf = _call(tenant, lambda s: api.consent_form_pdf(form["id"], session=s, current_user=doctor)).body
    text = _pdf_text(pdf)
    assert "Signed by: Lakshmi (mother of the patient)" in text and "Witness: Staff Nurse Anu" in text
    assert b"/Subtype /Image" in pdf
    stored = _call(tenant, lambda s: api.consent_signed_file(form["id"], session=s, current_user=doctor))
    assert stored.body == png and stored.media_type == "image/png"


def test_consent_form_signed_on_paper_and_withdrawn(tenant):
    from starlette.datastructures import UploadFile

    doctor_id, doctor = _doctor(tenant)
    visit_id, patient_id, _ = _visit(tenant, doctor_id)
    desk = _user(tenant, "receptionist")
    form = _call(tenant, lambda s: api.create_consent_form(ConsentFormCreate(
        visit_id=visit_id, procedure_name="Excision of lipoma"), session=s, current_user=doctor))

    def upload(data):
        return UploadFile(file=io.BytesIO(data), filename="scan.pdf")

    with pytest.raises(HTTPException) as exc:
        _call(tenant, lambda s: api.upload_signed_consent(form["id"], file=upload(b"plain text"), signer_name="Test",
                                                          signer_relation="self", witness_name=None,
                                                          session=s, current_user=desk))
    assert exc.value.status_code == 422
    scan = b"%PDF-1.4\n% scanned consent\n%%EOF\n"
    signed = _call(tenant, lambda s: api.upload_signed_consent(
        form["id"], file=upload(scan), signer_name="Test Certificate", signer_relation="self", witness_name=None,
        session=s, current_user=desk))
    assert (signed["status"], signed["signed_via"]) == ("SIGNED", "scan")
    text = _pdf_text(_call(tenant, lambda s: api.consent_form_pdf(form["id"], session=s, current_user=doctor)).body)
    assert "Signed on paper" in text and "Signed by: Test Certificate" in text
    stored = _call(tenant, lambda s: api.consent_signed_file(form["id"], session=s, current_user=desk))
    assert stored.body == scan and stored.media_type == "application/pdf"

    withdrawn = _call(tenant, lambda s: api.cancel_consent_form(form["id"], CancelRequest(
        reason="Patient withdrew consent"), session=s, current_user=doctor))
    assert withdrawn["status"] == "CANCELLED"
    listed = _call(tenant, lambda s: api.visit_certificates(visit_id, session=s, current_user=desk))
    assert [(f["id"], f["status"]) for f in listed["consent_forms"]] == [(form["id"], "CANCELLED")]
    text = _pdf_text(_call(tenant, lambda s: api.consent_form_pdf(form["id"], session=s, current_user=doctor)).body)
    assert "CANCELLED" in text and "Patient withdrew consent" in text


def test_tampered_signed_file_is_refused(tenant):
    doctor_id, doctor = _doctor(tenant)
    visit_id, _, _ = _visit(tenant, doctor_id)
    form = _call(tenant, lambda s: api.create_consent_form(ConsentFormCreate(
        visit_id=visit_id, procedure_name="Joint aspiration"), session=s, current_user=doctor))
    _call(tenant, lambda s: api.sign_consent_form(form["id"], ConsentSignature(
        signer_name="Test Certificate", signature_png=base64.b64encode(_png()).decode()),
        session=s, current_user=doctor))
    [row] = _run(_fetch(tenant, "SELECT signed_file_key FROM consent_forms WHERE id = :f", f=form["id"]))
    path = svc.consent_file_storage._path(row["signed_file_key"])
    path.write_bytes(path.read_bytes() + b"x")
    with pytest.raises(HTTPException) as exc:
        _call(tenant, lambda s: api.consent_signed_file(form["id"], session=s, current_user=doctor))
    assert exc.value.status_code == 503


# ── migration ─────────────────────────────────────────────────────────────────

def test_migration_is_reversible():
    schema = f"a27m_{uuid.uuid4().hex[:8]}"
    _run(_register(schema))
    try:
        run_tenant_migrations_sync(schema)
        tables = ("SELECT count(*) AS n FROM information_schema.tables WHERE table_schema = :s"
                  " AND table_name IN ('certificate_templates', 'medical_certificates', 'consent_forms')")
        seqs = "SELECT to_regclass('medical_certificate_number_seq') IS NOT NULL AS t"
        assert _run(_fetch(schema, tables, s=schema)) == [{"n": 3}]
        _alembic(schema, "downgrade", "0119")
        assert _run(_fetch(schema, tables, s=schema)) == [{"n": 0}]
        assert _run(_fetch(schema, seqs)) == [{"t": False}]
        _alembic(schema, "upgrade", "head")
        assert _run(_fetch(schema, tables, s=schema)) == [{"n": 3}]
    finally:
        _run(_drop(schema))
