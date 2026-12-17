"""Prescription PDF rendering — presentation only, no persistence/versioning here.

Persistence/versioning is handled generically by `app.services.document_service`.
"""
import io
from datetime import timezone


def registration_line(number: str | None, council: str | None) -> str | None:
    """A-46: "Reg. No. KMC-12345 (Karnataka Medical Council)", or None when no number is recorded."""
    if not number:
        return None
    return f"Reg. No. {number} ({council})" if council else f"Reg. No. {number}"


def canonical_prescription_snapshot(prescription: dict) -> dict:
    """Return a stable prescription snapshot suitable for checksum and versioning.

    Built entirely from immutable clinical facts captured at finalize time
    (never re-derived from current/mutable medicine-master rows later).
    """
    snapshot = {
        "prescription": {
            "id": str(prescription["id"]),
            "visit_id": str(prescription["visit_id"]),
            "uhid": prescription.get("uhid"),
            "status": prescription.get("status"),
            "instructions": prescription.get("instructions"),
            "medicines": prescription.get("medicines") or [],
            "created_at": prescription["created_at"].astimezone(timezone.utc).isoformat()
            if prescription.get("created_at")
            else None,
        },
        "patient": {
            "id": str(prescription["patient_id"]) if prescription.get("patient_id") else None,
            "name": prescription.get("patient_name"),
        },
        "doctor": {
            "id": str(prescription["doctor_id"]) if prescription.get("doctor_id") else None,
            "name": prescription.get("doctor_name"),
        },
    }
    # A-46: the doctor's registration. Only in snapshots taken from A-46 on, so earlier snapshots keep their
    # checksum.
    if "doctor_registration_number" in prescription or "doctor_registration_council" in prescription:
        snapshot["doctor"]["registration_number"] = prescription.get("doctor_registration_number")
        snapshot["doctor"]["registration_council"] = prescription.get("doctor_registration_council")
    # A-17: consultation content (diagnosis, history, vitals, allergies, lab tests, follow-up). Only present in
    # snapshots taken from A-17 on, so earlier snapshots keep their checksum.
    if prescription.get("clinical") is not None:
        snapshot["clinical"] = prescription["clinical"]
    # A-51: the patient's-language wording captured at completion. Only present when the patient reads the
    # hospital's second language, so English snapshots keep their checksum. The PDF does not print it yet
    # (decision 17 Dec: English-only PDF on the current reportlab; Kannada needs text shaping).
    if prescription.get("translation"):
        snapshot["translation"] = prescription["translation"]
    return snapshot


def _fmt_vitals(vitals: dict) -> str:
    parts = []
    if vitals.get("bp_systolic") and vitals.get("bp_diastolic"):
        parts.append(f"BP {vitals['bp_systolic']}/{vitals['bp_diastolic']} mmHg")
    for key, label, unit in (("pulse", "Pulse", "/min"), ("temperature", "Temp", " °C"),
                             ("respiratory_rate", "RR", "/min"), ("spo2", "SpO2", "%"), ("weight", "Wt", " kg"),
                             ("height", "Ht", " cm"), ("bmi", "BMI", ""), ("blood_glucose", "Glucose", " mg/dL"),
                             ("pain_score", "Pain", "/10")):
        if vitals.get(key) is not None:
            parts.append(f"{label} {vitals[key]}{unit}")
    return ", ".join(parts)


