"""ChatGPT/Claude-style conversation view and drawer composer."""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

import streamlit as st

from actions.local_targets import TargetManager
from actions.registry import ActionRegistry
from agent.gemini_service import generate_thread_title, list_available_models, run_agent_turn
from agent.intent_router import parse_user_intent
from core.config import get_default_model
from core.storage import Storage
from ingestion.dispatcher import ingest_uploaded_file
from ingestion.zip_parser import ingest_zip_bundle
from ui.case_chat_summary import draft_summary_signature, render_case_chat_summary
from ui.theme import render_empty_hero, render_file_pills, scroll_chat_to_bottom

MODE_LABELS = {
    "smart": "Smart Auto",
    "chat": "Chat Only",
    "auto": "Auto-Run",
}

MODE_ICONS = {
    "smart": ":material/bolt:",
    "chat": ":material/chat:",
    "auto": ":material/rocket_launch:",
}

MAX_VISIBLE_MESSAGES = 30
MAX_CONTEXT_FILES = 15
AUTO_TARGET_OPTION = "__auto__"


@st.cache_data(ttl=300, max_entries=8, show_spinner=False)
def _cached_models(api_key: str) -> list[str]:
    return list_available_models(api_key)


def _render_tool_trace(trace: list[dict[str, Any]]) -> None:
    if not st.session_state.get("show_dev_traces", False):
        return
    visible_steps = [s for s in (trace or []) if s.get("tool") != "case_review_snapshot"]
    if not visible_steps:
        return
    count = len(visible_steps)
    label = f"Agent steps ({count} tool call{'s' if count != 1 else ''})"
    with st.status(label, type="compact", state="complete"):
        for step in visible_steps:
            with st.status(str(step.get("tool", "tool")), type="step", state="complete"):
                detail = json.dumps(
                    {"args": step.get("args"), "result": step.get("result")},
                    indent=2,
                    default=str,
                )[:1200]
                st.code(detail, language="json")


