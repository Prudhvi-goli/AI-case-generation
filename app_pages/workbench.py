"""Dedicated Action Workbench page for reviewing, editing, and applying staged drafts."""

from __future__ import annotations

import streamlit as st

from ui.context import get_studio_context
from ui.workbench_view import render_staged_workbench

storage, target_manager, thread_id = get_studio_context()
st.subheader("Action workbench", anchor=False, icon=":material/bolt:")
st.caption("Review extracted fields, check provenance, and approve or export staged actions.")
render_staged_workbench(storage, target_manager, thread_id)
