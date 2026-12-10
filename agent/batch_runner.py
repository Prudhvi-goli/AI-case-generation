"""Row-by-row Excel/CSV batch execution into any target adapter."""

from __future__ import annotations

from typing import Any

from actions.local_targets import TargetManager
from core.storage import Storage
from ingestion.excel_parser import query_spreadsheet_index


def _is_kv_settings_sheet(rows: list[dict[str, Any]]) -> bool:
    return all(
        ("setting_key" in r and "setting_value" in r) or ("key" in r and "value" in r)
        for r in rows
    )


def run_batch_into_target(
    storage: Storage,
    target_manager: TargetManager,
    target_id: str,
    file_id: str,
    sheet_name: str | None = None,
    column_mapping: dict[str, str] | None = None,
    default_values: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Map spreadsheet rows to target fields and execute them sequentially."""
    adapter = target_manager.get_adapter(target_id)
    if not adapter:
        return {"ok": False, "error": f"Unknown target `{target_id}`."}

    file_rec = storage.get_file(file_id)
    if not file_rec or file_rec["category"] != "excel":
        return {"ok": False, "error": f"Excel/CSV file `{file_id}` not found."}

    index_path = file_rec.get("metadata", {}).get("index_path")
    if not index_path:
        return {"ok": False, "error": "Spreadsheet row index is missing."}

    query = query_spreadsheet_index(index_path, sheet_name=sheet_name, offset=0, limit=100)
    if not query.get("ok"):
        return query

    rows = query["rows"]
    if not rows:
        return {"ok": False, "error": f"No data rows found in sheet `{query['sheet']}`."}

    if target_id == "settings_console" and _is_kv_settings_sheet(rows):
        kv_payload = {
            str(r.get("setting_key") or r.get("key")): r.get("setting_value", r.get("value"))
            for r in rows
            if (r.get("setting_key") or r.get("key"))
        }
        res = adapter.apply(
            kv_payload, summary=f"Batch settings from {file_rec['filename']}:{query['sheet']}"
        )
        return {
            "ok": bool(res.get("ok")),
            "target_id": target_id,
            "sheet": query["sheet"],
            "total_rows": len(rows),
            "succeeded": 1 if res.get("ok") else 0,
            "failed": 0 if res.get("ok") else 1,
            "results": [{"row": 1, "status": "done" if res.get("ok") else "failed", "detail": res}],
        }

    schema = adapter.get_schema()
    mapping = column_mapping or {}
    defaults = default_values or {}
    results: list[dict[str, Any]] = []
    succeeded = 0
    failed = 0

    for idx, row in enumerate(rows, start=1):
        payload: dict[str, Any] = dict(defaults)
        for field in schema.fields:
            col = mapping.get(field.key, field.key)
            if col in row and row[col] not in (None, ""):
                payload[field.key] = row[col]
            elif field.key in row and row[field.key] not in (None, ""):
                payload[field.key] = row[field.key]

        res = adapter.apply(
            payload,
            summary=f"Batch row {idx} from {file_rec['filename']}:{query['sheet']}",
        )
        if res.get("ok"):
            succeeded += 1
            results.append(
                {
                    "row": idx,
                    "status": "done",
                    "record_id": res.get("record_id"),
                    "data": res.get("data"),
                }
            )
        else:
            failed += 1
            results.append({"row": idx, "status": "failed", "error": res.get("error")})

    return {
        "ok": True,
        "target_id": target_id,
        "sheet": query["sheet"],
        "total_rows": len(rows),
        "succeeded": succeeded,
        "failed": failed,
        "results": results,
    }
