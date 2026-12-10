"""Dedicated page for CMS articles and published content."""

from __future__ import annotations

import streamlit as st

from ui.context import get_studio_context
from ui.workbench_view import render_cms_page

storage, target_manager, _ = get_studio_context()
st.subheader("CMS articles", anchor=False, icon=":material/article:")
st.caption("Review drafted and published CMS posts generated from your files.")
render_cms_page(storage, target_manager)
