"""MCP-compatible ActionRegistry with target locking, custom form creation, and template filling."""

from __future__ import annotations

import json
import re
from typing import Any, Callable

from actions.exporters import export_document
from actions.local_targets import TargetManager
from actions.template_engine import fill_template_file
from agent.batch_runner import run_batch_into_target
from core.storage import Storage
from ingestion.excel_parser import query_spreadsheet_index

BatchHandler = Callable[..., dict[str, Any]]
ExportHandler = Callable[..., dict[str, Any]]


class ActionRegistry:
    """Centralized tool schema and execution dispatcher (local today, MCP plug-in ready)."""

    def __init__(
        self,
        storage: Storage,
        thread_id: str,
        target_manager: TargetManager,
        batch_handler: BatchHandler | None = run_batch_into_target,
        export_handler: ExportHandler | None = export_document,
        locked_target_id: str | None = None,
    ) -> None:
        self.storage = storage
        self.thread_id = thread_id
        self.target_manager = target_manager
        self.batch_handler = batch_handler
        self.export_handler = export_handler
        self.locked_target_id = locked_target_id
        self.mcp_sessions: list[Any] = []

    def attach_mcp_session(self, session: Any) -> None:
        """Register an external MCP ClientSession for future tool federation."""
        self.mcp_sessions.append(session)

    def get_tool_declarations(self) -> list[dict[str, Any]]:
        """Return JSON-schema tool declarations exposed to Gemini."""
        declarations: list[dict[str, Any]] = [
            {
                "name": "list_targets",
                "description": "List available built-in and custom forms, CMS publishers, and settings targets.",
                "parameters": {"type": "object", "properties": {}},
            },
            {
                "name": "get_target_schema",
                "description": "Inspect the fields, types, allowed options, and current state of a target.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "target_id": {
                            "type": "string",
                            "description": "Target ID such as onboarding_form, cms_publisher, settings_console, or a custom ID.",
                        }
                    },
                    "required": ["target_id"],
                },
            },
            {
                "name": "query_spreadsheet_rows",
                "description": "Read rows from an uploaded Excel (.xlsx/.xlsm) or CSV attachment with slicing and optional filtering.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "file_id": {"type": "string", "description": "Attachment ID from File Vault."},
                        "sheet_name": {"type": "string", "description": "Optional worksheet name."},
                        "offset": {"type": "integer", "description": "Zero-based starting row index."},
                        "limit": {"type": "integer", "description": "Maximum rows to return (up to 100)."},
                        "filter_column": {"type": "string", "description": "Optional column name to filter by."},
                        "filter_contains": {"type": "string", "description": "Case-insensitive substring filter."},
                    },
                    "required": ["file_id"],
                },
            },
            {
                "name": "create_custom_target",
                "description": "Generate and save a new custom form target schema from user requirements or an uploaded template.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "name": {"type": "string", "description": "Human-readable form name."},
                        "description": {"type": "string", "description": "Purpose of this form."},
                        "fields": {
                            "type": "array",
                            "items": {
                                "type": "object",
                                "properties": {
                                    "key": {"type": "string"},
                                    "label": {"type": "string"},
                                    "field_type": {
                                        "type": "string",
                                        "enum": ["text", "number", "date", "select", "boolean", "textarea"],
                                    },
                                    "required": {"type": "boolean"},
                                    "options": {"type": "array", "items": {"type": "string"}},
                                },
                                "required": ["key", "label", "field_type"],
                            },
                        },
                    },
                    "required": ["name", "fields"],
                },
            },
            {
                "name": "fill_uploaded_template",
                "description": "Fill an uploaded .docx or .xlsx/.csv template file directly while preserving its structure.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "template_file_id": {"type": "string", "description": "File ID of the uploaded template."},
                        "data_json": {
                            "type": "string",
                            "description": "JSON-serialized object or list of objects mapping template fields to values.",
                        },
                        "output_name": {"type": "string", "description": "Optional output filename stem."},
                    },
                    "required": ["template_file_id", "data_json"],
                },
            },
            {
                "name": "stage_action_draft",
                "description": "Stage extracted values in the Action Workbench for user review before committing.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "target_id": {"type": "string", "description": "Target identifier to populate."},
                        "record_id": {
                            "type": "integer",
                            "description": "Optional existing saved record ID to update instead of creating a new record.",
                        },
                        "fields": {"type": "object", "description": "Key-value pairs mapped to target fields."},
                        "missing_fields": {
                            "type": "array",
                            "items": {"type": "string"},
                            "description": "Required fields missing from attachments.",
                        },
                        "source_map": {
                            "type": "object",
                            "description": "Map of field key to file or row citation.",
                        },
                        "notes": {"type": "string", "description": "Brief summary of staged values."},
                    },
                    "required": ["target_id", "fields"],
                },
            },
            {
                "name": "commit_staged_action",
                "description": "Persist validated data to the target when Auto-Execute or explicit slash command is active.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "target_id": {"type": "string"},
                        "record_id": {
                            "type": "integer",
                            "description": "Optional existing saved record ID to update instead of creating a new record.",
                        },
                        "fields": {"type": "object", "description": "Validated field values to apply."},
                        "summary": {"type": "string", "description": "Short audit log summary."},
                    },
                    "required": ["target_id", "fields"],
                },
            },
        ]

        if self.batch_handler:
            declarations.append(
                {
                    "name": "run_excel_batch",
                    "description": "Process multiple rows from an uploaded Excel/CSV sheet into a target.",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "target_id": {"type": "string"},
                            "file_id": {"type": "string"},
                            "sheet_name": {"type": "string"},
                            "column_mapping": {"type": "object"},
                            "default_values": {"type": "object"},
                        },
                        "required": ["target_id", "file_id"],
                    },
                }
            )

        if self.export_handler:
            declarations.append(
                {
                    "name": "export_document",
                    "description": "Generate a downloadable .xlsx, .docx, or .json file from extracted data.",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "export_format": {"type": "string", "enum": ["xlsx", "docx", "json"]},
                            "title": {"type": "string"},
                            "payload_json": {
                                "type": "string",
                                "description": "JSON-serialized object or list of row objects to export.",
                            },
                            "filename": {"type": "string"},
                        },
                        "required": ["export_format", "title", "payload_json"],
                    },
                }
            )
        return declarations

    def _check_target_lock(self, target_id: str) -> dict[str, Any] | None:
        if self.locked_target_id and target_id != self.locked_target_id:
            return {
                "ok": False,
                "error": (
                    f"Target lock active: only `{self.locked_target_id}` is allowed "
                    f"(attempted `{target_id}`)."
                ),
            }
        return None

    def execute(self, tool_name: str, args: dict[str, Any]) -> dict[str, Any]:
        """Dispatch a tool invocation safely to its handler."""
        if tool_name == "list_targets":
            targets = self.target_manager.list_targets()
            if self.locked_target_id:
                targets = [t for t in targets if t["target_id"] == self.locked_target_id]
            return {"ok": True, "targets": targets}

        if tool_name == "get_target_schema":
            target_id = str(args.get("target_id", ""))
            adapter = self.target_manager.get_adapter(target_id)
            if not adapter:
                return {"ok": False, "error": "Target not found."}
            schema = adapter.get_schema().model_dump()
            state = adapter.read_state()
            return {
                "ok": True,
                "schema": schema,
                "current_state": (
                    state
                    if isinstance(state, dict)
                    else {
                        "record_count": len(state),
                        "recent_records": [
                            {
                                "record_id": r["id"],
                                "title": r["title"],
                                "status": r["status"],
                                "data": r["data"],
                                "created_at": r["created_at"],
                            }
                            for r in state[:10]
                        ],
                    }
                ),
            }

        if tool_name == "query_spreadsheet_rows":
            file_rec = self.storage.get_file(str(args.get("file_id", "")))
            if not file_rec:
                return {"ok": False, "error": "File not found."}
            index_path = file_rec.get("metadata", {}).get("index_path")
            if not index_path:
                return {"ok": False, "error": "This file is not an indexed spreadsheet."}
            return query_spreadsheet_index(
                index_path=index_path,
                sheet_name=args.get("sheet_name"),
                offset=int(args.get("offset") or 0),
                limit=int(args.get("limit") or 25),
                filter_column=args.get("filter_column"),
                filter_contains=args.get("filter_contains"),
            )

        if tool_name == "create_custom_target":
            if self.locked_target_id:
                return {
                    "ok": False,
                    "error": f"Target lock active on `{self.locked_target_id}`; unlock target to create a new form.",
                }
            name = str(args.get("name", "")).strip()
            fields = list(args.get("fields") or [])
            if not name or not fields:
                return {"ok": False, "error": "Both `name` and non-empty `fields` are required."}
            target_id = "custom_" + (re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_") or "form")
            desc = str(args.get("description") or name).strip()
            self.storage.save_custom_schema(target_id, name, desc, fields)
            return {"ok": True, "target_id": target_id, "name": name, "field_count": len(fields)}

        if tool_name == "fill_uploaded_template":
            file_rec = self.storage.get_file(str(args.get("template_file_id", "")))
            if not file_rec:
                return {"ok": False, "error": "Template file not found."}
            raw_data = args.get("data_json", "{}")
            if isinstance(raw_data, str):
                try:
                    data = json.loads(raw_data)
                except json.JSONDecodeError:
                    return {"ok": False, "error": "Invalid JSON in `data_json`."}
            else:
                data = raw_data
            return fill_template_file(file_rec, data, output_name=args.get("output_name"))

        if tool_name == "stage_action_draft":
            return self._stage_draft(args)

        if tool_name == "commit_staged_action":
            target_id = str(args.get("target_id", ""))
            if lock_err := self._check_target_lock(target_id):
                return lock_err
            adapter = self.target_manager.get_adapter(target_id)
            if not adapter:
                return {"ok": False, "error": f"Unknown target `{target_id}`."}
            fields = dict(args.get("fields") or {})
            record_id = args.get("record_id")
            if record_id is not None and hasattr(adapter, "update_record"):
                existing = self.storage.get_target_record(int(record_id))
                merged = {**(existing["data"] if existing else {}), **fields}
                res = adapter.update_record(int(record_id), merged, summary=str(args.get("summary") or ""))
            else:
                res = adapter.apply(fields, summary=str(args.get("summary") or ""))
            if res.get("ok"):
                self.storage.clear_staged_draft(self.thread_id)
            return res

        if tool_name == "run_excel_batch" and self.batch_handler:
            target_id = str(args.get("target_id", ""))
            if lock_err := self._check_target_lock(target_id):
                return lock_err
            return self.batch_handler(
                storage=self.storage,
                target_manager=self.target_manager,
                target_id=target_id,
                file_id=str(args.get("file_id", "")),
                sheet_name=args.get("sheet_name"),
                column_mapping=args.get("column_mapping"),
                default_values=args.get("default_values"),
            )

        if tool_name == "export_document" and self.export_handler:
            payload = args.get("payload_json") if "payload_json" in args else args.get("payload", {})
            if isinstance(payload, str):
                try:
                    payload = json.loads(payload)
                except json.JSONDecodeError:
                    payload = {"content": payload}
            return self.export_handler(
                export_format=str(args.get("export_format", "json")),
                title=str(args.get("title", "Export")),
                payload=payload,
                filename=args.get("filename"),
            )

        return {"ok": False, "error": f"Unknown or disabled tool `{tool_name}`."}

    def _stage_draft(self, args: dict[str, Any]) -> dict[str, Any]:
        target_id = str(args.get("target_id", ""))
        if lock_err := self._check_target_lock(target_id):
            return lock_err
        adapter = self.target_manager.get_adapter(target_id)
        if not adapter:
            return {"ok": False, "error": f"Unknown target `{target_id}`."}

        raw_fields = dict(args.get("fields") or {})
        record_id = args.get("record_id")
        diffs: list[dict[str, Any]] = []

        if record_id is not None:
            existing = self.storage.get_target_record(int(record_id))
            if not existing or existing["target_id"] != target_id:
                return {"ok": False, "error": f"Saved record #{record_id} not found for `{target_id}`."}
            merged_raw = {**existing["data"], **raw_fields}
            cleaned, auto_missing, warnings = adapter.validate(merged_raw)
            for k, new_v in cleaned.items():
                old_v = existing["data"].get(k)
                if old_v != new_v:
                    diffs.append({"key": k, "old": old_v, "new": new_v})
        else:
            cleaned, auto_missing, warnings = adapter.validate(raw_fields)
            diffs = adapter.preview_diff(cleaned)

        declared_missing = [str(m) for m in (args.get("missing_fields") or [])]
        merged_missing = sorted(set(auto_missing) | set(declared_missing))

        draft: dict[str, Any] = {
            "target_id": target_id,
            "target_name": adapter.get_schema().name,
            "fields": cleaned,
            "missing_fields": merged_missing,
            "warnings": warnings,
            "source_map": dict(args.get("source_map") or {}),
            "diffs": diffs,
            "notes": str(args.get("notes") or ""),
        }
        if record_id is not None:
            draft["record_id"] = int(record_id)
        self.storage.save_staged_draft(self.thread_id, draft)
        return {"ok": True, "draft": draft}
