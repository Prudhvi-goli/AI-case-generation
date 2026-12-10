"""Shared cached resources and session thread helpers for multipage studio."""

from __future__ import annotations

import os
from pathlib import Path

import streamlit as st

from actions.local_targets import TargetManager
from core.storage import Storage


@st.cache_resource(max_entries=4)
def get_storage(db_override: str = "") -> Storage:
    """Create shared SQLite repository instance."""
    return Storage(Path(db_override) if db_override else None)


def get_studio_context() -> tuple[Storage, TargetManager, str]:
    """Return shared Storage, TargetManager, and active thread ID."""
    storage = get_storage(os.getenv("AI_POC_DB_PATH", "").strip())
    target_manager = TargetManager(storage)
    thread_id = st.session_state.get("active_thread_id")
    if not thread_id or not any(t["id"] == thread_id for t in storage.list_threads()):
        thread_id = storage.ensure_default_thread()
        st.session_state["active_thread_id"] = thread_id
    return storage, target_manager, thread_id
