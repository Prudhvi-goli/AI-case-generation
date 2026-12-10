"""Built-in Demo Sample Pack generator for instant multimodal testing."""

from __future__ import annotations

from io import BytesIO
from pathlib import Path
from typing import Any

from docx import Document
from fpdf import FPDF
from openpyxl import Workbook
from PIL import Image, ImageDraw, ImageFont

from core.config import UPLOAD_DIR
from core.storage import Storage
from ingestion.dispatcher import ingest_uploaded_file


def _load_font(size: int) -> ImageFont.ImageFont | ImageFont.FreeTypeFont:
    try:
        return ImageFont.load_default(size=size)
    except TypeError:
        return ImageFont.load_default()


def _make_sample_png() -> bytes:
    img = Image.new("RGB", (820, 440), color=(26, 29, 38))
    draw = ImageDraw.Draw(img)
    draw.rectangle([20, 20, 800, 420], outline=(217, 119, 87), width=3)
    title_font = _load_font(26)
    body_font = _load_font(20)

    draw.text((48, 42), "PARTNER VERIFICATION CARD", fill=(217, 119, 87), font=title_font)
    lines = [
        ("Vendor Code: VND-2026-88", (244, 243, 238), 104),
        ("Company: NovaCloud Systems", (244, 243, 238), 146),
        ("Primary Contact: Maya Lin", (244, 243, 238), 188),
        ("Contact Email: maya@novacloud.io", (244, 243, 238), 230),
        ("Partner Tier: Gold | Region: North America", (180, 210, 195), 272),
        ("Tax ID: US-94-8821904", (244, 243, 238), 314),
        ("Priority Review: YES", (140, 220, 160), 356),
    ]
    for text, color, y in lines:
        draw.text((48, y), text, fill=color, font=body_font)

    buf = BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _make_sample_pdf() -> bytes:
    pdf = FPDF()
    pdf.add_page()
    pdf.set_font("Helvetica", "B", 18)
    pdf.cell(0, 12, "VENDOR INVOICE #INV-4092", new_x="LMARGIN", new_y="NEXT")
    pdf.set_font("Helvetica", size=12)
    rows = [
        "Vendor Name: NovaCloud Systems",
        "Billing Contact: Maya Lin (maya@novacloud.io)",
        "Category: Cloud Infrastructure",
        "Contract Start Date: 2026-12-15",
        "Total Contract Amount: 4850.00",
        "Currency: USD",
        "Notes: Annual GPU cluster and API gateway onboarding package.",
    ]
    for line in rows:
        pdf.cell(0, 9, line, new_x="LMARGIN", new_y="NEXT")
    return bytes(pdf.output())


def _make_sample_docx() -> bytes:
    doc = Document()
    doc.add_heading("Q1 AI Automation Rollout", level=1)
    doc.add_paragraph("Category: Product Launch | Tags: gemini, multimodal, automation, poc")
    doc.add_paragraph(
        "Summary: Introducing unified multimodal ingestion across images, PDFs, Word documents, "
        "and Excel spreadsheets to automate form filling and workspace tasks."
    )
    doc.add_heading("Key Deliverables", level=2)
    table = doc.add_table(rows=3, cols=3)
    headers = ["Milestone", "Owner", "Status"]
    for i, heading in enumerate(headers):
        table.rows[0].cells[i].text = heading
    rows = [
        ["Document Pipeline", "Maya Lin", "Ready"],
        ["Action Workbench", "Platform Team", "In Review"],
    ]
    for r_idx, vals in enumerate(rows, start=1):
        for c_idx, val in enumerate(vals):
            table.rows[r_idx].cells[c_idx].text = val
    buf = BytesIO()
    doc.save(buf)
    return buf.getvalue()


def _make_sample_xlsx() -> bytes:
    wb = Workbook()
    ws1 = wb.active
    ws1.title = "Vendors"
    ws1.append(
        ["company_name", "contact_name", "email", "category", "contract_amount", "start_date", "priority", "notes"]
    )
    ws1.append(["Apex Robotics", "Liam Carter", "liam@apexbot.ai", "Hardware", 6200, "2026-12-20", True, "Edge sensor kit"])
    ws1.append(["Vertex Data Labs", "Priya Nair", "priya@vertexdata.io", "Analytics", 3400, "2027-01-05", False, "BI connector pack"])
    ws1.append(["Solaris Security", "Elena Gomez", "elena@solarissec.com", "Security", 8900, "2027-01-12", True, "Annual audit suite"])

    ws2 = wb.create_sheet("Settings")
    ws2.append(["setting_key", "setting_value"])
    ws2.append(["environment", "production"])
    ws2.append(["alert_threshold", 7500])
    ws2.append(["auto_notify", True])
    ws2.append(["digest_schedule", "hourly"])

    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()


def load_sample_pack(
    storage: Storage, thread_id: str, upload_dir: Path = UPLOAD_DIR
) -> list[dict[str, Any]]:
    """Generate and ingest sample PNG, PDF, DOCX, and XLSX files into a thread."""
    existing_names = {f["filename"] for f in storage.list_files(thread_id)}
    samples = [
        ("vendor_badge.png", _make_sample_png),
        ("invoice_novacloud.pdf", _make_sample_pdf),
        ("launch_brief.docx", _make_sample_docx),
        ("onboarding_batch.xlsx", _make_sample_xlsx),
    ]
    created: list[dict[str, Any]] = []
    for filename, builder in samples:
        if filename in existing_names:
            continue
        created.append(
            ingest_uploaded_file(storage, thread_id, filename, builder(), upload_dir=upload_dir)
        )
    return created