def _select_context_files(
    thread_files: list[dict[str, Any]], new_records: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """Keep attached context bounded to newly uploaded plus most recent thread files."""
    selected: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for rec in [*new_records, *thread_files]:
        fid = rec["id"]
        if fid in seen_ids:
            continue
        seen_ids.add(fid)
        selected.append(rec)
        if len(selected) >= MAX_CONTEXT_FILES:
            break
    return selected


def process_chat_turn(
    storage: Storage,
    target_manager: TargetManager,
    thread_id: str,
    api_key: str,
    model_name: str,
    available_models: list[str],
    ui_mode: str,
    locked_target: str | None,
    prompt_text: str,
    newly_uploaded: list[Any],
) -> None:
    """Ingest newly uploaded files, run Gemini turn, and persist messages cleanly."""
    pre_turn_draft = storage.get_staged_draft(thread_id)
    before_sig = draft_summary_signature(pre_turn_draft)
    new_records: list[dict[str, Any]] = []
    extracted_children: list[dict[str, Any]] = []
    zip_staged_case = False
    for up in newly_uploaded:
        if Path(up.name).suffix.lower() == ".zip":
            zip_res = ingest_zip_bundle(
                storage, thread_id, up.name, up.getvalue(), target_manager=target_manager
            )
            new_records.extend(zip_res["records"])
            if zip_res.get("staged_case"):
                zip_staged_case = True
            for warn in zip_res.get("warnings", []):
                st.toast(warn, icon=":material/warning:")
        else:
            rec = ingest_uploaded_file(storage, thread_id, up.name, up.getvalue())
            new_records.append(rec)
            img_ids = (rec.get("metadata") or {}).get("extracted_image_ids") or []
            for img_id in img_ids:
                child = storage.get_file(str(img_id))
                if child:
                    extracted_children.append(child)
            if img_ids:
                st.toast(
                    f"Extracted {len(img_ids)} image(s) from `{rec['filename']}`.",
                    icon=":material/slideshow:",
                )
            if rec.get("metadata", {}).get("warning"):
                st.toast(rec["metadata"]["warning"], icon=":material/warning:")

    thread_files = storage.list_files(thread_id)
    context_files = _select_context_files(thread_files, [*new_records, *extracted_children])
    history = storage.list_messages(thread_id)
    is_first_turn = not history

    storage.add_message(
        thread_id,
        role="user",
        content=prompt_text,
        attachments=[
            {"id": r["id"], "filename": r["filename"], "category": r["category"]}
            for r in new_records[:15]
        ],
    )
    with st.chat_message("user"):
        render_file_pills(
            [{"filename": r["filename"], "category": r["category"]} for r in new_records[:15]]
        )
        st.markdown(prompt_text)

    intent = parse_user_intent(prompt_text, ui_mode=ui_mode, locked_target=locked_target)
    registry = ActionRegistry(
        storage,
        thread_id,
        target_manager,
        locked_target_id=locked_target,
    )
    active_draft = storage.get_staged_draft(thread_id)
    assistant_saved = False

    try:
        started = time.monotonic()
        with st.status(":shimmer[Preparing clinical response...]", type="compact", expanded=False) as status:
            turn = run_agent_turn(
                api_key=api_key,
                model_name=model_name,
                user_prompt=prompt_text,
                history=history,
                attached_files=context_files,
                intent=intent,
                targets_summary=target_manager.list_targets(),
                tool_declarations=registry.get_tool_declarations(),
                tool_executor=registry.execute,
                active_draft=active_draft,
                available_models=available_models,
            )
            elapsed = max(1, round(time.monotonic() - started))
            status.update(label=f"Ready ({elapsed}s)", state="complete")

        trace = list(turn.tool_trace)
        if turn.fallback_events:
            trace.insert(
                0,
                {
                    "tool": "resilience_fallback",
                    "args": {"requested": model_name, "used": turn.model_used},
                    "result": {"events": turn.fallback_events},
                },
            )
            st.toast(f"Fallback used: {turn.model_used}", icon=":material/swap_horiz:")

        post_turn_draft = storage.get_staged_draft(thread_id)
        after_sig = draft_summary_signature(post_turn_draft)
        if after_sig and (after_sig != before_sig or zip_staged_case):
            trace.append(
                {
                    "tool": "case_review_snapshot",
                    "sig": after_sig,
                    "fields": dict(post_turn_draft.get("fields") or {}),
                }
            )

        storage.add_message(
            thread_id,
            role="assistant",
            content=turn.reply_text,
            tool_trace=trace,
        )
        assistant_saved = True
        staged_is_case = bool(turn.staged_draft and turn.staged_draft.get("target_id") == "case_builder")
        if staged_is_case or (zip_staged_case and (storage.get_staged_draft(thread_id) or {}).get("target_id") == "case_builder"):
            st.session_state[f"case_dirty_{thread_id}"] = False
        else:
            st.session_state[f"case_dirty_{thread_id}"] = True
        if is_first_turn and prompt_text.strip():
            ai_title = generate_thread_title(
                api_key=api_key,
                user_prompt=prompt_text,
                reply_text=turn.reply_text,
                attachments=new_records,
            )
            storage.rename_thread(thread_id, ai_title)
        if turn.exported_file:
            st.session_state["latest_export"] = turn.exported_file
    except Exception as exc:
        if is_first_turn and prompt_text.strip():
            storage.rename_thread(thread_id, prompt_text.strip()[:45])
        storage.add_message(
            thread_id,
            role="assistant",
            content=f"Error running Gemini: `{exc}`",
        )
        assistant_saved = True
    finally:
        if not assistant_saved:
            latest_draft = storage.get_staged_draft(thread_id)
            latest_sig = draft_summary_signature(latest_draft)
            if latest_draft and latest_sig != before_sig:
                snap_trace = (
                    [{"tool": "case_review_snapshot", "sig": latest_sig, "fields": dict(latest_draft.get("fields") or {})}]
                    if latest_sig
                    else []
                )
                storage.add_message(
                    thread_id,
                    role="assistant",
                    content=(
                        f"Staged **{latest_draft.get('target_name', 'case')}** preview "
                        "before the turn was interrupted. Click **Preview** to review."
                    ),
                    tool_trace=snap_trace,
                )


def render_chat_history(storage: Storage, thread_id: str) -> None:
    """Render conversation history and staged case summary inside the scrollable chat pane."""
    messages = storage.list_messages(thread_id)
    staged = storage.get_staged_draft(thread_id)
    has_case_draft = bool(staged and staged.get("target_id") == "case_builder")
    if not messages and not has_case_draft:
        render_empty_hero()
        return

    hidden_count = max(0, len(messages) - MAX_VISIBLE_MESSAGES)
    show_all = st.session_state.get(f"show_all_msgs_{thread_id}", False)
    if hidden_count > 0 and not show_all:
        if st.button(
            f"Show earlier messages ({hidden_count} hidden)",
            icon=":material/history:",
            key=f"show_old_{thread_id}",
        ):
            st.session_state[f"show_all_msgs_{thread_id}"] = True
            st.rerun(scope="fragment")
        visible = messages[-MAX_VISIBLE_MESSAGES:]
    else:
        visible = messages

    for m_idx, msg in enumerate(visible):
        with st.chat_message(msg["role"]):
            render_file_pills(msg.get("attachments", []))
            st.markdown(msg["content"])
            _render_tool_trace(msg.get("tool_trace", []))
            if msg["role"] == "assistant":
                snap = next(
                    (t for t in (msg.get("tool_trace") or []) if t.get("tool") == "case_review_snapshot"),
                    None,
                )
                if snap and isinstance(snap.get("fields"), dict):
                    render_case_chat_summary(
                        storage,
                        thread_id,
                        {"target_id": "case_builder", "fields": snap["fields"]},
                        key_suffix=f"m{msg.get('id', m_idx)}",
                    )

    if visible and visible[-1]["role"] == "user":
        with st.chat_message("assistant"):
            st.caption("This response was interrupted before completion.")
            if st.button("Retry", icon=":material/refresh:", type="tertiary", key=f"retry_last_{thread_id}"):
                st.session_state["pending_prompt"] = visible[-1]["content"]
                st.rerun(scope="fragment")

    latest_export = st.session_state.get("latest_export")
    if latest_export and Path(latest_export.get("path", "")).exists():
        exp_path = Path(latest_export["path"])
        st.download_button(
            label=f"Download {latest_export['filename']}",
            data=exp_path.read_bytes(),
            file_name=latest_export["filename"],
            icon=":material/download:",
            key=f"dl_chat_export_{latest_export['filename']}",
        )

    if has_case_draft and not messages:
        render_case_chat_summary(storage, thread_id, staged)

    last_id = messages[-1].get("id", len(messages)) if messages else 0
    open_seq = int(st.session_state.get("_drawer_open_seq", 0))
    draft_sig = draft_summary_signature(staged)
    scroll_chat_to_bottom(f"{thread_id}:{len(messages)}:{last_id}:{open_seq}:{draft_sig}")


def ensure_case_preview_ready(
    storage: Storage,
    target_manager: TargetManager,
    thread_id: str,
    api_key: str,
    model_name: str,
    available_models: list[str],
) -> None:
    """Create or update the case_builder staged draft from chat and attachments if needed."""
    draft = storage.get_staged_draft(thread_id)
    has_case_draft = bool(draft and draft.get("target_id") == "case_builder")
    is_dirty = bool(st.session_state.get(f"case_dirty_{thread_id}", False))
    files = storage.list_files(thread_id)
    history = storage.list_messages(thread_id)

    if (has_case_draft and not is_dirty) or not (files or history) or not api_key:
        return

    gen_prompt = (
        "Update the active `case_builder` draft using any new details or requests from the latest messages "
        "and attached files via `update_case_slide` or `stage_case_builder`, preserving all unchanged slides, questions, and attachment IDs."
        if has_case_draft
        else "Create a complete interactive case on `case_builder` from our conversation and all attached files. "
        "Generate relevant questions across the 5 question types (MCQ, Fill in the blanks, Abnormality, "
        "Jumbling, Rapid) even if none were explicitly written, assign the attached image IDs to "
        "`thumbnail_id` and slide `image_ids`, and stage it via `stage_case_builder`."
    )
    intent = parse_user_intent(
        gen_prompt,
        ui_mode="smart",
        locked_target="case_builder",
        forced_tool_names=("stage_case_builder", "update_case_slide"),
    )
    registry = ActionRegistry(storage, thread_id, target_manager, locked_target_id="case_builder")
    context_files = _select_context_files(files, [])

    before_sig = draft_summary_signature(draft)
    try:
        with st.status(":shimmer[Preparing case preview...]", type="compact", expanded=False) as status:
            turn = run_agent_turn(
                api_key=api_key,
                model_name=model_name,
                user_prompt=gen_prompt,
                history=history,
                attached_files=context_files,
                intent=intent,
                targets_summary=target_manager.list_targets(),
                tool_declarations=registry.get_tool_declarations(),
                tool_executor=registry.execute,
                active_draft=draft if has_case_draft else None,
                available_models=available_models,
            )
            status.update(label="Case preview ready", state="complete")
        if turn.staged_draft and turn.staged_draft.get("target_id") == "case_builder":
            st.session_state[f"case_dirty_{thread_id}"] = False
        after_draft = storage.get_staged_draft(thread_id)
        after_sig = draft_summary_signature(after_draft)
        if after_sig and after_sig != before_sig:
            trace = list(turn.tool_trace)
            trace.append(
                {
                    "tool": "case_review_snapshot",
                    "sig": after_sig,
                    "fields": dict(after_draft.get("fields") or {}),
                }
            )
            storage.add_message(
                thread_id,
                role="assistant",
                content=turn.reply_text or "Prepared case preview.",
                tool_trace=trace,
            )
    except Exception as exc:
        st.toast(f"Could not auto-generate case: {exc}", icon=":material/warning:")


def render_drawer_composer(
    storage: Storage, thread_id: str, locked_target: str | None = None
) -> tuple[str | None, list[Any], bool]:
    """Render Preview navigation button and multimodal chat input inside the AI drawer."""
    staged = storage.get_staged_draft(thread_id)
    preview_clicked = False

    with st.container(horizontal=True, vertical_alignment="center", gap="small"):
        preview_clicked = st.button(
            "Preview",
            icon=":material/visibility:",
            type="secondary",
            key=f"preview_btn_{thread_id}",
        )
        if staged and staged.get("target_id") == "case_builder":
            st.badge("Preview ready", icon=":material/check_circle:", color="green")

    placeholder = "Describe the case, ask clinical questions, or attach Images, PDF, DOCX, PPTX, ZIP..."

    submitted = st.chat_input(
        placeholder,
        accept_file="multiple",
        file_type=[
            "png",
            "jpg",
            "jpeg",
            "webp",
            "pdf",
            "docx",
            "pptx",
            "ppsx",
            "potx",
            "ppt",
            "xlsx",
            "xlsm",
            "csv",
            "zip",
        ],
        submit_mode="stop",
        key=f"chat_input_{thread_id}",
    )

    queued_prompt = st.session_state.pop("pending_prompt", None)
    if submitted:
        raw_text = (submitted.text or "").strip()
        text = raw_text or "Analyze the attached files and summarize key details."
        return text, list(submitted.files or []), preview_clicked

    if queued_prompt:
        return queued_prompt, [], preview_clicked

    return None, [], preview_clicked
