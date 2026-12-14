"""Medical certificates and procedure consent forms (A-27).

Wording comes from the hospital's templates (``certificate_templates``) or the built-in default for the kind, with
``{placeholders}`` filled at issue time; the filled text is stored on the certificate or form, so a later template
edit never changes what was issued. Numbers come from per-hospital PostgreSQL sequences (unique under concurrency).
PDFs are stored like other clinical documents (write-once, versioned): cancelling changes the snapshot, so the next
download is a new version marked CANCELLED.
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import io
import string
from datetime import date, datetime, timezone
from typing import Any, Optional

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.prescription_pdf_service import registration_line
from app.models.tenant.certificate import CertificateTemplate, ConsentForm, MedicalCertificate
from app.models.tenant.doctor import Doctor
from app.models.tenant.patient import Patient
from app.services.document_storage import LocalFileDocumentStorage

CERTIFICATE_FIELDS = frozenset({"patient_name", "age", "gender", "uhid", "date", "from_date", "to_date", "days",
                                "doctor_name", "diagnosis"})
CONSENT_FIELDS = frozenset({"patient_name", "age", "gender", "uhid", "date", "procedure", "doctor_name"})

DEFAULT_BODIES = {
    "sick_leave": ("This is to certify that {patient_name} ({age}, {gender}), UHID {uhid}, was examined by me on "
                   "{date} and is advised rest from {from_date} to {to_date} ({days}) on medical grounds."),
    "fitness": ("This is to certify that I have examined {patient_name} ({age}, {gender}), UHID {uhid}, on {date} "
                "and find the patient medically fit to resume normal duties from {from_date}."),
    "general": ("This is to certify that {patient_name} ({age}, {gender}), UHID {uhid}, attended this hospital "
                "and was examined by me on {date}."),
    "consent": ("I have been told about the procedure \"{procedure}\" to be performed on {patient_name} "
                "({age}, {gender}), UHID {uhid}, by Dr. {doctor_name} and the team. Its nature, purpose, expected "
                "benefits, risks and possible complications, and the alternatives, including not having it, were "
                "explained to me in a language I understand, and my questions were answered. I give my consent "
                "to the procedure and to the anaesthesia and other steps it may need."),
}

TITLES = {"sick_leave": "Medical certificate (sick leave)", "fitness": "Medical fitness certificate",
          "general": "Medical certificate"}

# Signature pad PNGs and scanned paper forms (consent forms signed on paper).
MAX_SIGNATURE_BYTES = 500 * 1024
MAX_SCAN_BYTES = 5 * 1024 * 1024
_MAGIC = ((b"\x89PNG\r\n\x1a\n", "image/png", "png"), (b"\xff\xd8\xff", "image/jpeg", "jpg"),
          (b"%PDF-", "application/pdf", "pdf"))

consent_file_storage = LocalFileDocumentStorage("consents")


class TemplateError(ValueError):
    """A template body uses a placeholder that isn't available for its kind, or malformed braces."""


class SignedFileError(ValueError):
    """An uploaded signature or scan is not an accepted file."""


def allowed_fields(kind: str) -> frozenset[str]:
    return CONSENT_FIELDS if kind == "consent" else CERTIFICATE_FIELDS


def validate_template(kind: str, body: str) -> None:
    """Only plain ``{name}`` placeholders from the kind's list; ``{{`` and ``}}`` print braces."""
    allowed = allowed_fields(kind)
    try:
        parsed = list(string.Formatter().parse(body))
    except ValueError as exc:
        raise TemplateError("Unbalanced { or } in the template; write {{ or }} for a literal brace") from exc
    for _, field, spec, conversion in parsed:
        if field is None:
            continue
        if field not in allowed or spec or conversion:
            raise TemplateError(f"Unknown placeholder {{{field}}}; use any of: "
                                + ", ".join(f"{{{f}}}" for f in sorted(allowed)))


def fmt_date(value: Optional[date]) -> str:
    return value.strftime("%d %b %Y") if value else ""


def age_on(dob: Optional[date], on: date) -> Optional[int]:
    if dob is None:
        return None
    return on.year - dob.year - ((on.month, on.day) < (dob.month, dob.day))


