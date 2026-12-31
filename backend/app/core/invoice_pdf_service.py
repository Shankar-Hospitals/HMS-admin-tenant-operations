import io
from datetime import timezone
from decimal import Decimal
from xml.sax.saxutils import escape

"""Invoice PDF rendering — presentation only, no persistence/versioning here.

Persistence/versioning is handled generically by `app.services.document_service`.
"""


def _money(value) -> str:
    return str(Decimal(str(value if value is not None else 0)).quantize(Decimal("0.01")))


def _line_snapshot(line) -> dict:
    get = (lambda k: line.get(k)) if isinstance(line, dict) else (lambda k: getattr(line, k, None))
    details = get("details") or {}
    # HMS-R014: only on pharmacy lines that have them, so bills made before this keep their stored document.
    batch = {key: str(details[key]) for key in ("batch", "expiry", "mfr") if details.get(key)}
    return {
        **({"batch": batch} if batch else {}),
        **({"service_code": str(details["service_code"])} if details.get("service_code") else {}),      # HMS-R043
        "line_no": get("line_no"),
        "description": get("description"),
        "hsn_sac": get("hsn_sac"),
        "qty": format(Decimal(str(get("qty") or 0)).normalize(), "f"),
        "rate": _money(get("rate")),
        "discount": _money(get("discount")),
        "taxable_value": _money(get("taxable_value")),
        "gst_rate": _money(get("gst_rate")),
        "cgst": _money(get("cgst")),
        "sgst": _money(get("sgst")),
        "igst": _money(get("igst")),
        "total": _money(get("total")),
    }


def _description(line: dict) -> str:
    batch = line.get("batch") or {}
    parts = [f"Code {line['service_code']}"] if line.get("service_code") else []
    parts += [f"{label} {batch[key]}" for key, label in (("batch", "Batch"), ("expiry", "Exp"), ("mfr", "Mfr")) if batch.get(key)]
    return escape(str(line["description"] or "")) + (f"<br/>{escape(', '.join(parts))}" if parts else "")


def _gst_summary(lines: list[dict]) -> list[dict]:
    rows: dict[str, dict] = {}
    for li in lines:
        row = rows.setdefault(li["gst_rate"], {"gst_rate": li["gst_rate"], "taxable_value": Decimal("0"),
                                               "cgst": Decimal("0"), "sgst": Decimal("0"), "igst": Decimal("0")})
        for key in ("taxable_value", "cgst", "sgst", "igst"):
            row[key] += Decimal(li[key])
    return [{k: (v if k == "gst_rate" else _money(v)) for k, v in rows[r].items()}
            for r in sorted(rows, key=Decimal)]


def canonical_invoice_snapshot(invoice: dict) -> dict:
    """Return a stable invoice snapshot suitable for checksum and versioning.

    A-14: ``lines`` (from ``invoice_lines``) carry the GST breakup as decimal strings, with a per-rate summary.
    """
    lines = [_line_snapshot(li) for li in (invoice.get("lines") or [])]
    return {
        "lines": lines,
        "gst_summary": _gst_summary(lines),
        "invoice": {
            "id": str(invoice["id"]),
            "visit_id": str(invoice["visit_id"]),
            "uhid": invoice.get("uhid"),
            "line_items": invoice.get("line_items") or [],
            "subtotal": float(invoice.get("subtotal") or 0),
            "discount": float(invoice.get("discount") or 0),
            "tax": float(invoice.get("tax") or 0),
            "total": float(invoice.get("total") or 0),
            "paid_amount": float(invoice.get("paid_amount") or 0),
            "status": invoice.get("status"),
            "payment_method": invoice.get("payment_method"),
            "receipt_number": invoice.get("receipt_number"),
            "source": invoice.get("source"),
            "pharmacy_queue_id": str(invoice["pharmacy_queue_id"]) if invoice.get("pharmacy_queue_id") else None,
            "pharmacy_dispense_id": str(invoice["pharmacy_dispense_id"]) if invoice.get("pharmacy_dispense_id") else None,
            "created_at": invoice["created_at"].astimezone(timezone.utc).isoformat() if invoice.get("created_at") else None,
            "paid_at": invoice["paid_at"].astimezone(timezone.utc).isoformat() if invoice.get("paid_at") else None,
        },
        "patient": {
            "id": str(invoice["patient_id"]) if invoice.get("patient_id") else None,
            "name": invoice.get("patient_name"),
            "phone": invoice.get("patient_phone"),
        },
        "visit": {
            "doctor_id": str(invoice["doctor_id"]) if invoice.get("doctor_id") else None,
            "department_id": str(invoice["department_id"]) if invoice.get("department_id") else None,
        },
    }


