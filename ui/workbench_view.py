"""Right-hand Action Workbench, dynamic target tabs, template builder, and rollback."""

from __future__ import annotations

import hashlib
import json
import re
from io import BytesIO
from pathlib import Path
from typing import Any

import pandas as pd
import streamlit as st
from docx import Document

from actions.base import FieldSpec
from actions.exporters import export_document
from actions.base import FieldSpec, TargetSchema
from actions.exporters import build_docx_form_bytes, export_document
from actions.local_targets import TargetManager
from actions.template_engine import fill_template_file, inspect_template_file
from core.storage import Storage
from ingestion.dispatcher import ingest_uploaded_file
from ui.theme import render_cms_card

MAX_TABLE_ROWS = 100
MAX_FEED_ITEMS = 25


def _match_select_index(options: list[str], raw_val: Any) -> int:
    if not options or raw_val is None:
        return 0
    if raw_val in options:
        return options.index(raw_val)
    lowered = str(raw_val).strip().lower()
    for idx, opt in enumerate(options):
        if opt.lower() == lowered:
            return idx
    return 0


def _make_sample_template_docx() -> bytes:
    doc = Document()
    doc.add_heading("Partner Agreement: {{company_name}}", level=1)
    doc.add_paragraph("Primary Contact: {{contact_name}} | Email: {{email}}")
    table = doc.add_table(rows=4, cols=2)
    rows = [
        ("Tax ID", "{{tax_id}}"),
        ("Category", "{{category}}"),
        ("Contract Amount", "{{contract_amount}}"),
        ("Start Date", "{{start_date}}"),
    ]
    for idx, (label, val) in enumerate(rows):
        table.rows[idx].cells[0].text = label
        table.rows[idx].cells[1].text = val
    buf = BytesIO()
    doc.save(buf)
    return buf.getvalue()


def _render_dynamic_inputs(
    fields: list[FieldSpec],
    initial_values: dict[str, Any],
    key_prefix: str,
    source_map: dict[str, Any] | None = None,
    missing_fields: list[str] | None = None,
) -> dict[str, Any]:
    """Render schema-driven inputs with provenance captions and missing flags."""
    values: dict[str, Any] = {}
    missing_set = set(missing_fields or [])
    sources = source_map or {}

    for spec in fields:
        raw_val = initial_values.get(spec.key)
        req_star = " *" if spec.required else ""
        src_note = f"  `<- {sources[spec.key]}`" if spec.key in sources else ""
        miss_note = "  :red[[MISSING]]" if spec.key in missing_set and raw_val in (None, "") else ""
        label = f"{spec.label}{req_star}"
        if src_note or miss_note:
            st.caption(f"**{label}**{src_note}{miss_note}")

        w_key = f"{key_prefix}_{spec.key}"
        if spec.field_type == "boolean":
            values[spec.key] = st.checkbox(label, value=bool(raw_val), key=w_key)
        elif spec.field_type == "number":
            num_default = float(raw_val) if isinstance(raw_val, (int, float)) else 0.0
            try:
                num_default = (
                    float(raw_val)
                    if raw_val not in (None, "") and not isinstance(raw_val, bool)
                    else 0.0
                )
            except (TypeError, ValueError):
                num_default = 0.0
            values[spec.key] = st.number_input(label, value=num_default, key=w_key)
        elif spec.field_type == "select" and spec.options:
            idx = _match_select_index(spec.options, raw_val)
            values[spec.key] = st.selectbox(label, options=spec.options, index=idx, key=w_key)
        elif spec.field_type == "textarea":
            values[spec.key] = st.text_area(
                label, value="" if raw_val is None else str(raw_val), height=90, key=w_key
            )
        else:
            values[spec.key] = st.text_input(
                label, value="" if raw_val is None else str(raw_val), key=w_key
            )
    return values


def _labeled_form_payload(schema: TargetSchema, values: dict[str, Any]) -> dict[str, Any]:
    """Order and map raw field values to human-readable form labels."""
    return {spec.label: values.get(spec.key) for spec in schema.fields}


