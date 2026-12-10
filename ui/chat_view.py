"""ChatGPT/Claude-style conversation view, locked top toolbar, and pinned bottom composer."""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

import streamlit as st

from actions.local_targets import TargetManager
from actions.registry import ActionRegistry
from agent.gemini_service import list_available_models, run_agent_turn
from agent.intent_router import parse_user_intent
from core.config import get_default_model
from core.storage import Storage
from ingestion.dispatcher import ingest_uploaded_file
from ui.theme import render_empty_hero, render_file_pills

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

STARTER_RECIPES = [
    ("Fill onboarding form", ":material/assignment:", "Read the attached invoice PDF and partner badge image, then fill the onboarding form."),
    ("Run Excel batch", ":material/table_chart:", "Use `run_excel_batch` on the Vendors sheet of the attached Excel file into `onboarding_form`."),
]

MAX_VISIBLE_MESSAGES = 30
MAX_CONTEXT_FILES = 5
AUTO_TARGET_OPTION = "__auto__"


@st.cache_data(ttl=300, max_entries=8, show_spinner=False)
def _cached_models(api_key: str) -> list[str]:
    return list_available_models(api_key)


def render_toolbar(
    storage: Storage, target_manager: TargetManager, thread_id: str, api_key: str
) -> tuple[str, list[str], str, str | None]:
    """Render fixed top bar with model, execution mode, target lock, and vault status."""
    models = _cached_models(api_key)
    default_model = get_default_model()
    if (
        "selected_gemini_model" not in st.session_state
        or st.session_state["selected_gemini_model"] not in models
    ):
        st.session_state["selected_gemini_model"] = (
            default_model if default_model in models else models[0]
        )

    st.session_state.setdefault("selected_ui_mode", "smart")

    targets = target_manager.list_targets()
    lock_options = [AUTO_TARGET_OPTION] + [t["target_id"] for t in targets]
    lock_labels = {AUTO_TARGET_OPTION: "Target: Auto (all)"} | {
        t["target_id"]: f"Target: {t['name']}" for t in targets
    }
    if (
        "selected_target_lock" not in st.session_state
        or st.session_state["selected_target_lock"] not in lock_options
    ):
        st.session_state["selected_target_lock"] = AUTO_TARGET_OPTION

    file_count = len(storage.list_files(thread_id))

    with st.container(border=True, key="top_navbar"):
        with st.container(horizontal=True, vertical_alignment="center", horizontal_alignment="distribute"):
            selected_model = st.selectbox(
                "Gemini model",
                options=models,
                format_func=lambda m: f"Model: {m}",
                label_visibility="collapsed",
                key="selected_gemini_model",
            )
            selected_mode = st.segmented_control(
                "Execution mode",
                options=list(MODE_LABELS.keys()),
                format_func=lambda k: f"{MODE_ICONS[k]} {MODE_LABELS[k]}",
                label_visibility="collapsed",
                required=True,
                key="selected_ui_mode",
            )
            selected_lock = st.selectbox(
                "Target lock",
                options=lock_options,
                format_func=lambda k: lock_labels.get(k, k),
                label_visibility="collapsed",
                key="selected_target_lock",
            )
            st.badge(
                f"Vault: {file_count}",
                icon=":material/folder_open:",
                color="gray",
            )

    effective_mode = selected_mode if selected_mode in MODE_LABELS else "smart"
    locked_target = None if selected_lock == AUTO_TARGET_OPTION else selected_lock
    return selected_model, models, effective_mode, locked_target


