"""HMS-R050: how the lab report and the sample label look. Nothing is read or stored here."""
from __future__ import annotations

import io
from datetime import datetime
from typing import Optional
from xml.sax.saxutils import escape

_PLAIN = str.maketrans({"≤": "<=", "≥": ">=", "μ": "µ", "–": "-", "—": "-"})     # not in the PDF's standard fonts
LABEL_MM = (50, 25)


def _text(value) -> str:
    return escape(str(value).translate(_PLAIN))


def _when(value: Optional[str]) -> str:
    return datetime.fromisoformat(value).strftime("%d %b %Y, %I:%M %p") if value else "-"


def flag_text(flag: Optional[dict]) -> str:
    if not flag or flag.get("level") == "unchecked":
        return ""
    side = {"low": "LOW", "high": "HIGH"}.get(flag.get("direction") or "", "")
    return f"CRITICAL {side}".strip() if flag["level"] == "critical" else side


def build_lab_report_pdf(snapshot: dict, logo: Optional[bytes] = None) -> bytes:
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.platypus import Image, KeepTogether, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    styles = getSampleStyleSheet()
    normal = styles["Normal"]
    small = ParagraphStyle("Small", parent=normal, fontSize=8, leading=10, textColor=colors.HexColor("#444444"))
    strong = ParagraphStyle("Strong", parent=normal, fontName="Helvetica-Bold")
    report, patient = snapshot["report"], snapshot["patient"]
    title = "Corrected laboratory report" if report.get("correction") else "Laboratory report"

    def line(label: str, value) -> Paragraph:
        return Paragraph(f"<b>{label}:</b> {_text(value or '-')}", normal)

    story: list = []
    head = [Paragraph(_text(snapshot.get("hospital") or ""), styles["Heading2"])]
    if snapshot.get("phone"):
        head.append(Paragraph(_text(f"Phone {snapshot['phone']}"), small))
    if logo:
        story.append(Table([[Image(io.BytesIO(logo), width=40 * mm, height=16 * mm, kind="proportional", hAlign="LEFT"), head]],
                           colWidths=[45 * mm, 133 * mm], style=TableStyle([("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                                                                            ("LEFTPADDING", (0, 0), (-1, -1), 0)])))
    else:
        story += head
    story.append(Paragraph(title, styles["Title"]))
    age_sex = ", ".join(p for p in (patient.get("age"), (patient.get("gender") or "").capitalize()) if p)
    left = [line("Patient", patient.get("name")), line("UHID", patient.get("uhid")), line("Age, sex", age_sex),
            line("Ordered by", snapshot.get("doctor"))]
    right = [line("Sample", report.get("sample")), line("Ordered", _when(report.get("ordered_at"))),
             line("Sample taken", _when(report.get("collected_at"))), line("Verified", _when(report.get("verified_at")))]
    story.append(Table([[left, right]], colWidths=[89 * mm, 89 * mm],
                       style=TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("BOX", (0, 0), (-1, -1), 0.5, colors.grey)])))
    story.append(Spacer(1, 8))

    correction = report.get("correction")
    if correction:
        story.append(Paragraph(_text(f"Version {report['revision']}, corrected on {_when(correction['at'])}. It replaces the earlier "
                                     f"report. Reason: {correction['reason']}"), strong))
        story.append(Spacer(1, 8))

    rows = [[Paragraph(f"<b>{h}</b>", normal) for h in ("Test", "Result", "Unit", "Usual range", "Mark")]]
    marks = []
    for number, test in enumerate(snapshot["tests"], start=1):
        mark = flag_text(test.get("flag"))
        value = Paragraph(_text(test["value"]) if test.get("value") not in (None, "") else "Not reported",
                          strong if mark else normal)
        name = [Paragraph(_text(test["name"]), normal)]
        if test.get("earlier") not in (None, "", test.get("value")):
            name.append(Paragraph(_text(f"Earlier report: {test['earlier']}"), small))
        rows.append([name, value, Paragraph(_text(test.get("unit") or ""), normal),
                     Paragraph(_text(test.get("reference_range") or ""), normal), Paragraph(mark, strong)])
        if mark:
            marks.append(("BACKGROUND", (0, number), (-1, number), colors.HexColor("#f3f3f3")))
    story.append(Table(rows, colWidths=[62 * mm, 34 * mm, 24 * mm, 32 * mm, 26 * mm], repeatRows=1, style=TableStyle([
        ("GRID", (0, 0), (-1, -1), 0.4, colors.grey), ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#e6e6e6")),
        ("VALIGN", (0, 0), (-1, -1), "TOP"), *marks])))
    if report.get("notes"):
        story += [Spacer(1, 8), Paragraph(f"<b>Notes:</b> {_text(report['notes'])}".replace("\n", "<br/>"), normal)]
    story.append(KeepTogether([
        Spacer(1, 16), line("Tested by", report.get("reported_by")), line("Verified by", report.get("verified_by")), Spacer(1, 6),
        Paragraph("Verified electronically in the hospital's system. Please discuss the results with your doctor.", small)]))

    def footer(canvas, doc) -> None:
        canvas.saveState()
        canvas.setFont("Helvetica", 8)
        canvas.drawString(16 * mm, 9 * mm, f"UHID {patient.get('uhid') or '-'}   Sample {report.get('sample') or '-'}   Version {report['revision']}")
        canvas.drawRightString(194 * mm, 9 * mm, f"Page {doc.page}")
        canvas.restoreState()

    out = io.BytesIO()
    SimpleDocTemplate(out, pagesize=A4, leftMargin=16 * mm, rightMargin=16 * mm, topMargin=14 * mm, bottomMargin=16 * mm,
                      title=title).build(story, onFirstPage=footer, onLaterPages=footer)
    return out.getvalue()


def build_sample_label_pdf(label: dict, copies: int = 1) -> bytes:
    """Labels of 50 by 25 mm, one to a page, for a label printer. The bars hold the sample number only."""
    from reportlab.graphics.barcode import code128
    from reportlab.lib.units import mm
    from reportlab.pdfbase.pdfmetrics import stringWidth
    from reportlab.pdfgen.canvas import Canvas

    width, height = (side * mm for side in LABEL_MM)
    room = width - 4 * mm

    def fit(text: str, font: str, size: float) -> str:
        text = text.translate(_PLAIN)
        if stringWidth(text, font, size) <= room:
            return text
        while text and stringWidth(text + "...", font, size) > room:
            text = text[:-1]
        return text + "..."

    out = io.BytesIO()
    canvas = Canvas(out, pagesize=(width, height))
    canvas.setTitle(f"Sample {label['sample']}")
    for _ in range(copies):
        for y, font, size, text in (
            (21.3, "Helvetica-Bold", 8, label["name"]), (18.3, "Helvetica", 7, label["who"]),
            (4.4, "Helvetica-Bold", 7.5, f"{label['sample']}   {_when(label.get('collected_at'))}"), (1.5, "Helvetica", 6.5, label["tests"]),
        ):
            canvas.setFont(font, size)
            canvas.drawString(2 * mm, y * mm, fit(text, font, size))
        bars = code128.Code128(label["sample"], barHeight=9.5 * mm, barWidth=0.33 * mm, quiet=0)
        bars.drawOn(canvas, (width - bars.width) / 2, 7.8 * mm)
        canvas.showPage()
    canvas.save()
    return out.getvalue()
