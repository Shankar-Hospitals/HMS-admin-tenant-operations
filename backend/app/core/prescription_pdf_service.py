"""Prescription PDF rendering — presentation only, no persistence/versioning here.

Persistence/versioning is handled generically by `app.services.document_service`.
"""
import io
from datetime import timezone
from pathlib import Path
from xml.sax.saxutils import escape

FONT_DIR = Path(__file__).resolve().parent.parent / "assets" / "fonts"


def _language_font(language: str) -> str | None:
    """A-51: register (once) and return the font for ``language``; None when it is not available."""
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont

    from app.services.translations import SUPPORTED_LANGUAGES

    entry = SUPPORTED_LANGUAGES.get(language)
    if entry is None:
        return None
    name = f"HMS-{language}"
    if name not in pdfmetrics.getRegisteredFontNames():
        path = FONT_DIR / entry[2]
        if not path.exists():
            return None
        pdfmetrics.registerFont(TTFont(name, str(path)))
    return name


def mixed_script_markup(text: str, font: str, fallback: str = "Helvetica") -> str:
    """A-51: paragraph markup for ``text`` in the language font, with characters that font lacks (Latin
    letters in an untranslated medicine name, punctuation) switched to ``fallback``."""
    from reportlab.pdfbase import pdfmetrics

    covered = pdfmetrics.getFont(font).face.charToGlyph
    runs: list[tuple[bool, str]] = []
    for ch in text:
        own = ord(ch) in covered or ch.isspace()
        if runs and runs[-1][0] == own:
            runs[-1] = (own, runs[-1][1] + ch)
        else:
            runs.append((own, ch))
    return "".join(escape(chunk) if own else f'<font name="{fallback}">{escape(chunk)}</font>'
                   for own, chunk in runs)


def translated_line(english_name: str, entry: dict) -> str | None:
    """A-51: one medicine's instructions in the second language, or None when nothing is translated."""
    parts = [entry.get(k) for k in ("frequency", "timing", "route", "duration") if entry.get(k)]
    if not parts:
        return None
    return f"{entry.get('medicine') or english_name}: " + " · ".join(parts)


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
    # A-51: instructions in the patient's language. Only when the patient reads the hospital's second language,
    # so English snapshots keep their checksum.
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

    # A-51: a second-language line under each medicine when the snapshot carries a translation.
    translation = snapshot.get("translation") or {}
    font = _language_font(translation["language"]) if translation.get("language") else None
    local = styles["Normal"].clone("second_language", fontName=font, fontSize=10, leading=14, shaping=1) if font else None
    translated = translation.get("medicines") or []

    rows = [["Medicine", "Dose", "Frequency", "Duration"]]
    spans = []
    for index, m in enumerate(rx.get("medicines") or []):
        name = str(m.get("medicine") or m.get("name_snapshot") or "")
        rows.append([name, str(m.get("dose") or "-"), str(m.get("frequency") or "-"), str(m.get("duration") or "-")])
        line = translated_line(name, translated[index]) if local and index < len(translated) else None
        if line:
            rows.append([Paragraph(mixed_script_markup(line, font), local), "", "", ""])
            spans.append(("SPAN", (0, len(rows) - 1), (-1, len(rows) - 1)))

    table = Table(rows, colWidths=[70 * mm, 35 * mm, 35 * mm, 30 * mm])
    table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1f2937")),
                ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                ("GRID", (0, 0), (-1, -1), 0.25, colors.HexColor("#d1d5db")),
                *spans,
            ]
        )
    )
    if local and translation.get("heading") and spans:
        story.append(Paragraph(mixed_script_markup(translation["heading"], font), local))
    story.append(table)

    if rx.get("instructions"):
        story.append(Spacer(1, 10))
        story.append(Paragraph(f"Instructions: {rx['instructions']}", styles["Normal"]))
    story.extend(_clinical_footer(clinical, styles, Paragraph, Spacer))

    doc.build(story)
    return buf.getvalue()