def _render_tool_trace(trace: list[dict[str, Any]]) -> None:
    if not trace:
        return
    count = len(trace)
    label = f"Agent steps ({count} tool call{'s' if count != 1 else ''})"
    with st.status(label, type="compact", state="complete"):
        for step in trace:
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
    new_records: list[dict[str, Any]] = []
    for up in newly_uploaded:
        rec = ingest_uploaded_file(storage, thread_id, up.name, up.getvalue())
        new_records.append(rec)
        if rec.get("metadata", {}).get("warning"):
            st.toast(rec["metadata"]["warning"], icon=":material/warning:")

    thread_files = storage.list_files(thread_id)
    context_files = _select_context_files(thread_files, new_records)
    history = storage.list_messages(thread_id)
    if not history and prompt_text.strip():
        storage.rename_thread(thread_id, prompt_text.strip()[:45])

    storage.add_message(
        thread_id,
        role="user",
        content=prompt_text,
        attachments=[
            {"id": r["id"], "filename": r["filename"], "category": r["category"]}
            for r in new_records
        ],
    )
    with st.chat_message("user"):
        render_file_pills(
            [{"filename": r["filename"], "category": r["category"]} for r in new_records]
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

    try:
        started = time.monotonic()
        with st.status(f":shimmer[Running with {model_name}...]", type="compact", expanded=False) as status:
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
            status.update(label=f"Completed in {elapsed}s", state="complete")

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

        storage.add_message(
            thread_id,
            role="assistant",
            content=turn.reply_text,
            tool_trace=trace,
        )
        if turn.exported_file:
            st.session_state["latest_export"] = turn.exported_file
    except Exception as exc:
        storage.add_message(
            thread_id,
            role="assistant",
            content=f"Error running Gemini: `{exc}`",
        )


def render_chat_history(storage: Storage, thread_id: str) -> None:
    """Render conversation history and starter recipes inside the scrollable chat pane."""
    messages = storage.list_messages(thread_id)
    if not messages:
        render_empty_hero()
        st.caption("Quick start recipes (load Demo Sample Pack in sidebar or attach your own files):")
        with st.container(horizontal=True):
            for idx, (label, icon, recipe_prompt) in enumerate(STARTER_RECIPES):
                if st.button(label, icon=icon, key=f"recipe_{thread_id}_{idx}"):
                    st.session_state["pending_prompt"] = recipe_prompt
                    st.rerun()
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
            st.rerun()
        visible = messages[-MAX_VISIBLE_MESSAGES:]
    else:
        visible = messages

    for msg in visible:
        with st.chat_message(msg["role"]):
            render_file_pills(msg.get("attachments", []))
            st.markdown(msg["content"])
            _render_tool_trace(msg.get("tool_trace", []))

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


def render_bottom_composer(
    storage: Storage, thread_id: str, locked_target: str | None = None
) -> tuple[str | None, list[Any]]:
    """Render pinned bottom quick triggers and multimodal chat input outside columns."""
    quick_slot = st.bottom.empty()
    placeholder = (
        f"Message Gemini (locked to {locked_target}) or attach files..."
        if locked_target
        else "Message Gemini or attach Images, PDF, DOCX, Excel (/fill, /publish, /settings, /batch)..."
    )
    submitted = st.chat_input(
        placeholder,
        accept_file="multiple",
        file_type=["png", "jpg", "jpeg", "webp", "pdf", "docx", "xlsx", "xlsm", "csv"],
        submit_mode="stop",
        key=f"chat_input_{thread_id}",
    )

    queued_prompt = st.session_state.pop("pending_prompt", None)
    if submitted:
        text = (submitted.text or "").strip() or "Analyze the attached files and summarize key details."
        return text, list(submitted.files or [])

    if queued_prompt:
        return queued_prompt, []

    if storage.list_files(thread_id):
        with quick_slot.container():
            with st.container(horizontal=True, wrap=False, gap="xsmall"):
                if locked_target:
                    if st.button(
                        f"Fill {locked_target}",
                        icon=":material/lock:",
                        type="primary",
                        key=f"qa_{thread_id}_locked",
                    ):
                        st.session_state["pending_prompt"] = (
                            f"/fill Using the attached source files, fill ONLY `{locked_target}`."
                        )
                        st.rerun()
                else:
                    actions = [
                        (
                            "Fill Form",
                            ":material/assignment:",
                            "Using the attached files, select the best matching form target and stage the extracted fields.",
                        ),
                        ("Batch Excel", ":material/table_chart:", "/batch Process all rows from the attached Excel into onboarding_form."),
                    ]
                    for label, icon, cmd in actions:
                        if st.button(label, icon=icon, key=f"qa_{thread_id}_{label}"):
                            st.session_state["pending_prompt"] = cmd
                            st.rerun()

    return None, []
