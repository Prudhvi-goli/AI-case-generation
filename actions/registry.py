"""MCP-compatible ActionRegistry with target locking, custom form creation, and template filling."""

from __future__ import annotations

import json
import re
from typing import Any, Callable

from actions.case_api import CASE_CATEGORIES, SUPPORTED_QUESTION_TYPES, find_incomplete_questions
from actions.exporters import export_document
from actions.local_targets import TargetManager
from actions.template_engine import fill_template_file
from agent.batch_runner import run_batch_into_target
from core.storage import Storage
from ingestion.excel_parser import query_spreadsheet_index

BatchHandler = Callable[..., dict[str, Any]]
ExportHandler = Callable[..., dict[str, Any]]

_CASE_QUESTION_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "question_no": {"type": "integer", "description": "1-based question number on the slide."},
        "question_type": {
            "type": "string",
            "enum": list(SUPPORTED_QUESTION_TYPES),
            "description": "One of the 5 exact question types.",
        },
        "question": {"type": "string", "description": "Clear question stem or prompt text."},
        "options": {
            "type": "array",
            "items": {"type": "string"},
            "description": "Required for MCQ: 2 to 4 answer choice strings.",
        },
        "answer": {"type": "string", "description": "Required for MCQ: exact matching choice string."},
        "correct_index": {"type": "integer", "description": "Optional MCQ 0-based option index."},
        "accepted_answers": {
            "type": "array",
            "items": {"type": "string"},
            "description": "Required for Fill in the blanks: 1+ accepted short answers.",
        },
        "image_id": {
            "type": "string",
            "description": "Required for Abnormality: exact 10-char attachment ID of the abnormality image.",
        },
        "hotspot": {
            "type": "object",
            "properties": {
                "image_id": {"type": "string"},
                "x_pct": {"type": "number", "description": "Horizontal percentage 0-100."},
                "y_pct": {"type": "number", "description": "Vertical percentage 0-100."},
                "radius_pct": {"type": "number", "description": "Match square half-size percentage (e.g. 6.5 to 12.0)."},
            },
            "required": ["image_id", "x_pct", "y_pct"],
            "description": "Required for Abnormality: target coordinate box.",
        },
        "pairs": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {"left": {"type": "string"}, "right": {"type": "string"}},
                "required": ["left", "right"],
            },
            "description": "Required for Jumbling: at least 2 left-to-right matching pairs.",
        },
        "left_items": {"type": "array", "items": {"type": "string"}},
        "correct_order": {"type": "array", "items": {"type": "string"}},
        "items": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "statement": {"type": "string", "description": "Statement with blank ______."},
                    "answer": {"type": "string", "description": "Short expected answer."},
                },
                "required": ["statement", "answer"],
            },
            "description": "Required for Rapid: 1+ timed dash items.",
        },
        "seconds_per_item": {
            "type": "integer",
            "description": "Rapid countdown seconds per item (default 10).",
        },
        "explanation": {"type": "string", "description": "Concise teaching explanation."},
    },
    "required": ["question_no", "question_type", "question", "explanation"],
}

