"""Main Streamlit entrypoint with top navigation, left thread sidebar, and right developer drawer."""

from __future__ import annotations

from pathlib import Path

import streamlit as st

from actions.local_targets import TargetManager
from core.config import get_default_model, resolve_api_key
from core.storage import Storage
from ui.chat_view import AUTO_TARGET_OPTION, MODE_ICONS, MODE_LABELS, _cached_models
from ui.context import get_studio_context
from ui.samples import load_sample_pack
from ui.theme import CATEGORY_ICONS, inject_viewport_lock_css

st.set_page_config(
    page_icon=":material/auto_awesome:",
    layout="wide",
    initial_sidebar_state="expanded",
)


def _init_control_defaults(target_manager: TargetManager) -> tuple[list[str], list[str], dict[str, str], str]:
    resolved_key = resolve_api_key(st.session_state.get("session_gemini_key", ""))
    models = _cached_models(resolved_key)
    default_model = get_default_model()
    if (
        "selected_gemini_model" not in st.session_state
        or st.session_state["selected_gemini_model"] not in models
    ):
        st.session_state["selected_gemini_model"] = (
            default_model if default_model in models else models[0]
        )
    st.session_state.setdefault("selected_ui_mode", "smart")

    targets = [t for t in target_manager.list_targets() if t["target_type"] == "form"]
    lock_options = [AUTO_TARGET_OPTION] + [t["target_id"] for t in targets]
    lock_labels = {AUTO_TARGET_OPTION: "Auto (all forms)"} | {
        t["target_id"]: f"Only: {t['name']}" for t in targets
    }
    if (
        "selected_target_lock" not in st.session_state
        or st.session_state["selected_target_lock"] not in lock_options
    ):
        st.session_state["selected_target_lock"] = AUTO_TARGET_OPTION
    return models, lock_options, lock_labels, resolved_key


@st.dialog("Developer & Settings", position="right", width="small", icon=":material/tune:")
def _open_developer_drawer(target_manager: TargetManager) -> None:
    models, lock_options, lock_labels, _ = _init_control_defaults(target_manager)
    st.caption("Model & Execution")
    st.selectbox(
        "Gemini model",
        options=models,
        key="selected_gemini_model",
    )
    st.segmented_control(
        "Execution mode",
        options=list(MODE_LABELS.keys()),
        format_func=lambda k: f"{MODE_ICONS[k]} {MODE_LABELS[k]}",
        required=True,
        key="selected_ui_mode",
    )
    st.selectbox(
        "Target lock",
        options=lock_options,
        format_func=lambda k: lock_labels.get(k, k),
        key="selected_target_lock",
    )

    st.caption("Gemini API key")
    session_key = st.text_input(
        "GEMINI_API_KEY",
        value=st.session_state.get("session_gemini_key", ""),
        type="password",
        placeholder="Paste key or set in .env / secrets",
        label_visibility="collapsed",
        key="api_key_input",
    )
    st.session_state["session_gemini_key"] = session_key
    if resolve_api_key(session_key):
        st.badge("API key ready", icon=":material/key:", color="green")
    else:
        st.warning("Add `GEMINI_API_KEY` in `.env` or above.")

    st.caption("Form Targets (MCP-Ready)")
    for target in [t for t in target_manager.list_targets() if t["target_type"] == "form"]:
        tag = "Custom" if target["is_custom"] else "Built-in"
        st.caption(f"• **{target['name']}** (`{tag}`)")


def _render_left_threads_sidebar(storage: Storage, thread_id: str) -> None:
    with st.sidebar:
        st.markdown("### Chats & Vault")
        if st.button(
            "New chat thread",
            icon=":material/edit_square:",
            width="stretch",
            type="primary",
            key="new_thread_btn",
        ):
            new_id = storage.create_thread("New Workspace Thread")
            st.session_state["active_thread_id"] = new_id
            st.rerun()

        threads = storage.list_threads()
        st.caption("Recent threads")
        with st.container(gap=None):
            for th in threads[:15]:
                is_active = th["id"] == thread_id
                label = f"**{th['title'][:30]}**" if is_active else th["title"][:30]
                with st.container(horizontal=True, horizontal_alignment="distribute", vertical_alignment="center"):
                    if st.button(
                        label,
                        type="tertiary",
                        wrap=False,
                        key=f"th_{th['id']}",
                    ):
                        st.session_state["active_thread_id"] = th["id"]
                        st.rerun()
                    if len(threads) > 1:
                        if st.button(
                            "",
                            icon=":material/delete:",
                            type="tertiary",
                            key=f"del_th_{th['id']}",
                        ):
                            storage.delete_thread(th["id"])
                            if st.session_state.get("active_thread_id") == th["id"]:
                                st.session_state["active_thread_id"] = storage.ensure_default_thread()
                            st.rerun()

        st.caption("Demo & File Vault")
        if st.button("Load Demo Sample Pack", icon=":material/inventory_2:", width="stretch", key="load_samples_btn"):
            added = load_sample_pack(storage, thread_id)
            st.toast(f"Loaded {len(added)} sample file(s) into File Vault.", icon=":material/inventory_2:")
            st.rerun()

        files = storage.list_files(thread_id)
        if not files:
            st.caption("Attach PNG/JPG, PDF, DOCX, or XLSX/CSV in the chat bar.")
        for f in files[:20]:
            icon = CATEGORY_ICONS.get(f["category"], ":material/attach_file:")
            exp = st.expander(f["filename"], icon=icon, on_change="rerun")
            if exp.open:
                with exp:
                    st.caption(f"ID: `{f['id']}` • {f['size_bytes']:,} bytes")
                    if f.get("metadata", {}).get("warning"):
                        st.warning(f["metadata"]["warning"])
                    elif f["category"] == "image" and Path(f["path"]).exists():
                        st.image(f["path"], width="stretch", alt=f"Uploaded image {f['filename']}")
                    if f.get("preview_text"):
                        st.text(f["preview_text"][:500])
                    if st.button("Remove", icon=":material/delete:", key=f"rm_file_{f['id']}", width="stretch"):
                        storage.delete_file(f["id"], remove_blob=True)
                        st.rerun()


inject_viewport_lock_css()
storage, target_manager, thread_id = get_studio_context()
_, _, _, resolved_key = _init_control_defaults(target_manager)
_render_left_threads_sidebar(storage, thread_id)

with st.container(horizontal=True, horizontal_alignment="right", vertical_alignment="center", key="dev_bar_trigger"):
    dev_label = "Developer" if resolved_key else "Developer (Key needed)"
    if st.button(dev_label, icon=":material/tune:", type="tertiary", key="open_dev_drawer_btn"):
        _open_developer_drawer(target_manager)

pages = [
    st.Page(
        "app_pages/studio.py",
        title="Studio",
        icon=":material/auto_awesome:",
        url_path="studio",
        default=True,
        help="Chat with Gemini and attach multimodal files to fill forms.",
    ),
    st.Page(
        "app_pages/forms.py",
        title="Forms",
        icon=":material/assignment:",
        url_path="forms",
        help="Review staged form drafts, inspect printed saved forms, and roll back actions.",
    ),
]

nav = st.navigation(pages, position="top")
nav.run()
