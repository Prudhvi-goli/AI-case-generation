"""Excel and CSV parser with bounded Markdown previews and indexed row querying."""

from __future__ import annotations

import csv
import json
from io import BytesIO, StringIO
from pathlib import Path
from typing import Any

from openpyxl import load_workbook


def _clean_cell(value: Any) -> Any:
    if value is None:
        return ""
    if isinstance(value, (int, float, bool)):
        return value
    return str(value).strip()


def _rows_to_dict_list(raw_rows: list[list[Any]]) -> tuple[list[str], list[dict[str, Any]]]:
    non_empty = [r for r in raw_rows if any(_clean_cell(c) != "" for c in r)]
    if not non_empty:
        return [], []
    headers = [str(_clean_cell(h)) or f"col_{i + 1}" for i, h in enumerate(non_empty[0])]
    records: list[dict[str, Any]] = []
    for row in non_empty[1:]:
        record = {
            headers[i]: _clean_cell(row[i]) if i < len(row) else ""
            for i in range(len(headers))
        }
        records.append(record)
    return headers, records


def _format_sheet_preview(
    name: str, headers: list[str], rows: list[dict[str, Any]], max_rows: int = 12
) -> str:
    if not headers:
        return f"### Sheet `{name}` (empty)"
    safe_headers = [h.replace("|", "\\|") for h in headers]
    lines = [
        f"### Sheet `{name}` ({len(rows)} rows)",
        "Columns: " + ", ".join(headers),
        "| Row | " + " | ".join(safe_headers) + " |",
        "| --- | " + " | ".join(["---"] * len(safe_headers)) + " |",
    ]
    for idx, rec in enumerate(rows[:max_rows], start=1):
        vals = [str(rec.get(h, "")).replace("\n", " ").replace("|", "\\|")[:60] for h in headers]
        lines.append(f"| {idx} | " + " | ".join(vals) + " |")
    if len(rows) > max_rows:
        lines.append(f"... ({len(rows) - max_rows} more rows available via `query_spreadsheet_rows`)")
    return "\n".join(lines)


def parse_spreadsheet(
    raw_bytes: bytes, ext: str, index_path: Path
) -> tuple[str, dict[str, Any]]:
    """Parse .xlsx/.xlsm/.csv into bounded Markdown previews and write JSON row index."""
    sheets_data: dict[str, dict[str, Any]] = {}

    if ext == ".csv":
        try:
            decoded = raw_bytes.decode("utf-8-sig")
        except UnicodeDecodeError:
            decoded = raw_bytes.decode("latin-1", errors="replace")
        raw_rows = list(csv.reader(StringIO(decoded)))
        headers, records = _rows_to_dict_list(raw_rows)
        sheets_data["Sheet1"] = {"headers": headers, "row_count": len(records), "rows": records}
    elif ext in (".xlsx", ".xlsm"):
        wb = load_workbook(BytesIO(raw_bytes), data_only=True, read_only=True)
        try:
            for name in wb.sheetnames:
                ws = wb[name]
                raw_rows = [list(r) for r in ws.iter_rows(values_only=True)]
                headers, records = _rows_to_dict_list(raw_rows)
                sheets_data[name] = {
                    "headers": headers,
                    "row_count": len(records),
                    "rows": records,
                }
        finally:
            wb.close()
    else:
        raise ValueError(f"Unsupported spreadsheet extension `{ext}`. Save as .xlsx or .csv.")

    index_path.write_text(json.dumps(sheets_data, ensure_ascii=False, default=str), encoding="utf-8")

    previews = [
        _format_sheet_preview(name, info["headers"], info["rows"])
        for name, info in sheets_data.items()
    ]
    meta = {
        "sheets": {
            name: {"headers": info["headers"], "row_count": info["row_count"]}
            for name, info in sheets_data.items()
        },
        "index_path": str(index_path),
    }
    return "\n\n".join(previews), meta


def query_spreadsheet_index(
    index_path: str | Path,
    sheet_name: str | None = None,
    offset: int = 0,
    limit: int = 25,
    filter_column: str | None = None,
    filter_contains: str | None = None,
) -> dict[str, Any]:
    """Query indexed spreadsheet rows with pagination and case-insensitive filtering."""
    path = Path(index_path)
    if not path.is_file():
        return {"ok": False, "error": "Spreadsheet index not found."}

    data = json.loads(path.read_text(encoding="utf-8"))
    if not data:
        return {"ok": False, "error": "Workbook contains no sheets."}

    target_sheet = sheet_name if sheet_name in data else next(iter(data.keys()))
    sheet = data[target_sheet]
    rows: list[dict[str, Any]] = sheet["rows"]

    if filter_column and filter_contains:
        needle = filter_contains.lower()
        rows = [r for r in rows if needle in str(r.get(filter_column, "")).lower()]

    safe_offset = max(0, int(offset))
    safe_limit = min(max(1, int(limit)), 100)
    sliced = rows[safe_offset : safe_offset + safe_limit]

    return {
        "ok": True,
        "sheet": target_sheet,
        "available_sheets": list(data.keys()),
        "headers": sheet["headers"],
        "total_matching_rows": len(rows),
        "offset": safe_offset,
        "rows": sliced,
    }
