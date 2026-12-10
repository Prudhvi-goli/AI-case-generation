"""Clean, single-pane ChatGPT/Claude-style Studio chat page."""

from __future__ import annotations

import streamlit as st

from core.config import get_default_model, resolve_api_key
from ui.chat_view import (
    _cached_models,
    process_chat_turn,
    render_bottom_composer,
    render_chat_history,
)
from ui.context import get_studio_context

PANE_HEIGHT = 480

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

prompt_text, uploaded_files = render_bottom_composer(storage, thread_id, locked_target)
staged = storage.get_staged_draft(thread_id)

with st.container(key="studio_workspace"):
    with st.container(height=PANE_HEIGHT, border=False, key="chat_pane"):
        if staged:
            st.info(
                f"Staged draft ready for **{staged.get('target_name', staged.get('target_id', 'target'))}** — "
                "open **Forms → Review** in the top navigation bar to review and approve.",
                icon=":material/bolt:",
            )
        render_chat_history(storage, thread_id)
        if prompt_text is not None:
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
            st.rerun()