def _render_wb_export_banner(key_prefix: str = "wb") -> None:
    wb_export = st.session_state.get("wb_export")
    if wb_export and Path(wb_export.get("path", "")).exists():
        p = Path(wb_export["path"])
        with st.container(horizontal=True, gap="small", vertical_alignment="center"):
            st.download_button(
                f"Download {wb_export['filename']}",
                data=p.read_bytes(),
                file_name=wb_export["filename"],
                icon=":material/download:",
                key=f"dl_{key_prefix}_{wb_export['filename']}",
            )
            if key_prefix == "idle" and st.button("Done", icon=":material/close:", key="clear_wb_export"):
                st.session_state.pop("wb_export", None)
                st.rerun(scope="app")


def render_staged_workbench(storage: Storage, target_manager: TargetManager, thread_id: str) -> None:
    """Render the active staged draft review card and export actions."""
    draft = storage.get_staged_draft(thread_id)
    if not draft:
        st.info(
            "No staged action yet. Ask Gemini in **Smart Auto** mode to fill a form, publish a CMS post, "
            "or fill an uploaded template to review extracted fields here.",
            icon=":material/bolt:",
        )
        _render_wb_export_banner("idle")
        return

    target_id = draft["target_id"]
    adapter = target_manager.get_adapter(target_id)
    if not adapter:
        st.warning(f"Staged target `{target_id}` no longer exists.")
        return

    schema = adapter.get_schema()
    updating_id = draft.get("record_id")
    st.subheader(f"Staged draft: {schema.name}", anchor=False)
    if updating_id is not None:
        st.badge(f"Updating saved record #{updating_id}", icon=":material/edit:", color="orange")
    if draft.get("notes"):
        st.caption(draft["notes"])
    for warn in draft.get("warnings", []):
        st.warning(warn)

    if draft.get("diffs"):
        st.markdown("**Before to after diff preview**")
        st.dataframe(
            pd.DataFrame(draft["diffs"]),
            width="stretch",
            hide_index=True,
            key=f"diff_df_{thread_id}",
            alt="Staged settings before and after comparison",
        )

    sig = hashlib.md5(json.dumps(draft, sort_keys=True, default=str).encode()).hexdigest()[:8]
    edited_values = _render_dynamic_inputs(
        fields=schema.fields,
        initial_values=draft.get("fields", {}),
        key_prefix=f"wb_{thread_id}_{target_id}_{sig}",
        source_map=draft.get("source_map", {}),
        missing_fields=draft.get("missing_fields", []),
    )

    with st.container(horizontal=True, gap="small"):
        if st.button(
            "Approve & Apply",
            icon=":material/check_circle:",
            type="primary",
            key=f"approve_{sig}",
        ):
            if updating_id is not None and hasattr(adapter, "update_record"):
                res = adapter.update_record(
                    int(updating_id),
                    edited_values,
                    summary=f"Approved Workbench update for {schema.name} #{updating_id}",
                )
            else:
                res = adapter.apply(edited_values, summary=f"Approved Workbench action for {schema.name}")
            if res.get("ok"):
                if schema.target_type == "form":
                    st.session_state["active_form_view"] = target_id
                    st.session_state[f"form_record_{target_id}"] = res.get("record_id")
                    st.session_state[f"form_new_mode_{target_id}"] = False
                    st.session_state["pending_forms_tab"] = "Saved"
                if target_id.startswith("tmpl_"):
                    tmpl_file = storage.get_file(target_id.removeprefix("tmpl_"))
                    if tmpl_file:
                        filled = fill_template_file(tmpl_file, edited_values)
                        if filled.get("ok"):
                            st.session_state["wb_export"] = filled
                storage.clear_staged_draft(thread_id)
                st.toast(f"Applied to {schema.name}", icon=":material/check_circle:")
                st.rerun()
            else:
                st.error(res.get("error", "Validation failed."))

        if st.button("Export Form (.docx)", icon=":material/description:", key=f"exp_docx_{sig}"):
            if target_id.startswith("tmpl_"):
                tmpl_file = storage.get_file(target_id.removeprefix("tmpl_"))
                if tmpl_file:
                    exp = fill_template_file(tmpl_file, edited_values)
                else:
                    exp = export_document("docx", schema.name, _labeled_form_payload(schema, edited_values))
            else:
                exp = export_document("docx", schema.name, _labeled_form_payload(schema, edited_values))
            if exp.get("ok"):
                st.session_state["wb_export"] = exp

        if st.button("Export XLSX", icon=":material/table_chart:", key=f"exp_xlsx_{sig}"):
            exp = export_document("xlsx", schema.name, edited_values)
            if exp.get("ok"):
                st.session_state["wb_export"] = exp

        if st.button("Discard", icon=":material/delete:", key=f"discard_{sig}"):
            storage.clear_staged_draft(thread_id)
            st.rerun()

    _render_wb_export_banner("active")


