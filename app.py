"""Main Streamlit entrypoint with left thread sidebar, main workspace, and developer drawer."""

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
    lock_labels = {AUTO_TARGET_OPTION: "Auto (all targets)"} | {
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

    st.caption("Developer View")
    st.toggle(
        "Show agent tool traces & file IDs",
        value=False,
        key="show_dev_traces",
    )

    st.caption("Targets (MCP-Ready)")
    for target in [t for t in target_manager.list_targets() if t["target_type"] == "form"]:
        tag = "Custom" if target["is_custom"] else "Built-in"
        st.caption(f"• **{target['name']}** (`{tag}`)")


def _load_saved_case(
    storage: Storage, target_manager: TargetManager, current_thread_id: str, rec: dict, open_preview: bool
) -> None:
    """Restore a saved case record into its thread draft for previewing or AI editing."""
    data = dict(rec.get("data") or {})
    src_tid = str(data.get("source_thread_id") or "")
    valid_tids = {t["id"] for t in storage.list_threads()}
    target_tid = src_tid if src_tid in valid_tids else current_thread_id
    adapter = target_manager.get_adapter("case_builder")
    storage.save_staged_draft(
        target_tid,
        {
            "target_id": "case_builder",
            "target_name": adapter.get_schema().name if adapter else "Interactive Case Builder",
            "record_id": int(rec["id"]),
            "fields": {
                "case_name": data.get("case_name", rec.get("title", "Untitled Case")),
                "case_category": data.get("case_category", "Bundle"),
                "price": data.get("price", ""),
                "thumbnail_id": data.get("thumbnail_id", ""),
                "case_description": data.get("case_description", ""),
                "slides_json": data.get("slides_json", "[]"),
            },
            "missing_fields": [],
            "warnings": [],
            "source_map": {},
            "diffs": [],
            "notes": f"Loaded saved case #{rec['id']}",
        },
    )
    st.session_state["active_thread_id"] = target_tid
    st.session_state[f"case_dirty_{target_tid}"] = False
    st.session_state["active_view"] = "preview" if open_preview else "studio"
    st.session_state["ai_drawer_open"] = not open_preview
    st.rerun()


def _render_left_threads_sidebar(storage: Storage, target_manager: TargetManager, thread_id: str) -> None:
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

        case_adapter = target_manager.get_adapter("case_builder")
        saved_cases = case_adapter.read_state() if case_adapter else []
        if saved_cases:
            cases_exp = st.expander(
                f"Saved cases ({len(saved_cases)})",
                icon=":material/folder_special:",
                expanded=True,
                on_change="rerun",
                key="saved_cases_exp",
            )
            if cases_exp.open:
                with cases_exp:
                    for rec in saved_cases[:20]:
                        cat = str((rec.get("data") or {}).get("case_category") or "Bundle")
                        st.markdown(f"**#{rec['id']} {rec['title'][:26]}**")
                        st.caption(cat)
                        with st.container(horizontal=True, gap="xsmall"):
                            if st.button(
                                "Preview",
                                icon=":material/visibility:",
                                key=f"load_case_prev_{rec['id']}",
                            ):
                                _load_saved_case(storage, target_manager, thread_id, rec, open_preview=True)
                            if st.button(
                                "Edit",
                                icon=":material/edit:",
                                key=f"load_case_edit_{rec['id']}",
                            ):
                                _load_saved_case(storage, target_manager, thread_id, rec, open_preview=False)

        st.caption("Demo & File Vault")
        if st.button("Load Demo Sample Pack", icon=":material/inventory_2:", width="stretch", key="load_samples_btn"):
            added = load_sample_pack(storage, thread_id)
            st.toast(f"Loaded {len(added)} sample file(s) into File Vault.", icon=":material/inventory_2:")
            st.rerun()

        files = storage.list_files(thread_id)
        if not files:
            st.caption("Attach PNG/JPG, PDF, DOCX, PPTX, Excel, or ZIP in the AI chat drawer.")
        for f in files[:40]:
            icon = CATEGORY_ICONS.get(f["category"], ":material/attach_file:")
            exp = st.expander(f["filename"], icon=icon, on_change="rerun", key=f"file_exp_{f['id']}")
            if exp.open:
                with exp:
                    if st.session_state.get("show_dev_traces", False):
                        st.caption(f"ID: `{f['id']}` • {f['size_bytes']:,} bytes")
                    else:
                        st.caption(f"{f['category'].upper()} • {f['size_bytes']:,} bytes")
                    if f.get("metadata", {}).get("warning"):
                        st.warning(f["metadata"]["warning"])
                    elif f["category"] == "pptx":
                        meta = f.get("metadata", {})
                        st.caption(
                            f"{meta.get('slides', 0)} slide(s) • "
                            f"{meta.get('layers', 0)} layer(s) • "
                            f"{meta.get('images', 0)} image(s)"
                        )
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

if st.session_state.get("active_view", "studio") != "preview":
    _render_left_threads_sidebar(storage, target_manager, thread_id)

    with st.container(horizontal=True, horizontal_alignment="right", vertical_alignment="center", key="dev_bar_trigger"):
        dev_label = "Developer" if resolved_key else "Developer (Key needed)"
        if st.button(dev_label, icon=":material/tune:", type="tertiary", key="open_dev_drawer_btn"):
            st.session_state["ai_drawer_open"] = False
            st.session_state["_opening_dev_drawer"] = True
            _open_developer_drawer(target_manager)

pages = [
    st.Page(
        "app_pages/studio.py",
        title="Case Studio",
        icon=":material/auto_awesome:",
        url_path="studio",
        default=True,
        help="Create cases with AI using chat and multimodal attachments.",
    ),
]

nav = st.navigation(pages, position="top")
nav.run()