_CASE_SLIDE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "slide_no": {"type": "integer"},
        "slide_title": {"type": "string", "description": "Auto-numbered 'Slide - 1', 'Slide - 2', etc. Do not invent custom names."},
        "description": {"type": "string", "description": "Slide clinical or imaging findings."},
        "image_ids": {
            "type": "array",
            "items": {"type": "string"},
            "description": "Exact 10-char attachment IDs for slide reference images.",
        },
        "questions": {
            "type": "array",
            "items": _CASE_QUESTION_SCHEMA,
        },
    },
    "required": ["slide_no", "slide_title", "description", "image_ids", "questions"],
}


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
                "description": (
                    "Stage extracted values in the Action Workbench for user review before committing. "
                    "For `case_builder`, you may pass `slides` as a JSON array inside `fields` instead of stringifying `slides_json`."
                ),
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
                "name": "update_case_slide",
                "description": (
                    "Surgically add, edit, or remove a single slide or append/update questions on the active "
                    "`case_builder` draft without re-sending unrelated slides."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "slide_no": {"type": "integer", "description": "1-based slide number to update or add."},
                        "slide_title": {"type": "string", "description": "Optional slide title (e.g. 'Slide 7')."},
                        "description": {"type": "string", "description": "Optional slide description."},
                        "image_ids": {
                            "type": "array",
                            "items": {"type": "string"},
                            "description": "Optional attachment IDs for this slide.",
                        },
                        "questions": {
                            "type": "array",
                            "items": _CASE_QUESTION_SCHEMA,
                            "description": "Questions to append/merge (or replace if replace_questions=true).",
                        },
                        "replace_questions": {
                            "type": "boolean",
                            "description": "Set true to replace existing questions on this slide; false merges/appends.",
                        },
                        "remove_slide": {
                            "type": "boolean",
                            "description": "Set true to delete this slide from the case.",
                        },
                        "notes": {"type": "string", "description": "Brief summary of this edit."},
                    },
                    "required": ["slide_no"],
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

        if self.locked_target_id in (None, "case_builder"):
            declarations.append(
                {
                    "name": "stage_case_builder",
                    "description": (
                        "Strictly typed tool to create or replace an interactive multi-slide medical case (`case_builder`). "
                        "Use `update_case_slide` for surgical single-slide or question edits."
                    ),
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "case_name": {"type": "string", "description": "Case title."},
                            "case_category": {
                                "type": "string",
                                "enum": list(CASE_CATEGORIES),
                                "description": "Exact medical category from the allowed list.",
                            },
                            "price": {
                                "type": "string",
                                "description": (
                                    "Optional fixed full-case price in US dollars across all slides (e.g. '25.00'). "
                                    "Leave empty ('') if not specified by the user; never invent a price."
                                ),
                            },
                            "thumbnail_id": {
                                "type": "string",
                                "description": "Exact 10-char attachment ID of ONE thumbnail image.",
                            },
                            "case_description": {
                                "type": "string",
                                "description": "Clinical history / overview up to 2000 characters.",
                            },
                            "slides": {"type": "array", "items": _CASE_SLIDE_SCHEMA},
                            "record_id": {"type": "integer", "description": "Optional saved case ID to update."},
                            "notes": {"type": "string"},
                        },
                        "required": ["case_name", "case_category", "case_description", "slides"],
                    },
                }
            )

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

        if tool_name == "stage_case_builder":
            fields = {
                k: args[k]
                for k in ("case_name", "case_category", "price", "thumbnail_id", "case_description", "slides")
                if k in args and args[k] is not None
            }
            return self._stage_draft(
                {
                    "target_id": "case_builder",
                    "record_id": args.get("record_id"),
                    "fields": fields,
                    "source_map": args.get("source_map") or {},
                    "notes": args.get("notes") or "Staged structured case via stage_case_builder.",
                }
            )

        if tool_name == "update_case_slide":
            return self._update_case_slide(args)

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
        raw_fields = dict(args.get("fields") or {})
        target_id = str(args.get("target_id") or "").strip()
        if not target_id:
            target_id = str(raw_fields.pop("target_id", "") or "").strip()
        if not target_id and self.locked_target_id:
            target_id = self.locked_target_id
        if not target_id and any(k in raw_fields for k in ("slides", "slides_json", "case_name")):
            target_id = "case_builder"
        if lock_err := self._check_target_lock(target_id):
            return lock_err
        adapter = self.target_manager.get_adapter(target_id)
        if not adapter:
            return {"ok": False, "error": f"Unknown target `{target_id}`."}

        record_id = args.get("record_id")
        diffs: list[dict[str, Any]] = []
        existing_draft = self.storage.get_staged_draft(self.thread_id) if record_id is None else None

        if record_id is not None:
            existing = self.storage.get_target_record(int(record_id))
            if not existing or existing["target_id"] != target_id:
                return {"ok": False, "error": f"Saved record #{record_id} not found for `{target_id}`."}
            merged_raw = {**existing["data"], **raw_fields}
            if target_id == "case_builder":
                img_files = [f for f in self.storage.list_files(self.thread_id) if f.get("category") == "image"]
                valid_ids = {f["id"] for f in img_files}
                name_map = {f["filename"].lower(): f["id"] for f in img_files}
                cleaned, auto_missing, warnings = adapter.validate(merged_raw, valid_file_ids=valid_ids, name_to_id=name_map)
            else:
                cleaned, auto_missing, warnings = adapter.validate(merged_raw)
            for k, new_v in cleaned.items():
                old_v = existing["data"].get(k)
                if old_v != new_v:
                    diffs.append({"key": k, "old": old_v, "new": new_v})
        else:
            merged_fields = (
                {**existing_draft.get("fields", {}), **raw_fields}
                if existing_draft and existing_draft.get("target_id") == target_id
                else raw_fields
            )
            if target_id == "case_builder" and hasattr(adapter, "validate"):
                img_files = [f for f in self.storage.list_files(self.thread_id) if f.get("category") == "image"]
                valid_ids = {f["id"] for f in img_files}
                name_map = {f["filename"].lower(): f["id"] for f in img_files}
                cleaned, auto_missing, warnings = adapter.validate(merged_fields, valid_file_ids=valid_ids, name_to_id=name_map)
            else:
                cleaned, auto_missing, warnings = adapter.validate(merged_fields)
            diffs = adapter.preview_diff(cleaned)

        if (
            target_id == "case_builder"
            and ("slides_json" in raw_fields or "slides" in raw_fields)
            and "`slides_json` could not be parsed as JSON." in warnings
        ):
            return {
                "ok": False,
                "error": (
                    "Could not parse `slides_json` cleanly; existing slides were preserved. "
                    "Pass `fields.slides` as a native JSON array or call `update_case_slide` for single-slide edits."
                ),
            }

        if target_id == "case_builder" and ("slides_json" in raw_fields or "slides" in raw_fields) and cleaned.get("slides_json"):
            try:
                parsed_slides = json.loads(cleaned["slides_json"])
            except json.JSONDecodeError:
                parsed_slides = []
            if isinstance(parsed_slides, list) and parsed_slides:
                q_issues = find_incomplete_questions(parsed_slides)
                if q_issues:
                    return {
                        "ok": False,
                        "error": (
                            "Incomplete question structure; existing draft was preserved. Fix and retry: "
                            + "; ".join(q_issues[:5])
                        ),
                    }

        effective_record_id = (
            record_id
            if record_id is not None
            else (
                existing_draft.get("record_id")
                if existing_draft and existing_draft.get("target_id") == target_id
                else None
            )
        )

        declared_missing = [str(m) for m in (args.get("missing_fields") or [])]
        merged_missing = sorted(set(auto_missing) | set(declared_missing))
        if target_id == "case_builder" and not cleaned.get("price"):
            if "price" not in merged_missing:
                merged_missing = sorted([*merged_missing, "price"])
            price_note = "Case `price` (USD $) was not specified and left empty — mention this to the user without inventing one."
            if price_note not in warnings:
                warnings.append(price_note)
        prev_sources = (
            dict(existing_draft.get("source_map") or {})
            if existing_draft and existing_draft.get("target_id") == target_id
            else {}
        )
        merged_sources = {**prev_sources, **dict(args.get("source_map") or {})}
        notes = str(args.get("notes") or "") or (
            str(existing_draft.get("notes") or "")
            if existing_draft and existing_draft.get("target_id") == target_id
            else ""
        )

        draft: dict[str, Any] = {
            "target_id": target_id,
            "target_name": adapter.get_schema().name,
            "fields": cleaned,
            "missing_fields": merged_missing,
            "warnings": warnings,
            "source_map": merged_sources,
            "diffs": diffs,
            "notes": notes,
        }
        if effective_record_id is not None:
            draft["record_id"] = int(effective_record_id)
        self.storage.save_staged_draft(self.thread_id, draft)
        return {"ok": True, "draft": draft}

    def _update_case_slide(self, args: dict[str, Any]) -> dict[str, Any]:
        """Surgically add, update, or remove one slide on the active case_builder draft."""
        if lock_err := self._check_target_lock("case_builder"):
            return lock_err
        slide_no = int(args.get("slide_no") or 1)
        draft = self.storage.get_staged_draft(self.thread_id)
        existing_fields = (
            dict(draft.get("fields") or {})
            if draft and draft.get("target_id") == "case_builder"
            else {}
        )
        try:
            slides = json.loads(existing_fields.get("slides_json") or "[]")
            if not isinstance(slides, list):
                slides = []
        except json.JSONDecodeError:
            slides = []

        target_idx = next((i for i, s in enumerate(slides) if int(s.get("slide_no") or (i + 1)) == slide_no), None)

        if args.get("remove_slide"):
            if target_idx is not None:
                slides.pop(target_idx)
                for idx, s in enumerate(slides):
                    s["slide_no"] = idx + 1
        else:
            current = dict(slides[target_idx]) if target_idx is not None else {"slide_no": slide_no, "slide_title": f"Slide - {slide_no}", "description": "", "image_ids": [], "questions": []}
            current["slide_title"] = f"Slide - {slide_no}"
            if args.get("description") is not None:
                current["description"] = str(args["description"])
            if isinstance(args.get("image_ids"), list):
                merged_imgs = list(dict.fromkeys([*(current.get("image_ids") or []), *args["image_ids"]]))
                current["image_ids"] = merged_imgs if not args.get("replace_images") else list(args["image_ids"])

            new_qs = args.get("questions") or []
            if new_qs:
                if args.get("replace_questions"):
                    current["questions"] = list(new_qs)
                else:
                    existing_qs = list(current.get("questions") or [])
                    for nq in new_qs:
                        if not isinstance(nq, dict):
                            continue
                        nq_no = nq.get("question_no")
                        match_idx = (
                            next((i for i, q in enumerate(existing_qs) if q.get("question_no") == nq_no), None)
                            if nq_no is not None
                            else None
                        )
                        if match_idx is not None and nq_no <= len(existing_qs) and len(new_qs) == 1 and str(args.get("notes") or "").lower().find("append") == -1:
                            existing_qs[match_idx] = nq
                        else:
                            existing_qs.append(nq)
                    current["questions"] = existing_qs

            if target_idx is not None:
                slides[target_idx] = current
            else:
                slides.append(current)
                slides.sort(key=lambda s: int(s.get("slide_no") or 999))

        return self._stage_draft(
            {
                "target_id": "case_builder",
                "fields": {"slides": slides},
                "notes": str(args.get("notes") or f"Updated slide {slide_no}."),
            }
        )