def patient_fields(patient: Patient, on: date) -> dict[str, str]:
    age = age_on(patient.dob, on)
    return {"patient_name": f"{patient.first_name} {patient.last_name or ''}".strip(),
            "age": f"{age} years" if age is not None else "age not recorded",
            "gender": (patient.gender or "").capitalize() or "gender not recorded",
            "uhid": patient.uhid or ""}


def render_body(kind: str, template_body: Optional[str], values: dict[str, Any]) -> str:
    body = template_body or DEFAULT_BODIES[kind]
    return body.format_map({k: ("" if values.get(k) is None else str(values[k])) for k in allowed_fields(kind)})


def leave_days(from_date: date, to_date: date) -> int:
    return (to_date - from_date).days + 1


async def next_certificate_number(session: AsyncSession) -> str:
    value = await session.scalar(text("SELECT nextval('medical_certificate_number_seq')"))
    return f"MC-{int(value):06d}"


async def next_consent_number(session: AsyncSession) -> str:
    value = await session.scalar(text("SELECT nextval('consent_form_number_seq')"))
    return f"CF-{int(value):06d}"


def _doctor_block(doctor: Optional[Doctor]) -> dict[str, Any]:
    if doctor is None:
        return {"name": None}
    return {"name": doctor.full_name, "qualification": doctor.qualification, "specialization": doctor.specialization,
            "registration_number": doctor.registration_number, "registration_council": doctor.registration_council}


def _patient_block(patient: Optional[Patient], on: date) -> dict[str, Any]:
    if patient is None:
        return {}
    fields = patient_fields(patient, on)
    return {"name": fields["patient_name"], "uhid": patient.uhid, "age": age_on(patient.dob, on),
            "gender": patient.gender}


def _cancel_block(row: MedicalCertificate | ConsentForm) -> Optional[dict[str, Any]]:
    if row.status != "CANCELLED":
        return None
    when = row.cancelled_at or datetime.now(timezone.utc)
    return {"reason": row.cancel_reason, "on": when.astimezone(timezone.utc).date().isoformat()}


async def certificate_snapshot(session: AsyncSession, cert: MedicalCertificate,
                               hospital_name: Optional[str]) -> dict[str, Any]:
    """Everything the certificate PDF shows (no phone numbers or Aadhaar)."""
    patient = await session.get(Patient, cert.patient_id)
    doctor = await session.get(Doctor, cert.doctor_id)
    return {
        "certificate": {"number": cert.certificate_number, "kind": cert.kind, "title": TITLES[cert.kind],
                        "issued_on": cert.issued_on.isoformat(),
                        "from_date": cert.from_date.isoformat() if cert.from_date else None,
                        "to_date": cert.to_date.isoformat() if cert.to_date else None, "days": cert.days,
                        "addressed_to": cert.addressed_to, "body": cert.body, "diagnosis": cert.diagnosis,
                        "remarks": cert.remarks, "status": cert.status},
        "cancelled": _cancel_block(cert),
        "hospital": hospital_name,
        "patient": _patient_block(patient, cert.issued_on),
        "doctor": _doctor_block(doctor),
    }


async def consent_snapshot(session: AsyncSession, form: ConsentForm, hospital_name: Optional[str]) -> dict[str, Any]:
    patient = await session.get(Patient, form.patient_id)
    doctor = await session.get(Doctor, form.doctor_id)
    created = (form.created_at or datetime.now(timezone.utc)).astimezone(timezone.utc).date()
    return {
        "consent": {"number": form.consent_number, "procedure": form.procedure_name, "body": form.body,
                    "status": form.status, "date": created.isoformat()},
        "signed": ({"signer_name": form.signer_name, "signer_relation": form.signer_relation,
                    "witness_name": form.witness_name, "via": form.signed_via,
                    "at": form.signed_at.astimezone(timezone.utc).isoformat() if form.signed_at else None,
                    "file_sha256": form.signed_file_sha256} if form.signed_via else None),
        "cancelled": _cancel_block(form),
        "hospital": hospital_name,
        "patient": _patient_block(patient, created),
        "doctor": _doctor_block(doctor),
    }