def build_invoice_pdf(snapshot: dict) -> bytes:
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    invoice = snapshot["invoice"]
    patient = snapshot["patient"]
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

    story.append(Paragraph("Invoice Receipt", styles["Title"]))
    story.append(Spacer(1, 8))
    story.append(Paragraph(f"Invoice ID: {invoice['id']}", styles["Normal"]))
    story.append(Paragraph(f"Visit ID: {invoice['visit_id']}", styles["Normal"]))
    story.append(Paragraph(f"UHID: {invoice.get('uhid') or '-'}", styles["Normal"]))
    story.append(Paragraph(f"Patient: {patient.get('name') or '-'}", styles["Normal"]))
    story.append(Paragraph(f"Status: {invoice.get('status')}", styles["Normal"]))
    story.append(Paragraph(f"Payment Method: {invoice.get('payment_method') or '-'}", styles["Normal"]))
    story.append(Spacer(1, 10))

    small = styles["BodyText"].clone("small", fontSize=7, leading=8.5)
    lines = snapshot.get("lines") or []
    if lines:
        header = ["#", "Description", "HSN/SAC", "Qty", "Rate", "Disc", "Taxable", "GST %", "CGST", "SGST", "IGST",
                  "Amount"]
        rows = [header]
        for li in lines:
            rows.append([str(li["line_no"]), Paragraph(_description(li), small), li["hsn_sac"] or "-",
                         li["qty"], li["rate"], li["discount"], li["taxable_value"], li["gst_rate"], li["cgst"],
                         li["sgst"], li["igst"], li["total"]])
        widths = [7, 46, 15, 10, 15, 12, 16, 11, 13, 13, 12, 17]
    else:  # documents finalized before A-14 carry only the JSON line items
        rows = [["Description", "Amount"]]
        for li in invoice.get("line_items") or []:
            rows.append([str(li.get("description", "")), f"{float(li.get('amount', 0)):.2f}"])
        widths = [120, 50]
    table = Table(rows, colWidths=[w * mm for w in widths], repeatRows=1)
    table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1f2937")),
                ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                ("FONTSIZE", (0, 0), (-1, -1), 7 if lines else 10),
                ("GRID", (0, 0), (-1, -1), 0.25, colors.HexColor("#d1d5db")),
                ("ALIGN", (2 if lines else 1, 1), (-1, -1), "RIGHT"),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ]
        )
    )
    story.append(table)
    story.append(Spacer(1, 8))

    if snapshot.get("gst_summary"):
        story.append(Paragraph("GST summary", styles["Heading4"]))
        gst_rows = [["GST %", "Taxable value", "CGST", "SGST", "IGST"]]
        gst_rows += [[r["gst_rate"], r["taxable_value"], r["cgst"], r["sgst"], r["igst"]]
                     for r in snapshot["gst_summary"]]
        gst_table = Table(gst_rows, colWidths=[25 * mm, 40 * mm, 30 * mm, 30 * mm, 30 * mm])
        gst_table.setStyle(TableStyle([
            ("GRID", (0, 0), (-1, -1), 0.25, colors.HexColor("#d1d5db")),
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#f3f4f6")),
            ("FONTSIZE", (0, 0), (-1, -1), 8),
            ("ALIGN", (0, 1), (-1, -1), "RIGHT"),
        ]))
        story.append(gst_table)
        story.append(Spacer(1, 8))

    totals = Table(
        [
            ["Subtotal", f"{invoice['subtotal']:.2f}"],
            ["Discount", f"{invoice['discount']:.2f}"],
            ["Tax (GST)", f"{invoice['tax']:.2f}"],
            ["Total", f"{invoice['total']:.2f}"],
            ["Paid", f"{invoice['paid_amount']:.2f}"],
        ],
        colWidths=[120 * mm, 50 * mm],
    )
    totals.setStyle(TableStyle([
        ("GRID", (0, 0), (-1, -1), 0.25, colors.HexColor("#d1d5db")),
        ("ALIGN", (1, 0), (1, -1), "RIGHT"),
    ]))
    story.append(totals)
    doc.build(story)
    return buf.getvalue()
