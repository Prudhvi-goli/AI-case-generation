"""Unit tests for template inspection, .docx/.xlsx filling, and target locking."""

from __future__ import annotations

import json
import tempfile
import unittest
from io import BytesIO
from pathlib import Path

from docx import Document
from openpyxl import Workbook, load_workbook

from actions.local_targets import TargetManager
from actions.registry import ActionRegistry
from actions.template_engine import fill_template_file, inspect_template_file
from agent.gemini_service import _build_tools
from agent.intent_router import parse_user_intent
from core.storage import Storage
from ingestion.dispatcher import ingest_uploaded_file


def _build_docx_template() -> bytes:
    doc = Document()
    doc.add_heading("Partner Agreement: {{company_name}}", level=1)
    doc.add_paragraph("Email: {{email}} | Amount: {{contract_amount}}")
    table = doc.add_table(rows=2, cols=2)
    table.rows[0].cells[0].text = "Tax ID"
    table.rows[0].cells[1].text = ""
    table.rows[1].cells[0].text = "Start Date"
    table.rows[1].cells[1].text = "[start_date]"
    buf = BytesIO()
    doc.save(buf)
    return buf.getvalue()


def _build_xlsx_template() -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.title = "Form"
    ws["A1"] = "Company"
    ws["B1"] = "{{company_name}}"
    ws["A2"] = "Total"
    ws["B2"] = "{{contract_amount}}"
    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()


class TestTemplatesAndTargetLock(unittest.TestCase):
    """Verify template field detection, direct template filling, and strict target lock."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.storage = Storage(self.root / "test.db")
        self.upload_dir = self.root / "uploads"
        self.export_dir = self.root / "exports"
        self.thread_id = self.storage.ensure_default_thread()
        self.tm = TargetManager(self.storage)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_docx_template_inspect_and_fill_preserves_structure(self) -> None:
        rec = ingest_uploaded_file(
            self.storage, self.thread_id, "partner_template.docx", _build_docx_template(), upload_dir=self.upload_dir
        )
        inspected = inspect_template_file(rec)
        self.assertTrue(inspected["ok"])
        keys = {f["key"] for f in inspected["fields"]}
        self.assertTrue({"company_name", "email", "contract_amount", "tax_id", "start_date"}.issubset(keys))

        filled = fill_template_file(
            rec,
            {
                "company_name": "NovaCloud",
                "email": "maya@novacloud.io",
                "contract_amount": 4850,
                "tax_id": "US-94-8821904",
                "start_date": "2026-12-15",
            },
            export_dir=self.export_dir,
        )
        self.assertTrue(filled["ok"])
        out_doc = Document(filled["path"])
        all_text = "\n".join(p.text for p in out_doc.paragraphs)
        self.assertIn("NovaCloud", all_text)
        self.assertIn("maya@novacloud.io", all_text)
        self.assertEqual(out_doc.tables[0].rows[0].cells[1].text, "US-94-8821904")
        self.assertEqual(out_doc.tables[0].rows[1].cells[1].text, "2026-12-15")

    def test_xlsx_template_inspect_and_fill(self) -> None:
        rec = ingest_uploaded_file(
            self.storage, self.thread_id, "summary_tmpl.xlsx", _build_xlsx_template(), upload_dir=self.upload_dir
        )
        inspected = inspect_template_file(rec)
        self.assertEqual(inspected["mode"], "xlsx_placeholder")
        filled = fill_template_file(
            rec,
            {"company_name": "Apex Robotics", "contract_amount": 6200},
            export_dir=self.export_dir,
        )
        self.assertTrue(filled["ok"])
        wb = load_workbook(filled["path"])
        self.assertEqual(wb["Form"]["B1"].value, "Apex Robotics")
        self.assertEqual(wb["Form"]["B2"].value, "6200")
        wb.close()

    def test_target_lock_and_create_custom_target_tools(self) -> None:
        unlocked = ActionRegistry(self.storage, self.thread_id, self.tm)
        self.assertEqual(len(_build_tools(unlocked.get_tool_declarations())), 1)

        created = unlocked.execute(
            "create_custom_target",
            {
                "name": "Travel Form",
                "description": "Trip reimbursement",
                "fields": [{"key": "city", "label": "City", "field_type": "text", "required": True}],
            },
        )
        self.assertTrue(created["ok"])
        self.assertEqual(created["target_id"], "custom_travel_form")

        locked = ActionRegistry(
            self.storage, self.thread_id, self.tm, locked_target_id="custom_travel_form"
        )
        blocked = locked.execute(
            "stage_action_draft",
            {"target_id": "onboarding_form", "fields": {"company_name": "Nope"}},
        )
        self.assertFalse(blocked["ok"])
        self.assertIn("Target lock active", blocked["error"])

        allowed = locked.execute(
            "stage_action_draft",
            {"target_id": "custom_travel_form", "fields": {"city": "Tokyo"}},
        )
        self.assertTrue(allowed["ok"])

        intent = parse_user_intent("/fill fill from invoice", ui_mode="smart", locked_target="custom_travel_form")
        self.assertTrue(intent.strict_target_lock)
        self.assertEqual(intent.forced_target, "custom_travel_form")


if __name__ == "__main__":
    unittest.main()
