"""Unit tests for Excel batch runner, document exporters, and wired ActionRegistry."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from actions.exporters import export_document
from actions.local_targets import TargetManager
from actions.registry import ActionRegistry
from agent.gemini_service import _build_tools
from core.storage import Storage
from ingestion.dispatcher import ingest_uploaded_file
from ui.samples import load_sample_pack


class TestBatchAndExporters(unittest.TestCase):
    """Verify multi-row Excel batch processing, custom mapping, and document exports."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.storage = Storage(self.root / "test.db")
        self.upload_dir = self.root / "uploads"
        self.export_dir = self.root / "exports"
        self.thread_id = self.storage.ensure_default_thread()
        self.tm = TargetManager(self.storage)
        self.registry = ActionRegistry(self.storage, self.thread_id, self.tm)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_registry_exposes_all_gemini_tools(self) -> None:
        decls = self.registry.get_tool_declarations()
        names = {d["name"] for d in decls}
        self.assertEqual(len(decls), 11)
        self.assertTrue(
            {
                "run_excel_batch",
                "export_document",
                "create_custom_target",
                "fill_uploaded_template",
                "update_case_slide",
                "stage_case_builder",
            }.issubset(names)
        )
        self.assertEqual(len(_build_tools(decls)), 1)

    def test_sample_excel_batch_into_onboarding_and_settings(self) -> None:
        files = load_sample_pack(self.storage, self.thread_id, upload_dir=self.upload_dir)
        xlsx = next(f for f in files if f["filename"] == "onboarding_batch.xlsx")

        vendors_res = self.registry.execute(
            "run_excel_batch",
            {"target_id": "onboarding_form", "file_id": xlsx["id"], "sheet_name": "Vendors"},
        )
        self.assertTrue(vendors_res["ok"])
        self.assertEqual(vendors_res["succeeded"], 3)
        self.assertEqual(vendors_res["failed"], 0)
        self.assertEqual(len(self.tm.get_adapter("onboarding_form").read_state()), 3)

        settings_res = self.registry.execute(
            "run_excel_batch",
            {"target_id": "settings_console", "file_id": xlsx["id"], "sheet_name": "Settings"},
        )
        self.assertTrue(settings_res["ok"])
        settings = self.storage.get_all_settings()
        self.assertEqual(settings["alert_threshold"], 7500)
        self.assertEqual(settings["environment"], "production")

    def test_batch_column_mapping_defaults_and_partial_failure(self) -> None:
        csv_bytes = (
            "vendor,owner,mail\n"
            "Alpha Corp,Sam,sam@alpha.io\n"
            "Incomplete Co,NoMail,\n"
        ).encode("utf-8")
        rec = ingest_uploaded_file(
            self.storage, self.thread_id, "mapped.csv", csv_bytes, upload_dir=self.upload_dir
        )
        res = self.registry.execute(
            "run_excel_batch",
            {
                "target_id": "onboarding_form",
                "file_id": rec["id"],
                "column_mapping": {"company_name": "vendor", "contact_name": "owner", "email": "mail"},
                "default_values": {
                    "category": "Services",
                    "contract_amount": 1200,
                    "start_date": "2026-12-30",
                },
            },
        )
        self.assertTrue(res["ok"])
        self.assertEqual(res["succeeded"], 1)
        self.assertEqual(res["failed"], 1)
        self.assertIn("email", res["results"][1]["error"])

    def test_export_xlsx_docx_json_and_invalid_format(self) -> None:
        rows = [{"company": "Acme", "amount": 500}, {"company": "Nova", "amount": 1200}]
        for fmt in ("xlsx", "docx", "json"):
            res = export_document(fmt, "Vendor Summary", rows, export_dir=self.export_dir)
            self.assertTrue(res["ok"])
            self.assertTrue(Path(res["path"]).exists())
            self.assertGreater(res["size_bytes"], 0)

        single_docx = export_document(
            "docx", "Single Item", {"company": "Acme", "status": "approved"}, export_dir=self.export_dir
        )
        self.assertTrue(single_docx["ok"])

        reg_exp = self.registry.execute(
            "export_document",
            {
                "export_format": "json",
                "title": "Registry Export",
                "payload_json": json.dumps(rows),
                "filename": "../ignored_traversal",
            },
        )
        self.assertTrue(reg_exp["ok"])
        Path(reg_exp["path"]).unlink(missing_ok=True)

        bad = export_document("exe", "Bad", rows, export_dir=self.export_dir)
        self.assertFalse(bad["ok"])


if __name__ == "__main__":
    unittest.main()
