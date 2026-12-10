"""Dedicated page for workspace action audit history and rollback."""

from __future__ import annotations

import streamlit as st

from ui.context import get_studio_context
from ui.workbench_view import render_audit_page

storage, target_manager, _ = get_studio_context()
st.subheader("Audit & rollback", anchor=False, icon=":material/history:")
st.caption("Inspect executed actions and revert any change in one click.")
render_audit_page(storage, target_manager)
