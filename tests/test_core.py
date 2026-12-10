"""Unit tests for core.config and core.storage."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from core.config import DEFAULT_SETTINGS, UPLOAD_DIR, get_default_model, resolve_api_key, safe_path_within
from core.storage import Storage


class TestCoreConfig(unittest.TestCase):
    """Verify key resolution, defaults, and path traversal guards."""

    def test_resolve_api_key_priority(self) -> None:
        with patch.dict(os.environ, {"GEMINI_API_KEY": "env-key"}, clear=False):
            self.assertEqual(resolve_api_key("session-key"), "session-key")
            self.assertEqual(resolve_api_key("  "), "env-key")

    def test_default_model_env_override(self) -> None:
        with patch.dict(os.environ, {"GEMINI_DEFAULT_MODEL": "gemini-4-hydrogen"}, clear=False):
            self.assertEqual(get_default_model(), "gemini-4-hydrogen")

    def test_safe_path_within_blocks_traversal(self) -> None:
        base = Path(tempfile.mkdtemp()).resolve()
        valid = safe_path_within(base, base / "sub" / "file.txt")
        self.assertEqual(valid, base / "sub" / "file.txt")
        with self.assertRaises(ValueError):
            safe_path_within(base, base.parent / "outside.txt")


class TestCoreStorage(unittest.TestCase):
    """Verify SQLite persistence, cascades, settings, drafts, and audit entries."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self._tmp.name) / "test.db"
        self.storage = Storage(self.db_path)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_thread_lifecycle_and_cascade(self) -> None:
        tid = self.storage.ensure_default_thread()
        self.storage.rename_thread(tid, "Invoice Run")
        self.storage.add_message(tid, "user", "hello", attachments=[{"id": "f1"}])
        self.storage.save_staged_draft(tid, {"target_id": "onboarding_form", "fields": {"a": 1}})
        self.storage.save_file_record(
            {
                "id": "f1",
                "thread_id": tid,
                "filename": "doc.pdf",
                "ext": ".pdf",
                "mime_type": "application/pdf",
                "category": "pdf",
                "size_bytes": 120,
                "path": str(UPLOAD_DIR / "doc.pdf"),
            }
        )

        self.assertEqual(self.storage.list_threads()[0]["title"], "Invoice Run")
        self.assertEqual(len(self.storage.list_messages(tid)), 1)
        self.assertIsNotNone(self.storage.get_staged_draft(tid))

        self.storage.delete_thread(tid)
        self.assertEqual(self.storage.list_messages(tid), [])
        self.assertEqual(self.storage.list_files(tid), [])
        self.assertIsNone(self.storage.get_staged_draft(tid))

    def test_settings_update_and_replace(self) -> None:
        self.assertEqual(self.storage.get_all_settings(), DEFAULT_SETTINGS)
        updated = self.storage.update_settings({"environment": "production", "alert_threshold": 9000})
        self.assertEqual(updated["environment"], "production")
        self.assertEqual(updated["alert_threshold"], 9000)

        self.storage.replace_all_settings(DEFAULT_SETTINGS)
        self.assertEqual(self.storage.get_all_settings()["environment"], "staging")

    def test_records_custom_schemas_and_audit(self) -> None:
        self.storage.save_custom_schema(
            "custom_expense",
            "Expense Claim",
            "Track team expenses",
            [{"key": "amount", "label": "Amount", "field_type": "number", "required": True}],
        )
        self.assertEqual(len(self.storage.list_custom_schemas()), 1)

        rec_id = self.storage.insert_target_record("custom_expense", "Lunch", {"amount": 42})
        self.storage.update_target_record(rec_id, "Team Lunch", {"amount": 45}, "approved")
        rec = self.storage.get_target_record(rec_id)
        self.assertIsNotNone(rec)
        self.assertEqual(rec["data"]["amount"], 45)
        self.assertEqual(rec["status"], "approved")

        audit_id = self.storage.record_audit("custom_expense", "create", "Created claim", {}, rec["data"])
        self.assertEqual(self.storage.get_audit_entry(audit_id)["target_id"], "custom_expense")

        self.storage.delete_custom_schema("custom_expense")
        self.assertIsNone(self.storage.get_custom_schema("custom_expense"))
        self.assertEqual(self.storage.list_target_records("custom_expense"), [])

    def test_delete_file_with_safe_blob_cleanup(self) -> None:
        tid = self.storage.create_thread("Files")
        outside = Path(self._tmp.name) / "outside.txt"
        outside.write_text("keep", encoding="utf-8")
        self.storage.save_file_record(
            {
                "id": "f_out",
                "thread_id": tid,
                "filename": "outside.txt",
                "ext": ".txt",
                "mime_type": "text/plain",
                "category": "unsupported",
                "size_bytes": 4,
                "path": str(outside),
            }
        )
        self.storage.delete_file("f_out", remove_blob=True)
        self.assertIsNone(self.storage.get_file("f_out"))
        self.assertTrue(outside.exists())


if __name__ == "__main__":
    unittest.main()