def _format_printed_value(val: Any) -> str:
    if isinstance(val, bool):
        return "Yes" if val else "No"
    if val is None or val == "":
        return "—"
    return str(val)


def _render_printed_form(schema: TargetSchema, record: dict[str, Any]) -> None:
    """Render a saved form submission as a clean, non-interactive printed document."""
    status_text = str(record.get("status", "submitted")).title()
    data = record.get("data", {})
    with st.container(border=True, gap="small"):
        with st.container(horizontal=True, horizontal_alignment="distribute", vertical_alignment="center"):
            st.markdown(f"**{schema.name} — #{record['id']}**")
            st.badge(status_text, icon=":material/assignment_turned_in:", color="green")
        st.caption(f"Saved at {record['created_at']} • Updated {record.get('updated_at', record['created_at'])}")
        for spec in schema.fields:
            label_col, val_col = st.columns([1.0, 1.8], gap="small", vertical_alignment="top")
            with label_col:
                st.caption(f"**{spec.label}**")
            with val_col:
                st.markdown(_format_printed_value(data.get(spec.key)))


@st.dialog("Create form target", width="medium", icon=":material/add_circle:")
def _open_add_form_dialog(storage: Storage, thread_id: str) -> None:
    """Modal dialog for creating a new custom form target or importing a template."""
    with st.form("add_form_target_dialog_form"):
        name = st.text_input("Form name", placeholder="e.g., Expense Claim Form")
        desc = st.text_input("Description", placeholder="What is this form used for?")
        fields_raw = st.text_area(
            "Fields (key | Label | type | required | comma options)",
            value=(
                "employee_name | Employee Name | text | yes |\n"
                "expense_amount | Amount (USD) | number | yes |\n"
                "category | Category | select | yes | Travel, Software, Meals\n"
                "receipt_date | Date | date | yes |"
            ),
            height=120,
        )
        if st.form_submit_button("Create form target", icon=":material/check_circle:", type="primary"):
            if not name.strip():
                st.error("Provide a form name.")
            else:
                target_id = "custom_" + (re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_") or "form")
                parsed_fields = _parse_custom_fields_lines(fields_raw)
                if not parsed_fields:
                    st.error("Add at least one valid field line.")
                else:
                    storage.save_custom_schema(target_id, name.strip(), desc.strip() or name.strip(), parsed_fields)
                    st.session_state["pending_active_form_view"] = target_id
                    st.session_state["selected_target_lock"] = target_id
                    st.toast(f"Created `{name.strip()}`", icon=":material/check_circle:")
                    st.rerun()

    st.caption("Or generate from an uploaded template (.docx / .xlsx / .csv):")
    uploaded_tmpl = st.file_uploader(
        "Upload template file",
        type=["docx", "xlsx", "xlsm", "csv"],
        key=f"dlg_tmpl_up_{thread_id}",
    )
    if st.button(
        "Create from template",
        icon=":material/upload_file:",
        disabled=uploaded_tmpl is None,
        key=f"dlg_use_tmpl_{thread_id}",
    ):
        if uploaded_tmpl is not None:
            rec = ingest_uploaded_file(storage, thread_id, uploaded_tmpl.name, uploaded_tmpl.getvalue())
            ok, msg = _register_template_as_target(storage, rec)
            if ok:
                st.session_state["pending_active_form_view"] = st.session_state["selected_target_lock"]
                st.toast(msg, icon=":material/check_circle:")
                st.rerun()
            else:
                st.warning(msg)


def render_forms_page(storage: Storage, target_manager: TargetManager, thread_id: str = "") -> None:
    """Render the dedicated printed-form viewer, opt-in editor, and submission page."""
    targets = [t for t in target_manager.list_targets() if t["target_type"] == "form"]
    if not targets:
        st.caption("No form targets available.")
        return

    target_ids = [t["target_id"] for t in targets]
    if pending_target := st.session_state.pop("pending_active_form_view", None):
        if pending_target in target_ids:
            st.session_state["active_form_view"] = pending_target
    if "active_form_view" not in st.session_state or st.session_state["active_form_view"] not in target_ids:
        st.session_state["active_form_view"] = target_ids[0]

    with st.container(horizontal=True, vertical_alignment="bottom", gap="small"):
        selected_id = st.selectbox(
            "Active form target",
            options=target_ids,
            format_func=lambda tid: next(t["name"] for t in targets if t["target_id"] == tid),
            key="active_form_view",
        )
        if st.button("Add", icon=":material/add:", key="add_form_target_btn"):
            _open_add_form_dialog(storage, thread_id or "default")

    adapter = target_manager.get_adapter(selected_id)
    if not adapter:
        return
    schema = adapter.get_schema()
    records = adapter.read_state()
    new_mode_key = f"form_new_mode_{selected_id}"
    blank_seq_key = f"form_blank_seq_{selected_id}"
    is_new_mode = bool(st.session_state.get(new_mode_key, False)) or not records
    if records:
        rec_ids = [r["id"] for r in records]
        rec_key = f"form_record_{selected_id}"
        if pending_rec := st.session_state.pop(f"pending_form_record_{selected_id}", None):
            if pending_rec in rec_ids:
                st.session_state[rec_key] = pending_rec
        if rec_key not in st.session_state or st.session_state[rec_key] not in rec_ids:
            st.session_state[rec_key] = rec_ids[0]
        rec_labels = {
            r["id"]: f"#{r['id']} • {r['title']} ({str(r['created_at'])[:10]})" for r in records
        }

        with st.container(horizontal=True, vertical_alignment="bottom", gap="small"):
            selected_rec_id = st.selectbox(
                f"Saved submissions ({len(records)})",
                options=rec_ids,
                format_func=lambda rid: rec_labels.get(rid, f"#{rid}"),
                key=rec_key,
            )
            if is_new_mode:
                if st.button("View saved form", icon=":material/visibility:", key=f"view_saved_{selected_id}"):
                    st.session_state[new_mode_key] = False
                    st.rerun()
            else:
                if st.button("New blank form", icon=":material/add:", key=f"new_blank_{selected_id}"):
                    st.session_state[blank_seq_key] = int(st.session_state.get(blank_seq_key, 0)) + 1
                    st.session_state[new_mode_key] = True
                    st.rerun()
    else:
        selected_rec_id = None

    if not is_new_mode and records and selected_rec_id is not None:
        active_rec = next((r for r in records if r["id"] == selected_rec_id), records[0])
        edit_key = f"form_edit_{selected_id}_{active_rec['id']}"
        is_editing = bool(st.session_state.get(edit_key, False))
        rec_sig = hashlib.md5(
            json.dumps(active_rec["data"], sort_keys=True, default=str).encode()
        ).hexdigest()[:8]

        if is_editing:
            with st.form(f"saved_form_{selected_id}_{active_rec['id']}_{rec_sig}", border=True):
                st.markdown(f"**Editing {schema.name} — #{active_rec['id']}**")
                updated_vals = _render_dynamic_inputs(
                    schema.fields,
                    active_rec["data"],
                    key_prefix=f"saved_{selected_id}_{active_rec['id']}_{rec_sig}",
                )
                save_col, cancel_col = st.columns([1, 1], gap="small")
                with save_col:
                    submitted_edit = st.form_submit_button(
                        "Save form changes", icon=":material/save:", type="primary", width="stretch"
                    )
                with cancel_col:
                    cancelled_edit = st.form_submit_button(
                        "Cancel", icon=":material/close:", width="stretch"
                    )
                if submitted_edit:
                    if hasattr(adapter, "update_record"):
                        res = adapter.update_record(
                            active_rec["id"],
                            updated_vals,
                            summary=f"Updated {schema.name} #{active_rec['id']}",
                        )
                    else:
                        res = adapter.apply(updated_vals, summary=f"Updated {schema.name}")
                    if res.get("ok"):
                        st.session_state[edit_key] = False
                        st.toast("Saved form changes", icon=":material/check_circle:")
                        st.rerun()
                    else:
                        st.error(res.get("error", "Validation failed."))
                elif cancelled_edit:
                    st.session_state[edit_key] = False
                    st.rerun()
        else:
            _render_printed_form(schema, active_rec)

            docx_bytes = build_docx_form_bytes(
                f"{schema.name} (#{active_rec['id']})",
                _labeled_form_payload(schema, active_rec["data"]),
            )
            with st.container(horizontal=True, gap="small"):
                st.download_button(
                    "Download filled form (.docx)",
                    data=docx_bytes,
                    file_name=f"{selected_id}_{active_rec['id']}.docx",
                    mime="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                    icon=":material/download:",
                    key=f"dl_saved_docx_{selected_id}_{active_rec['id']}_{rec_sig}",
                )
                if st.button(
                    "Edit form",
                    icon=":material/edit:",
                    key=f"btn_edit_form_{selected_id}_{active_rec['id']}",
                ):
                    st.session_state[edit_key] = True
                    st.rerun()
                if selected_id.startswith("tmpl_"):
                    tmpl_file = storage.get_file(selected_id.removeprefix("tmpl_"))
                    if tmpl_file and st.button(
                        "Fill original template",
                        icon=":material/description:",
                        key=f"fill_orig_{selected_id}_{active_rec['id']}",
                    ):
                        filled = fill_template_file(tmpl_file, active_rec["data"])
                        if filled.get("ok"):
                            st.session_state[f"form_tmpl_dl_{selected_id}_{active_rec['id']}"] = filled
                        else:
                            st.warning(filled.get("error", "Could not fill original template."))
                if hasattr(adapter, "delete_record") and st.button(
                    "Delete",
                    icon=":material/delete:",
                    key=f"del_form_rec_{selected_id}_{active_rec['id']}",
                ):
                    res = adapter.delete_record(active_rec["id"])
                    if res.get("ok"):
                        st.toast(f"Deleted #{active_rec['id']}", icon=":material/delete:")
                        st.rerun()
                    else:
                        st.error(res.get("error", "Delete failed."))

            tmpl_dl = st.session_state.get(f"form_tmpl_dl_{selected_id}_{active_rec['id']}")
            if tmpl_dl and Path(tmpl_dl.get("path", "")).exists():
                p = Path(tmpl_dl["path"])
                st.download_button(
                    f"Download {tmpl_dl['filename']}",
                    data=p.read_bytes(),
                    file_name=tmpl_dl["filename"],
                    icon=":material/download:",
                    key=f"dl_tmpl_saved_{selected_id}_{active_rec['id']}_{tmpl_dl['filename']}",
                )
        return

    blank_seq = int(st.session_state.get(blank_seq_key, 0))
    if records:
        st.caption(
            f"Creating a new submission for **{schema.name}** "
            f"({len(records)} existing submission{'s' if len(records) != 1 else ''} preserved):"
        )
    else:
        st.caption(f"Fill out **{schema.name}** directly below:")
    with st.form(f"manual_form_{selected_id}_{blank_seq}", border=True):
        vals = _render_dynamic_inputs(schema.fields, {}, key_prefix=f"man_{selected_id}_{blank_seq}")
        if st.form_submit_button("Submit form", icon=":material/check_circle:", type="primary"):
            res = adapter.apply(vals, summary=f"Manual submission to {schema.name}")
            if res.get("ok"):
                st.session_state[f"pending_form_record_{selected_id}"] = res.get("record_id")
                st.session_state[new_mode_key] = False
                st.toast("Form submitted!", icon=":material/check_circle:")
                st.rerun()
            else:
                st.error(res.get("error"))


def render_cms_page(storage: Storage, target_manager: TargetManager) -> None:
    """Render the dedicated CMS articles feed."""
    adapter = target_manager.get_adapter("cms_publisher")
    if not adapter:
        return
    posts = adapter.read_state()
    st.markdown(f"**CMS feed ({len(posts)} post{'s' if len(posts) != 1 else ''})**")
    if not posts:
        st.caption("No CMS posts yet. Ask Gemini to draft or publish from an attachment.")
        return

    for rec in posts[:MAX_FEED_ITEMS]:
        render_cms_card(rec)
        img_id = rec.get("data", {}).get("featured_image_id")
        if img_id:
            f_rec = storage.get_file(str(img_id))
            if f_rec and f_rec["category"] == "image" and Path(f_rec["path"]).exists():
                st.image(f_rec["path"], width=240, caption=f_rec["filename"], alt=f"Featured image {f_rec['filename']}")
        body_exp = st.expander(f"View Markdown body (#{rec['id']})", on_change="rerun")
        if body_exp.open:
            with body_exp:
                st.markdown(rec.get("data", {}).get("content_markdown", ""))


def render_settings_panel(target_manager: TargetManager) -> None:
    """Render workspace settings controls for the sidebar developer bar."""
    adapter = target_manager.get_adapter("settings_console")
    if not adapter:
        return
    schema = adapter.get_schema()
    current = adapter.read_state()
    sig = hashlib.md5(json.dumps(current, sort_keys=True, default=str).encode()).hexdigest()[:6]

    with st.form(f"live_settings_form_{sig}"):
        updated = _render_dynamic_inputs(schema.fields, current, key_prefix=f"cfg_live_{sig}")
        if st.form_submit_button("Save settings", type="primary"):
            res = adapter.apply(updated, summary="Manual settings update")
            if res.get("ok"):
                st.toast("Settings updated", icon=":material/check_circle:")
                st.rerun()


def _parse_custom_fields_lines(fields_raw: str) -> list[dict[str, Any]]:
    valid_types = {"text", "number", "date", "select", "boolean", "textarea"}
    parsed: list[dict[str, Any]] = []
    for line in fields_raw.splitlines():
        if not line.strip():
            continue
        parts = [p.strip() for p in line.split("|")]
        key = re.sub(r"[^a-z0-9_]+", "_", parts[0].lower()).strip("_") or "field"
        label = parts[1] if len(parts) > 1 and parts[1] else key.replace("_", " ").title()
        ftype = parts[2] if len(parts) > 2 and parts[2] in valid_types else "text"
        req = len(parts) > 3 and parts[3].lower() in {"yes", "true", "1", "required"}
        opts = [o.strip() for o in parts[4].split(",") if o.strip()] if len(parts) > 4 else []
        parsed.append({"key": key, "label": label, "field_type": ftype, "required": req, "options": opts})
    return parsed


def _register_template_as_target(storage: Storage, file_rec: dict[str, Any]) -> tuple[bool, str]:
    inspected = inspect_template_file(file_rec)
    if not inspected.get("ok"):
        return False, str(inspected.get("error", "Template inspection failed."))
    fields = inspected.get("fields") or []
    if not fields:
        return False, (
            f"No `{{field}}` placeholders or columns detected in `{file_rec['filename']}`. "
            "Use the manual builder below or ask Gemini to read the file and call `create_custom_target`."
        )
    target_id = f"tmpl_{file_rec['id']}"
    clean_name = Path(file_rec["filename"]).stem.replace("_", " ").title()
    desc = f"Template target generated from {file_rec['filename']} ({inspected['mode']})."
    storage.save_custom_schema(target_id, clean_name, desc, fields)
    st.session_state["selected_target_lock"] = target_id
    return True, f"Created & locked `{clean_name}` (`{target_id}`, {len(fields)} fields)."


def render_custom_builder_page(storage: Storage, thread_id: str) -> None:
    """Render template upload and custom form schema builder."""
    st.markdown("**Generate & lock a form from a template (.docx / .xlsx / .csv)**")
    with st.container(border=True, gap="small"):
        uploaded_tmpl = st.file_uploader(
            "Upload form template",
            type=["docx", "xlsx", "xlsm", "csv"],
            key=f"tmpl_uploader_{thread_id}",
        )
        with st.container(horizontal=True, gap="small"):
            if st.button(
                "Create & lock from upload",
                icon=":material/upload_file:",
                type="primary",
                disabled=uploaded_tmpl is None,
                key=f"use_upload_tmpl_{thread_id}",
            ):
                if uploaded_tmpl is not None:
                    rec = ingest_uploaded_file(storage, thread_id, uploaded_tmpl.name, uploaded_tmpl.getvalue())
                    ok, msg = _register_template_as_target(storage, rec)
                    (st.success if ok else st.warning)(msg)
                    if ok:
                        st.rerun(scope="app")

            if st.button(
                "Try sample .docx template",
                icon=":material/description:",
                key=f"sample_tmpl_btn_{thread_id}",
            ):
                rec = ingest_uploaded_file(
                    storage, thread_id, "partner_agreement_template.docx", _make_sample_template_docx()
                )
                ok, msg = _register_template_as_target(storage, rec)
                (st.success if ok else st.warning)(msg)
                if ok:
                    st.rerun(scope="app")

    st.markdown("**Or define custom form fields manually**")
    with st.form("custom_target_builder"):
        name = st.text_input("Target Name", placeholder="e.g., Expense Claim Form")
        desc = st.text_input("Description", placeholder="What is this form used for?")
        fields_raw = st.text_area(
            "Fields (key | Label | type | required | comma options)",
            value=(
                "employee_name | Employee Name | text | yes |\n"
                "expense_amount | Amount (USD) | number | yes |\n"
                "category | Category | select | yes | Travel, Software, Meals\n"
                "receipt_date | Date | date | yes |"
            ),
            height=115,
        )
        if st.form_submit_button("Create Custom Target", type="primary"):
            if not name.strip():
                st.error("Provide a Target Name.")
            else:
                target_id = "custom_" + (re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_") or "form")
                parsed_fields = _parse_custom_fields_lines(fields_raw)
                if not parsed_fields:
                    st.error("Add at least one valid field line.")
                else:
                    storage.save_custom_schema(target_id, name.strip(), desc.strip() or name.strip(), parsed_fields)
                    st.session_state["selected_target_lock"] = target_id
                    st.success(f"Created & locked `{target_id}`.")
                    st.rerun(scope="app")

    existing_custom = storage.list_custom_schemas()
    if existing_custom:
        st.markdown("**Your custom & template targets**")
        for item in existing_custom:
            with st.container(horizontal=True, horizontal_alignment="distribute", vertical_alignment="center"):
                st.markdown(f"**{item['name']}** (`{item['target_id']}`) — {len(item['fields'])} fields")
                if st.button("Delete", icon=":material/delete:", key=f"del_custom_{item['target_id']}"):
                    storage.delete_custom_schema(item["target_id"])
                    if st.session_state.get("selected_target_lock") == item["target_id"]:
                        st.session_state["selected_target_lock"] = "__auto__"
                    st.rerun(scope="app")


def render_audit_page(storage: Storage, target_manager: TargetManager) -> None:
    """Render action audit log with single-click rollback."""
    logs = storage.list_audit_log(limit=MAX_FEED_ITEMS)
    if not logs:
        st.caption("No executed actions yet.")
        return

    rolled_back_ids: set[int] = set()
    for entry in logs:
        if entry["action_type"] == "rollback":
            m = re.match(r"^Rolled back action #(\d+):", str(entry.get("summary", "")))
            if m:
                rolled_back_ids.add(int(m.group(1)))

    for entry in logs:
        with st.container(border=True, gap="xsmall"):
            with st.container(horizontal=True, horizontal_alignment="distribute", vertical_alignment="center"):
                st.markdown(f"**#{entry['id']}** `{entry['target_id']}` — {entry['summary']}")
                if entry["action_type"] != "rollback":
                    if entry["id"] in rolled_back_ids:
                        st.badge("Rolled back", color="gray")
                    elif st.button("Rollback", icon=":material/undo:", key=f"rb_{entry['id']}"):
                        res = target_manager.rollback_audit(entry["id"])
                        if res.get("ok"):
                            st.toast(res.get("message", "Rolled back."), icon=":material/undo:")
                            st.rerun()
                        else:
                            st.warning(res.get("error", "Rollback unavailable."))
            st.caption(f"{entry['action_type']} • {entry['created_at']}")


@st.fragment
def render_workbench_column(storage: Storage, target_manager: TargetManager, thread_id: str) -> None:
    """Render the right-hand Action Workbench draft panel inside a fragment."""
    render_staged_workbench(storage, target_manager, thread_id)