def _clinical_story(clinical: dict, styles, Paragraph, Spacer) -> list:
    from xml.sax.saxutils import escape

    story = []

    def line(label: str, value) -> None:
        if value:
            story.append(Paragraph(f"<b>{escape(label)}:</b> {escape(str(value))}", styles["Normal"]))

    vitals = _fmt_vitals(clinical.get("vitals") or {})
    line("Vitals", vitals)
    allergies = clinical.get("allergies") or []
    if allergies:
        line("Allergies", "; ".join(
            a["allergen"] + (f" ({a['reaction']})" if a.get("reaction") else "")
            + (f" [{a['severity']}]" if a.get("severity") and a["severity"] != "unknown" else "")
            for a in allergies))
    elif clinical.get("known_no_allergies"):
        line("Allergies", "No known allergies")
    line("Chief complaint", clinical.get("chief_complaint"))
    line("History", clinical.get("history"))
    line("Examination", clinical.get("examination"))
    if not clinical.get("diagnosis_hidden"):
        def _codes(items) -> str:
            return "; ".join(" ".join(p for p in (d.get("code"), d.get("description")) if p) for d in items or [])
        # A-47: the final diagnosis; the provisional one is printed only while no final diagnosis is recorded
        line("Diagnosis", _codes(clinical.get("diagnosis")))
        if not clinical.get("diagnosis"):
            line("Provisional diagnosis", _codes(clinical.get("provisional_diagnosis")))
    if story:
        story.append(Spacer(1, 10))
    return story


def _clinical_footer(clinical: dict, styles, Paragraph, Spacer) -> list:
    from xml.sax.saxutils import escape

    story = []
    if clinical.get("advice"):   # A-47
        story.append(Paragraph(f"<b>Advice:</b> {escape(clinical['advice'])}", styles["Normal"]))
    if clinical.get("lab_tests"):
        story.append(Paragraph("<b>Lab tests ordered:</b> " + escape(", ".join(clinical["lab_tests"])),
                               styles["Normal"]))
    if clinical.get("follow_up_date"):
        story.append(Paragraph(f"<b>Follow-up date:</b> {escape(clinical['follow_up_date'])}", styles["Normal"]))
    if story:
        story.insert(0, Spacer(1, 10))
    return story


def build_prescription_pdf(snapshot: dict) -> bytes:
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    rx = snapshot["prescription"]
    patient = snapshot["patient"]
    doctor = snapshot["doctor"]
    buf = io.BytesIO()
    doc = SimpleDocTemplate(
        buf,
        pagesize=A4,
        leftMargin=16 * mm,
        rightMargin=16 * mm,
        topMargin=16 * mm,
        bottomMargin=16 * mm,
    )
    styles = getSampleStyleSheet()
    story = []

    story.append(Paragraph("Prescription", styles["Title"]))
    story.append(Spacer(1, 8))
    story.append(Paragraph(f"Prescription ID: {rx['id']}", styles["Normal"]))
    story.append(Paragraph(f"Visit ID: {rx['visit_id']}", styles["Normal"]))
    story.append(Paragraph(f"UHID: {rx.get('uhid') or '-'}", styles["Normal"]))
    story.append(Paragraph(f"Patient: {patient.get('name') or '-'}", styles["Normal"]))
    story.append(Paragraph(f"Doctor: {doctor.get('name') or '-'}", styles["Normal"]))
    registration = registration_line(doctor.get("registration_number"), doctor.get("registration_council"))
    if registration:
        story.append(Paragraph(registration, styles["Normal"]))
    story.append(Paragraph(f"Status: {rx.get('status')}", styles["Normal"]))
    story.append(Spacer(1, 10))
    clinical = snapshot.get("clinical") or {}
    story.extend(_clinical_story(clinical, styles, Paragraph, Spacer))

    rows = [["Medicine", "Dose", "Frequency", "Duration"]]
    for m in rx.get("medicines") or []:
        rows.append(
            [
                str(m.get("medicine") or m.get("name_snapshot") or ""),
                str(m.get("dose") or "-"),
                str(m.get("frequency") or "-"),
                str(m.get("duration") or "-"),
            ]
        )

    table = Table(rows, colWidths=[70 * mm, 35 * mm, 35 * mm, 30 * mm])
    table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1f2937")),
                ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                ("GRID", (0, 0), (-1, -1), 0.25, colors.HexColor("#d1d5db")),
            ]
        )
    )
    story.append(table)

    if rx.get("instructions"):
        story.append(Spacer(1, 10))
        story.append(Paragraph(f"Instructions: {rx['instructions']}", styles["Normal"]))
    story.extend(_clinical_footer(clinical, styles, Paragraph, Spacer))

    doc.build(story)
    return buf.getvalue()
