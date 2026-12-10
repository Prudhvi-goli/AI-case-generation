"""Dedicated Forms page with Review, Saved (printed) forms, and Audit tabs."""

from __future__ import annotations

import streamlit as st

from ui.context import get_studio_context
from ui.workbench_view import render_audit_page, render_forms_page, render_staged_workbench

storage, target_manager, thread_id = get_studio_context()
st.subheader("Forms", anchor=False, icon=":material/assignment:")

tab_key = f"forms_tabs_{thread_id}"
if pending_tab := st.session_state.pop("pending_forms_tab", None):
    st.session_state[tab_key] = pending_tab

tab_review, tab_saved, tab_audit = st.tabs(
    ["Review", "Saved", "Audit"],
    on_change="rerun",
    key=tab_key,
)

if tab_review.open:
    with tab_review:
        render_staged_workbench(storage, target_manager, thread_id)
if tab_saved.open:
    with tab_saved:
        render_forms_page(storage, target_manager)
if tab_audit.open:
    with tab_audit:
        render_audit_page(storage, target_manager)
