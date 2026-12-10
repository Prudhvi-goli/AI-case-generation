"""Dedicated page for uploading templates and building custom form schemas."""

from __future__ import annotations

import streamlit as st

from ui.context import get_studio_context
from ui.workbench_view import render_custom_builder_page

storage, _, thread_id = get_studio_context()
st.subheader("Templates & custom forms", anchor=False, icon=":material/build:")
st.caption("Generate target schemas from .docx/.xlsx/.csv templates or define custom form fields.")
render_custom_builder_page(storage, thread_id)
