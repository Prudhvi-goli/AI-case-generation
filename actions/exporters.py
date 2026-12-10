"""Downloadable .xlsx, .docx, and .json output exporters with path validation."""

from __future__ import annotations

import json
import re
import uuid
from io import BytesIO
from pathlib import Path
from typing import Any

from docx import Document
from openpyxl import Workbook
from openpyxl.styles import Font

from core.config import EXPORT_DIR, safe_path_within


def _safe_stem(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9_-]+", "_", name).strip("_") or "export"


def _normalize_rows(payload: Any) -> list[dict[str, Any]]:
    if isinstance(payload, list):
        return [r if isinstance(r, dict) else {"value": r} for r in payload]
    if isinstance(payload, dict):
        return [payload]
    return [{"value": str(payload)}]


def _collect_headers(rows: list[dict[str, Any]]) -> list[str]:
    headers: list[str] = []
    for row in rows:
        for key in row:
            s_key = str(key)
            if s_key not in headers:
                headers.append(s_key)
    return headers


def _format_form_value(val: Any) -> str:
    if isinstance(val, bool):
        return "Yes" if val else "No"
    if val is None or val == "":
        return "—"
    return str(val)


def build_docx_form_bytes(title: str, fields: dict[str, Any]) -> bytes:
    """Render a single filled form dictionary as a clean labeled DOCX document."""
    doc = Document()
    doc.add_heading(title or "Filled Form", level=1)
    for key, val in fields.items():
        p = doc.add_paragraph()
        run = p.add_run(f"{key}: ")
        run.bold = True
        p.add_run(_format_form_value(val))
    buf = BytesIO()
    doc.save(buf)
    return buf.getvalue()


def export_document(
    export_format: str,
    title: str,
    payload: Any,
    filename: str | None = None,
    export_dir: Path = EXPORT_DIR,
) -> dict[str, Any]:
    """Generate a downloadable .xlsx, .docx, or .json export file safely."""
    export_dir.mkdir(parents=True, exist_ok=True)
    fmt = export_format.lower().lstrip(".")
    stem = _safe_stem(filename or title)
    unique = uuid.uuid4().hex[:6]

    if fmt not in ("json", "xlsx", "docx"):
        return {"ok": False, "error": f"Unsupported export format `{export_format}`."}

    out_path = safe_path_within(export_dir, export_dir / f"{stem}_{unique}.{fmt}")

    if fmt == "json":
        out_path.write_text(
            json.dumps(payload, indent=2, ensure_ascii=False, default=str), encoding="utf-8"
        )
    elif fmt == "xlsx":
        rows = _normalize_rows(payload)
        headers = _collect_headers(rows)
        wb = Workbook()
        ws = wb.active
        ws.title = "Export"
        if headers:
            ws.append(headers)
            for cell in ws[1]:
                cell.font = Font(bold=True)
            for row in rows:
                ws.append([row.get(h, "") for h in headers])
        wb.save(out_path)
    elif fmt == "docx":
        rows = _normalize_rows(payload)
        if len(rows) == 1:
            out_path.write_bytes(build_docx_form_bytes(title or "Generated Report", rows[0]))
        else:
            doc = Document()
            doc.add_heading(title or "Generated Report", level=1)
            if rows:
                headers = _collect_headers(rows)
                table = doc.add_table(rows=len(rows) + 1, cols=len(headers))
                for c_idx, h in enumerate(headers):
                    table.rows[0].cells[c_idx].text = h
                for r_idx, row in enumerate(rows, start=1):
                    for c_idx, h in enumerate(headers):
                        table.rows[r_idx].cells[c_idx].text = _format_form_value(row.get(h, ""))
            doc.save(out_path)

    return {
        "ok": True,
        "format": fmt,
        "filename": out_path.name,
        "path": str(out_path),
        "size_bytes": out_path.stat().st_size,
    }
