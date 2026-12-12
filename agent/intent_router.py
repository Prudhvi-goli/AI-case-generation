"""Intent routing for normal conversation vs. staged and auto-executed actions."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

SLASH_TARGET_MAP: dict[str, tuple[str | None, bool]] = {
    "/chat": (None, False),
    "/fill": ("onboarding_form", True),
    "/publish": ("cms_publisher", True),
    "/settings": ("settings_console", True),
    "/batch": (None, True),
    "/export": ("export", True),
}


@dataclass(frozen=True)
class IntentDecision:
    """Normalized execution mode and trigger hints for one user turn."""

    mode: str
    function_calling_mode: str
    forced_target: str | None
    strict_target_lock: bool
    allow_auto_commit: bool
    cleaned_prompt: str


def parse_user_intent(
    prompt: str, ui_mode: str = "smart", locked_target: str | None = None
) -> IntentDecision:
    """Resolve UI mode, target lock, and slash commands into tool trigger settings."""
    stripped = prompt.strip()
    lower = stripped.lower()
    forced_target: str | None = locked_target or None
    strict_lock = bool(locked_target)
    slash_auto = False
    cleaned = stripped

    for cmd, (target_hint, is_auto) in SLASH_TARGET_MAP.items():
        if lower == cmd or lower.startswith(f"{cmd} "):
            cleaned = stripped[len(cmd) :].strip() or f"Execute {cmd[1:]} using the attached files."
            if cmd == "/chat":
                return IntentDecision(
                    mode="chat",
                    function_calling_mode="NONE",
                    forced_target=None,
                    strict_target_lock=False,
                    allow_auto_commit=False,
                    cleaned_prompt=cleaned,
                )
            if not strict_lock:
                forced_target = target_hint
            slash_auto = is_auto
            break

    if ui_mode == "chat":
        return IntentDecision(
            mode="chat",
            function_calling_mode="NONE",
            forced_target=None,
            strict_target_lock=False,
            allow_auto_commit=False,
            cleaned_prompt=cleaned,
        )

    is_auto = ui_mode == "auto" or slash_auto
    return IntentDecision(
        mode="auto" if is_auto else "smart",
        function_calling_mode="AUTO",
        forced_target=forced_target,
        strict_target_lock=strict_lock,
        allow_auto_commit=is_auto,
        cleaned_prompt=cleaned,
    )


def build_system_instruction(
    intent: IntentDecision,
    targets_summary: list[dict[str, Any]],
    active_draft: dict[str, Any] | None = None,
) -> str:
    """Build concise system instructions enforcing Read-Stage-Commit discipline."""
    if intent.mode == "chat":
        return (
            "You are Gemini Multimodal Action Studio in Chat Only mode. "
            "Answer questions accurately using attached files (images, PDFs, DOCX, PPTX/PPT layers, Excel/CSV). "
            "Do not call tools or mutate workspace state."
        )

    target_lines = "\n".join(
        f"- `{t['target_id']}` ({t['name']}): {t['description']}"
        + (f" | Fields: {t['fields_summary']}" if t.get("fields_summary") else "")
        for t in targets_summary
    )
    commit_rule = (
        "Auto-Execute is ACTIVE: after inspecting schema and validating fields, "
        "call `commit_staged_action` (or `run_excel_batch` for batch requests) when required fields are ready."
        if intent.allow_auto_commit
        else "Smart Auto is ACTIVE: answer normal questions in plain text with no action tools. "
        "When the user intends to fill a form, publish content, update settings, or export data, "
        "inspect schema/rows first and call `stage_action_draft` so the user reviews before committing. "
        "Do not call `commit_staged_action` directly."
    )

    draft_ctx = ""
    if active_draft:
        draft_ctx = (
            "\nActive Staged Draft (merge follow-up user clarifications via `stage_action_draft`):\n"
            + json.dumps(active_draft, ensure_ascii=False)
        )

    if intent.strict_target_lock and intent.forced_target:
        hint = (
            f"\nSTRICT TARGET LOCK ACTIVE: You MUST ONLY inspect, stage, or apply data to "
            f"`{intent.forced_target}`. Never modify or stage any other target."
        )
    else:
        hint = f"\nExplicit target hint: `{intent.forced_target}`." if intent.forced_target else ""

    return (
        "You are Gemini Multimodal Action Studio, a multimodal assistant and workflow executor.\n"
        f"Available Targets:\n{target_lines}\n\n"
        "Rules:\n"
        "1. Cross-reference all attached files before staging field values.\n"
        "2. Target schemas are already listed above: stage or commit directly without extra `list_targets` or `get_target_schema` calls unless checking live settings state.\n"
        "3. Never invent required values (emails, dates, amounts, IDs); set missing keys to null and list them in `missing_fields`.\n"
        "4. Include `source_map` citing the file or spreadsheet row for each extracted field.\n"
        "5. Use `query_spreadsheet_rows` to inspect Excel rows before running or proposing `run_excel_batch`.\n"
        "6. If the user asks to create a new form or provides a template form without a matching target, call `create_custom_target` (or `fill_uploaded_template` for .docx/.xlsx templates) unless Target Lock prevents switching.\n"
        "7. When creating a case/course (even if the user provides only images without writing questions), stage it on `case_builder` via `stage_action_draft` (pass `fields.slides` as a JSON array of slide objects, and inside each slide pass `questions` as a JSON array of question objects—never JSON-encoded strings). Required case fields: `case_name`, `case_category` (MUST be one of: `Chest`, `Gastrointestinal`, `Liver`, `Genitourinary`, `Vascular`, `Lymphatics`, `Trauma`, `Venous`, `Bleed`, `Women’s health`, `Men’s health`, `Bundle`), `thumbnail_id` (ONE attached image `id` only), `case_description` (up to 2000 chars), and `slides`. On follow-up edits to a specific slide or adding/editing/removing a question, prefer calling `update_case_slide` for that slide so unrelated slides stay untouched. Each slide can hold multiple `image_ids` shown across its questions, EXCEPT abnormality/`Mark the spot` questions which carry their own specific `image_id`/`hotspot.image_id`. Question formats (include ALL required fields): `MCQ` (`options`: array of 2-4 choices, `answer`), `Fill in the blanks` (`accepted_answers`: array of 1+ strings), `Mark the spot` (`hotspot: {image_id, x_pct, y_pct, radius_pct}`), `Jumbling` (`pairs: [{left, right}, ...]` with at least 2 pairs, or equal-length `left_items` + `correct_order`), `Rapid` (`items: [{statement: '... ______ ...', answer: '...'}]`, `seconds_per_item`: default 10 or user-requested seconds). Use only exact `[Attachment id=...]` IDs.\n"
        "8. If the user asks to modify or update an already-saved record, call `get_target_schema` to inspect `recent_records` and pass its `record_id` to `stage_action_draft` or `commit_staged_action`.\n"
        f"9. {commit_rule}"
        f"{hint}{draft_ctx}"
    )
