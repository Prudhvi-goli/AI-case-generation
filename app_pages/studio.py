"""Main Case Studio page with Create case with AI drawer and full-page Case Preview."""

from __future__ import annotations

import streamlit as st

from actions.local_targets import TargetManager
from core.config import get_default_model, resolve_api_key
from core.storage import Storage
from ui.chat_view import (
    _cached_models,
    ensure_case_preview_ready,
    process_chat_turn,
    render_chat_history,
    render_drawer_composer,
)
from ui.context import get_studio_context
from ui.preview_view import render_case_preview_page


def _close_ai_drawer() -> None:
    st.session_state["ai_drawer_open"] = False
    st.session_state["_drawer_was_open"] = False


@st.dialog(
    "Create case with AI",
    position="right",
    width="medium",
    icon=":material/auto_awesome:",
    on_dismiss=_close_ai_drawer,
)
def _open_ai_chat_drawer(
    storage: Storage,
    target_manager: TargetManager,
    thread_id: str,
    api_key: str,
    selected_model: str,
    models: list[str],
    selected_mode: str,
    locked_target: str | None,
) -> None:
    chat_slot = st.container(border=False, key="chat_pane")
    with chat_slot:
        render_chat_history(storage, thread_id)

    with st.container(border=False, key="drawer_composer", gap="xsmall"):
        prompt_text, uploaded_files, preview_clicked = render_drawer_composer(
            storage, thread_id, locked_target
        )

    if preview_clicked:
        with chat_slot:
            ensure_case_preview_ready(
                storage,
                target_manager,
                thread_id,
                api_key,
                selected_model,
                models,
            )
        st.session_state["active_view"] = "preview"
        st.session_state["ai_drawer_open"] = False
        st.rerun()

    if prompt_text is not None:
        with chat_slot:
            process_chat_turn(
                storage,
                target_manager,
                thread_id,
                api_key,
                selected_model,
                models,
                selected_mode,
                locked_target,
                prompt_text,
                uploaded_files,
            )
        st.rerun(scope="fragment")


storage, target_manager, thread_id = get_studio_context()
api_key = resolve_api_key(st.session_state.get("session_gemini_key", ""))
models = _cached_models(api_key)
default_model = get_default_model()

selected_model = st.session_state.get("selected_gemini_model")
if not selected_model or selected_model not in models:
    selected_model = default_model if default_model in models else models[0]
    st.session_state["selected_gemini_model"] = selected_model

selected_mode = st.session_state.get("selected_ui_mode", "smart")
raw_lock = st.session_state.get("selected_target_lock", "__auto__")
locked_target = None if raw_lock == "__auto__" else raw_lock

if st.session_state.get("active_view", "studio") == "preview":
    render_case_preview_page(storage, target_manager, thread_id)
else:
    st.space("large")
    with st.container(horizontal_alignment="center"):
        with st.container(border=True, width=560, gap="medium"):
            st.subheader("Create a new case", anchor=False, text_alignment="center")
            st.markdown(
                ":gray[Start a new case manually or open the AI assistant drawer to chat and attach files.]",
                text_alignment="center",
            )
            with st.container(horizontal=True, horizontal_alignment="center", gap="medium"):
                if st.button(
                    "Create case with AI",
                    icon=":material/auto_awesome:",
                    type="primary",
                    key="create_case_ai_btn",
                ):
                    st.session_state["ai_drawer_open"] = True
                st.button(
                    "Create case",
                    icon=":material/add_box:",
                    disabled=True,
                    help="Manual case creation is not enabled yet.",
                    key="create_case_btn",
                )

    if st.session_state.get("ai_drawer_open", False) and not st.session_state.pop("_opening_dev_drawer", False):
        if not st.session_state.get("_drawer_was_open"):
            st.session_state["_drawer_open_seq"] = int(st.session_state.get("_drawer_open_seq", 0)) + 1
            st.session_state["_drawer_was_open"] = True
        _open_ai_chat_drawer(
            storage,
            target_manager,
            thread_id,
            api_key,
            selected_model,
            models,
            selected_mode,
            locked_target,
        )
    else:
        st.session_state["_drawer_was_open"] = False
