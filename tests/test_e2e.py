"""End-to-end UI AppTest verification across chat, options, sample pack, workbench, custom forms, and rollback."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import streamlit as st
from streamlit.testing.v1 import AppTest

from actions.local_targets import TargetManager
from agent.gemini_service import AgentTurnResult
from core.config import APP_ROOT
from core.storage import Storage


class TestStreamlitAppE2E(unittest.TestCase):
    """Exercise the full Streamlit studio UI with isolated temporary storage."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.db_path = self.root / "app.db"
        self.upload_dir = self.root / "uploads"
        self.export_dir = self.root / "exports"
        self.upload_dir.mkdir(parents=True, exist_ok=True)
        self.export_dir.mkdir(parents=True, exist_ok=True)

    def tearDown(self) -> None:
        st.cache_resource.clear()
        self._tmp.cleanup()

    def test_full_ui_sample_options_stage_approve_and_rollback(self) -> None:
        storage = Storage(self.db_path)
        tid = storage.ensure_default_thread()

        def fake_turn(**kwargs):
            exec_fn = kwargs["tool_executor"]
            staged = exec_fn(
                "stage_action_draft",
                {
                    "target_id": "onboarding_form",
                    "fields": {
                        "company_name": "NovaCloud Systems",
                        "contact_name": "Maya Lin",
                        "email": "maya@novacloud.io",
                        "category": "Cloud Infrastructure",
                        "contract_amount": 4850,
                        "start_date": "2026-12-15",
                        "tax_id": "US-94-8821904",
                        "priority": True,
                    },
                    "source_map": {
                        "company_name": "invoice_novacloud.pdf",
                        "tax_id": "vendor_badge.png",
                    },
                    "notes": "Extracted across PDF and verification card.",
                },
            )
            return AgentTurnResult(
                reply_text="Staged NovaCloud Systems in Action Workbench.",
                model_used=kwargs["model_name"],
                tool_trace=[{"tool": "stage_action_draft", "args": {}, "result": staged}],
                staged_draft=staged.get("draft"),
            )

        with (
            patch.dict(os.environ, {"AI_POC_DB_PATH": str(self.db_path)}, clear=False),
            patch("core.config.UPLOAD_DIR", self.upload_dir),
            patch("ingestion.dispatcher.UPLOAD_DIR", self.upload_dir),
            patch("ui.samples.UPLOAD_DIR", self.upload_dir),
            patch("actions.exporters.EXPORT_DIR", self.export_dir),
            patch("ui.chat_view._cached_models", return_value=["gemini-3.5-flash", "gemini-3.6-flash"]),
            patch("ui.chat_view.run_agent_turn", side_effect=fake_turn),
            patch("core.config.resolve_api_key", return_value="test-key"),
        ):
            at = AppTest.from_file(str(APP_ROOT / "app.py"), default_timeout=20)
            at.session_state["active_thread_id"] = tid
            at.session_state["session_gemini_key"] = "test-key"
            at.run()
            self.assertEqual(len(at.exception), 0, f"Initial render failed: {at.exception}")

            at.session_state["selected_gemini_model"] = "gemini-3.6-flash"
            at.run()
            self.assertEqual(at.session_state["selected_gemini_model"], "gemini-3.6-flash")

            sample_btn = at.sidebar.button(key="load_samples_btn")
            sample_btn.click().run()
            self.assertEqual(len(at.exception), 0, f"Sample load failed: {at.exception}")

            fill_btn = [b for b in at.button if "Fill Form" in b.label][0]
            fill_btn.click().run()
            self.assertEqual(len(at.exception), 0, f"Fill trigger failed: {at.exception}")

            at.switch_page("app_pages/forms.py").run()
            self.assertEqual(len(at.exception), 0, f"Forms Review tab failed: {at.exception}")
            approve_btns = [b for b in at.button if "Approve & Apply" in b.label]
            self.assertEqual(len(approve_btns), 1)
            approve_btns[0].click().run()
            self.assertEqual(len(at.exception), 0, f"Approve failed: {at.exception}")

            tm = TargetManager(Storage(self.db_path))
            records = tm.get_adapter("onboarding_form").read_state()
            self.assertEqual(len(records), 1)
            self.assertEqual(records[0]["data"]["company_name"], "NovaCloud Systems")

            self.assertEqual(len(at.dataframe), 0, "Forms Saved tab must render as a printed form, not a table.")
            self.assertEqual(
                len([t for t in at.text_input if t.label.startswith("Company Name")]),
                0,
                "Saved form must be printed read-only until Edit form is clicked.",
            )
            edit_btns = [b for b in at.button if "Edit form" in b.label]
            self.assertEqual(len(edit_btns), 1)
            edit_btns[0].click().run()
            self.assertEqual(len(at.exception), 0, f"Edit toggle failed: {at.exception}")

            company_inputs = [t for t in at.text_input if t.label.startswith("Company Name")]
            self.assertEqual(len(company_inputs), 1)
            self.assertEqual(company_inputs[0].value, "NovaCloud Systems")
            company_inputs[0].set_value("NovaCloud Updated")
            save_btns = [b for b in at.form_submit_button if "Save form changes" in b.label]
            self.assertEqual(len(save_btns), 1)
            save_btns[0].click().run()
            self.assertEqual(len(at.exception), 0, f"Forms edit failed: {at.exception}")
            self.assertEqual(tm.get_adapter("onboarding_form").read_state()[0]["data"]["company_name"], "NovaCloud Updated")

            at.session_state[f"forms_tabs_{tid}"] = "Audit"
            at.run()
            self.assertEqual(len(at.exception), 0, f"Forms Audit tab failed: {at.exception}")
            rb_btns = [b for b in at.button if "Rollback" in b.label]
            self.assertGreaterEqual(len(rb_btns), 2)
            rb_btns[0].click().run()
            self.assertEqual(len(at.exception), 0, f"Update rollback failed: {at.exception}")
            self.assertEqual(tm.get_adapter("onboarding_form").read_state()[0]["data"]["company_name"], "NovaCloud Systems")
            rb_btns = [b for b in at.button if "Rollback" in b.label]
            rb_btns[0].click().run()
            self.assertEqual(len(at.exception), 0, f"Create rollback failed: {at.exception}")
            self.assertEqual(len(tm.get_adapter("onboarding_form").read_state()), 0)

    def test_public_ui_hides_cms_settings_and_templates(self) -> None:
        storage = Storage(self.db_path)
        tid = storage.ensure_default_thread()
        with (
            patch.dict(os.environ, {"AI_POC_DB_PATH": str(self.db_path)}, clear=False),
            patch("core.config.UPLOAD_DIR", self.upload_dir),
            patch("ui.chat_view._cached_models", return_value=["gemini-3.5-flash"]),
            patch("core.config.resolve_api_key", return_value="test-key"),
        ):
            at = AppTest.from_file(str(APP_ROOT / "app.py"), default_timeout=20)
            at.session_state["active_thread_id"] = tid
            at.session_state["session_gemini_key"] = "test-key"
            at.run()
            self.assertEqual(len(at.exception), 0, f"Studio initial render failed: {at.exception}")
            labels = {b.label for b in at.button}
            self.assertFalse(any("Publish CMS" in lbl or "Settings" in lbl for lbl in labels))

            at.switch_page("app_pages/forms.py").run()
            self.assertEqual(len(at.exception), 0, f"Forms render failed: {at.exception}")


if __name__ == "__main__":
    unittest.main()