# ── signed files ──────────────────────────────────────────────────────────────

def sniff(data: bytes) -> tuple[str, str]:
    for magic, content_type, ext in _MAGIC:
        if data.startswith(magic):
            return content_type, ext
    raise SignedFileError("Upload a PDF, JPEG or PNG file")


def decode_signature(value: str) -> bytes:
    """A PNG from the signature pad, as ``data:image/png;base64,...`` or plain base64."""
    payload = value.split(",", 1)[1] if value.startswith("data:") else value
    try:
        data = base64.b64decode(payload, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise SignedFileError("The signature is not valid base64") from exc
    if len(data) > MAX_SIGNATURE_BYTES:
        raise SignedFileError("The signature image is too large")
    if not data.startswith(_MAGIC[0][0]):
        raise SignedFileError("The signature must be a PNG image")
    _verify_image(data)
    return data


def check_scan(data: bytes) -> tuple[str, str]:
    if not data:
        raise SignedFileError("The file is empty")
    if len(data) > MAX_SCAN_BYTES:
        raise SignedFileError("The scan is larger than 5 MB")
    content_type, ext = sniff(data)
    if content_type != "application/pdf":
        _verify_image(data)
    return content_type, ext


def _verify_image(data: bytes) -> None:
    from PIL import Image, UnidentifiedImageError

    try:
        with Image.open(io.BytesIO(data)) as img:
            img.verify()
    except (UnidentifiedImageError, OSError, SyntaxError, ValueError) as exc:
        raise SignedFileError("The image could not be read") from exc


def store_signed_file(form_id: Any, data: bytes, ext: str) -> tuple[str, str]:
    """Write once under a content-addressed key; returns ``(key, sha256)``."""
    digest = hashlib.sha256(data).hexdigest()
    key = f"{form_id}/{digest}.{ext}"
    consent_file_storage.write(key, data)
    return key, digest


def read_signed_file(form: ConsentForm) -> bytes:
    data = consent_file_storage.read(form.signed_file_key)
    if hashlib.sha256(data).hexdigest() != form.signed_file_sha256:
        raise OSError("Stored consent file does not match its checksum")
    return data


# ── PDFs ──────────────────────────────────────────────────────────────────────

def _styles():
    from reportlab.lib import colors
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet

    styles = getSampleStyleSheet()
    styles.add(ParagraphStyle("Cancelled", parent=styles["Heading1"], textColor=colors.red, alignment=1))
    styles.add(ParagraphStyle("Body", parent=styles["Normal"], fontSize=11, leading=16))
    return styles


def _doc(buf):
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.units import mm
    from reportlab.platypus import SimpleDocTemplate

    return SimpleDocTemplate(buf, pagesize=A4, leftMargin=20 * mm, rightMargin=20 * mm, topMargin=16 * mm,
                             bottomMargin=16 * mm)


def _header(story: list, styles, snapshot: dict, title: str, number_label: str, number: str, on: str) -> None:
    from xml.sax.saxutils import escape

    from reportlab.platypus import Paragraph, Spacer

    if snapshot.get("cancelled"):
        c = snapshot["cancelled"]
        story.append(Paragraph("CANCELLED", styles["Cancelled"]))
        story.append(Paragraph(escape(f"Cancelled on {fmt_date(date.fromisoformat(c['on']))}: {c.get('reason') or ''}"),
                               styles["Normal"]))
        story.append(Spacer(1, 6))
    if snapshot.get("hospital"):
        story.append(Paragraph(escape(snapshot["hospital"]), styles["Heading2"]))
    story.append(Paragraph(escape(title), styles["Title"]))
    story.append(Paragraph(escape(f"{number_label} {number}    Date: {fmt_date(date.fromisoformat(on))}"),
                           styles["Normal"]))
    story.append(Spacer(1, 10))


def _doctor_signature(story: list, styles, doctor: dict, label: str) -> None:
    from xml.sax.saxutils import escape

    from reportlab.platypus import Paragraph, Spacer

    story.append(Spacer(1, 28))
    story.append(Paragraph("______________________________", styles["Normal"]))
    name = ", ".join(p for p in (doctor.get("name") and f"Dr. {doctor['name']}", doctor.get("qualification"),
                                 doctor.get("specialization")) if p)
    story.append(Paragraph(escape(f"{label}: {name}"), styles["Normal"]))
    reg = registration_line(doctor.get("registration_number"), doctor.get("registration_council"))  # A-46
    if reg:
        story.append(Paragraph(escape(reg), styles["Normal"]))


def build_certificate_pdf(snapshot: dict) -> bytes:
    from xml.sax.saxutils import escape

    from reportlab.platypus import Paragraph, Spacer

    styles = _styles()
    buf = io.BytesIO()
    cert = snapshot["certificate"]
    story: list = []
    _header(story, styles, snapshot, cert["title"], "Certificate no.", cert["number"], cert["issued_on"])
    addressed = cert.get("addressed_to") or ("To whom it may concern" if cert["kind"] == "general" else None)
    if addressed:
        story.append(Paragraph(escape(addressed), styles["Body"]))
        story.append(Spacer(1, 8))
    story.append(Paragraph(escape(cert["body"]).replace("\n", "<br/>"), styles["Body"]))
    if cert.get("diagnosis"):
        story.append(Spacer(1, 6))
        story.append(Paragraph(f"<b>Diagnosis:</b> {escape(cert['diagnosis'])}", styles["Body"]))
    if cert.get("remarks"):
        story.append(Spacer(1, 6))
        story.append(Paragraph(f"<b>Remarks:</b> {escape(cert['remarks'])}".replace("\n", "<br/>"), styles["Body"]))
    _doctor_signature(story, styles, snapshot["doctor"], "Examining doctor")
    _doc(buf).build(story)
    return buf.getvalue()


def build_consent_pdf(snapshot: dict, signature_png: Optional[bytes] = None) -> bytes:
    from xml.sax.saxutils import escape

    from reportlab.lib.units import mm
    from reportlab.platypus import Image, Paragraph, Spacer

    styles = _styles()
    buf = io.BytesIO()
    form = snapshot["consent"]
    story: list = []
    _header(story, styles, snapshot, "Consent for procedure", "Consent no.", form["number"], form["date"])
    story.append(Paragraph(f"<b>Procedure:</b> {escape(form['procedure'])}", styles["Body"]))
    story.append(Spacer(1, 8))
    story.append(Paragraph(escape(form["body"]).replace("\n", "<br/>"), styles["Body"]))
    story.append(Spacer(1, 16))
    signed = snapshot.get("signed")
    relation = (signed or {}).get("signer_relation")
    if signed and signed["via"] == "signature" and signature_png:
        story.append(Image(io.BytesIO(signature_png), width=60 * mm, height=22 * mm, kind="proportional"))
    elif signed and signed["via"] == "scan":
        story.append(Paragraph("Signed on paper. The scanned signed form is kept with this record.", styles["Body"]))
    else:
        story.append(Spacer(1, 20))
        story.append(Paragraph("______________________________", styles["Normal"]))
    if signed:
        who = signed["signer_name"] + ("" if relation == "self" else f" ({relation} of the patient)")
        story.append(Paragraph(escape(f"Signed by: {who}"), styles["Normal"]))
        if signed.get("at"):
            story.append(Paragraph(escape(f"Signed on: {fmt_date(datetime.fromisoformat(signed['at']).date())}"),
                                   styles["Normal"]))
        if signed.get("witness_name"):
            story.append(Paragraph(escape(f"Witness: {signed['witness_name']}"), styles["Normal"]))
    else:
        for line in ("Signature of patient or guardian", "Name:", "Relation to patient (if guardian):", "Date:",
                     "Witness name and signature:"):
            story.append(Paragraph(escape(line), styles["Normal"]))
            story.append(Spacer(1, 6))
    _doctor_signature(story, styles, snapshot["doctor"], "Doctor")
    _doc(buf).build(story)
    return buf.getvalue()
