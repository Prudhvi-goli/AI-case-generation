"""Template field inspection and structure-preserving .docx/.xlsx template filling."""

from __future__ import annotations

import csv
import re
import uuid
from io import BytesIO, StringIO
from pathlib import Path
from typing import Any

from docx import Document
from openpyxl import load_workbook

from core.config import EXPORT_DIR, safe_path_within

PLACEHOLDER_RE = re.compile(r"\{\{\s*([A-Za-z0-9_ .-]+?)\s*\}\}|\[([A-Za-z0-9_ .-]+?)\]")
BLANK_LINE_RE = re.compile(r"^\s*([A-Za-z0-9 /&()-]{2,40})\s*:\s*_{2,}\s*$")


def _to_key(raw: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", raw.strip().lower()).strip("_") or "field"


def _infer_type(key: str) -> str:
    if any(t in key for t in ("amount", "price", "total", "cost", "count", "qty", "days")):
        return "number"
    if "date" in key:
        return "date"
    if any(t in key for t in ("priority", "active", "approved", "agree", "enabled")):
        return "boolean"
    if any(t in key for t in ("note", "summary", "description", "address", "body")):
        return "textarea"
    return "text"


def _make_field(raw_label: str) -> dict[str, Any]:
    key = _to_key(raw_label)
    label = raw_label.strip().replace("_", " ").title()
    return {
        "key": key,
        "label": label,
        "field_type": _infer_type(key),
        "required": True,
        "options": [],
    }


def inspect_template_file(file_record: dict[str, Any]) -> dict[str, Any]:
    """Discover placeholders, blank slots, or columns from an uploaded template file."""
    path = Path(file_record["path"])
    ext = file_record.get("ext", "").lower()
    if not path.exists():
        return {"ok": False, "error": "Template file not found on disk."}

    found: dict[str, dict[str, Any]] = {}
    mode = "schema_only"

    if ext == ".docx":
        doc = Document(BytesIO(path.read_bytes()))
        texts = [p.text for p in doc.paragraphs]
        for table in doc.tables:
            for row in table.rows:
                cells = [c.text.strip() for c in row.cells]
                texts.extend(cells)
                if len(cells) >= 2 and cells[0] and not cells[1]:
                    f = _make_field(cells[0].rstrip(":"))
                    found.setdefault(f["key"], f)
                    mode = "docx_template"

        for text in texts:
            for m in PLACEHOLDER_RE.finditer(text):
                raw = m.group(1) or m.group(2) or ""
                f = _make_field(raw)
                found.setdefault(f["key"], f)
                mode = "docx_template"
            bm = BLANK_LINE_RE.match(text)
            if bm:
                f = _make_field(bm.group(1))
                found.setdefault(f["key"], f)
                mode = "docx_template"

    elif ext in (".xlsx", ".xlsm"):
        wb = load_workbook(BytesIO(path.read_bytes()), data_only=False)
        try:
            for ws in wb.worksheets:
                for row in ws.iter_rows(values_only=True):
                    for val in row:
                        if isinstance(val, str):
                            for m in PLACEHOLDER_RE.finditer(val):
                                raw = m.group(1) or m.group(2) or ""
                                f = _make_field(raw)
                                found.setdefault(f["key"], f)
                                mode = "xlsx_placeholder"
        finally:
            wb.close()

        if not found:
            sheets = file_record.get("metadata", {}).get("sheets", {})
            first_sheet = next(iter(sheets.values()), {})
            for col in first_sheet.get("headers", []):
                f = _make_field(str(col))
                found.setdefault(f["key"], f)
                mode = "xlsx_columns"

    elif ext == ".csv":
        decoded = path.read_bytes().decode("utf-8-sig", errors="replace")
        rows = list(csv.reader(StringIO(decoded)))
        if rows:
            for col in rows[0]:
                if col.strip():
                    f = _make_field(col)
                    found.setdefault(f["key"], f)
                    mode = "csv_columns"

    return {"ok": True, "mode": mode, "fields": list(found.values())}


def _lookup_value(data: dict[str, Any], raw_name: str) -> str | None:
    norm_lookup = {_to_key(str(k)): v for k, v in data.items()}
    key = _to_key(raw_name)
    if key in norm_lookup and norm_lookup[key] is not None:
        return str(norm_lookup[key])
    return None


def _replace_placeholders(text: str, data: dict[str, Any]) -> str:
    def _sub(match: re.Match[str]) -> str:
        raw = match.group(1) or match.group(2) or ""
        val = _lookup_value(data, raw)
        return val if val is not None else match.group(0)

    updated = PLACEHOLDER_RE.sub(_sub, text)
    bm = BLANK_LINE_RE.match(updated)
    if bm:
        val = _lookup_value(data, bm.group(1))
        if val is not None:
            return f"{bm.group(1).strip()}: {val}"
    return updated


def _fill_docx_bytes(raw_bytes: bytes, data: dict[str, Any]) -> bytes:
    doc = Document(BytesIO(raw_bytes))
    for p in doc.paragraphs:
        new_text = _replace_placeholders(p.text, data)
        if new_text != p.text:
            p.text = new_text

    for table in doc.tables:
        for row in table.rows:
            if len(row.cells) >= 2 and row.cells[0].text.strip() and not row.cells[1].text.strip():
                val = _lookup_value(data, row.cells[0].text.rstrip(":"))
                if val is not None:
                    row.cells[1].text = val
            for cell in row.cells:
                new_text = _replace_placeholders(cell.text, data)
                if new_text != cell.text:
                    cell.text = new_text

    out = BytesIO()
    doc.save(out)
    return out.getvalue()


def _fill_xlsx_bytes(raw_bytes: bytes, data: dict[str, Any] | list[dict[str, Any]]) -> bytes:
    wb = load_workbook(BytesIO(raw_bytes))
    try:
        rows_list = data if isinstance(data, list) else [data]
        primary = rows_list[0] if rows_list else {}
        replaced_placeholders = False

        for ws in wb.worksheets:
            for row in ws.iter_rows():
                for cell in row:
                    if isinstance(cell.value, str) and PLACEHOLDER_RE.search(cell.value):
                        new_val = _replace_placeholders(cell.value, primary)
                        if new_val != cell.value:
                            cell.value = new_val
                            replaced_placeholders = True

        if not replaced_placeholders and rows_list:
            ws = wb.active
            header_cells = [c.value for c in ws[1]] if ws.max_row >= 1 else []
            headers = [str(h).strip() if h is not None else "" for h in header_cells]
            if any(headers):
                for item in rows_list:
                    ws.append([_lookup_value(item, h) or "" for h in headers])

        out = BytesIO()
        wb.save(out)
        return out.getvalue()
    finally:
        wb.close()


def fill_template_file(
    file_record: dict[str, Any],
    data: dict[str, Any] | list[dict[str, Any]],
    output_name: str | None = None,
    export_dir: Path = EXPORT_DIR,
) -> dict[str, Any]:
    """Fill an uploaded .docx or .xlsx/.csv template preserving structure and return export path."""
    path = Path(file_record["path"])
    if not path.exists():
        return {"ok": False, "error": "Template file not found."}

    ext = file_record.get("ext", "").lower()
    export_dir.mkdir(parents=True, exist_ok=True)
    stem = re.sub(r"[^A-Za-z0-9_-]+", "_", output_name or f"filled_{Path(file_record['filename']).stem}").strip("_")
    unique = uuid.uuid4().hex[:6]

    if ext == ".docx":
        primary = data[0] if isinstance(data, list) and data else (data if isinstance(data, dict) else {})
        filled_bytes = _fill_docx_bytes(path.read_bytes(), primary)
        out_path = safe_path_within(export_dir, export_dir / f"{stem}_{unique}.docx")
        out_path.write_bytes(filled_bytes)
    elif ext in (".xlsx", ".xlsm"):
        filled_bytes = _fill_xlsx_bytes(path.read_bytes(), data)
        out_path = safe_path_within(export_dir, export_dir / f"{stem}_{unique}.xlsx")
        out_path.write_bytes(filled_bytes)
    elif ext == ".csv":
        rows_list = data if isinstance(data, list) else [data]
        decoded = path.read_bytes().decode("utf-8-sig", errors="replace")
        parsed = list(csv.reader(StringIO(decoded)))
        headers = parsed[0] if parsed else []
        buf = StringIO()
        writer = csv.writer(buf)
        if headers:
            writer.writerow(headers)
            for item in rows_list:
                writer.writerow([_lookup_value(item, h) or "" for h in headers])
        out_path = safe_path_within(export_dir, export_dir / f"{stem}_{unique}.csv")
        out_path.write_text(buf.getvalue(), encoding="utf-8")
    else:
        return {"ok": False, "error": f"Direct template filling supports .docx, .xlsx, or .csv (got `{ext}`)."}

    return {
        "ok": True,
        "format": ext.lstrip("."),
        "filename": out_path.name,
        "path": str(out_path),
        "size_bytes": out_path.stat().st_size,
    }
