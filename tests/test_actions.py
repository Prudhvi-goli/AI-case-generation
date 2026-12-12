"""Unit tests for target adapters, rollback, and ActionRegistry."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from actions.local_targets import TargetManager
from actions.registry import ActionRegistry
from agent.gemini_service import _build_tools
from core.storage import Storage


class TestActionsAndRegistry(unittest.TestCase):
    """Verify validation, staging, commit, custom targets, rollback, and tool schemas."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.storage = Storage(Path(self._tmp.name) / "test.db")
        self.thread_id = self.storage.ensure_default_thread()
        self.tm = TargetManager(self.storage)
        self.registry = ActionRegistry(self.storage, self.thread_id, self.tm)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_tool_declarations_compile_for_gemini(self) -> None:
        decls = self.registry.get_tool_declarations()
        tools = _build_tools(decls)
        self.assertEqual(len(tools), 1)
        self.assertGreaterEqual(len(decls), 5)

    def test_stage_missing_fields_then_commit_and_rollback(self) -> None:
        staged = self.registry.execute(
            "stage_action_draft",
            {
                "target_id": "onboarding_form",
                "fields": {"company_name": "NovaCloud", "contract_amount": "$4,850.00", "junk_key": 1},
                "source_map": {"company_name": "invoice.pdf"},
            },
        )
        self.assertTrue(staged["ok"])
        draft = staged["draft"]
        self.assertEqual(draft["fields"]["contract_amount"], 4850)
        self.assertNotIn("junk_key", draft["fields"])
        self.assertIn("email", draft["missing_fields"])
        self.assertTrue(any("unknown" in w.lower() for w in draft["warnings"]))

        bad_commit = self.registry.execute(
            "commit_staged_action",
            {"target_id": "onboarding_form", "fields": draft["fields"]},
        )
        self.assertFalse(bad_commit["ok"])

        full_fields = {
            "company_name": "NovaCloud",
            "contact_name": "Maya Lin",
            "email": "maya@novacloud.io",
            "category": "Cloud Infrastructure",
            "contract_amount": 4850,
            "start_date": "2026-12-15",
        }
        good_commit = self.registry.execute(
            "commit_staged_action",
            {"target_id": "onboarding_form", "fields": full_fields},
        )
        self.assertTrue(good_commit["ok"])
        self.assertIsNone(self.storage.get_staged_draft(self.thread_id))
        self.assertEqual(len(self.tm.get_adapter("onboarding_form").read_state()), 1)

        audit_id = self.storage.list_audit_log()[0]["id"]
        rb = self.tm.rollback_audit(audit_id)
        self.assertTrue(rb["ok"])
        self.assertEqual(len(self.tm.get_adapter("onboarding_form").read_state()), 0)

    def test_cms_slug_default_and_settings_diff_rollback(self) -> None:
        cms = self.registry.execute(
            "commit_staged_action",
            {
                "target_id": "cms_publisher",
                "fields": {
                    "title": "Q1 AI Rollout!",
                    "category": "Product Launch",
                    "summary": "Summary text",
                    "content_markdown": "# Body",
                },
            },
        )
        self.assertTrue(cms["ok"])
        self.assertEqual(cms["data"]["slug"], "q1-ai-rollout")
        self.assertEqual(cms["data"]["status"], "published")

        staged_cfg = self.registry.execute(
            "stage_action_draft",
            {
                "target_id": "settings_console",
                "fields": {"environment": "production", "alert_threshold": "9500"},
            },
        )
        self.assertEqual(len(staged_cfg["draft"]["diffs"]), 2)

        applied_cfg = self.registry.execute(
            "commit_staged_action",
            {
                "target_id": "settings_console",
                "fields": {"environment": "production", "alert_threshold": 9500},
            },
        )
        self.assertTrue(applied_cfg["ok"])
        self.assertEqual(len(applied_cfg["diffs"]), 2)

        cfg_audit_id = self.storage.list_audit_log()[0]["id"]
        rb = self.tm.rollback_audit(cfg_audit_id)
        self.assertTrue(rb["ok"])
        self.assertEqual(self.storage.get_all_settings()["environment"], "staging")

    def test_custom_target_schema_lifecycle(self) -> None:
        self.storage.save_custom_schema(
            "custom_ticket",
            "IT Ticket",
            "Support intake",
            [{"key": "title", "label": "Title", "field_type": "text", "required": True}],
        )
        res = self.registry.execute(
            "commit_staged_action",
            {"target_id": "custom_ticket", "fields": {"title": "VPN Reset"}},
        )
        self.assertTrue(res["ok"])
        self.assertTrue(any(t["target_id"] == "custom_ticket" for t in self.tm.list_targets()))

    def test_form_record_update_delete_and_rollback(self) -> None:
        adapter = self.tm.get_adapter("onboarding_form")
        created = adapter.apply(
            {
                "company_name": "Hexaniva",
                "contact_name": "Alex",
                "email": "alex@hexaniva.com",
                "category": "Other",
                "contract_amount": 100,
                "start_date": "2026-12-09",
            }
        )
        self.assertTrue(created["ok"])
        rec_id = created["record_id"]

        updated = adapter.update_record(
            rec_id,
            {
                "company_name": "Hexaniva Labs",
                "contact_name": "Alex",
                "email": "alex@hexaniva.com",
                "category": "Security",
                "contract_amount": 250,
                "start_date": "2026-12-09",
            },
        )
        self.assertTrue(updated["ok"])
        self.assertEqual(adapter.read_state()[0]["data"]["company_name"], "Hexaniva Labs")

        update_audit_id = self.storage.list_audit_log()[0]["id"]
        rb = self.tm.rollback_audit(update_audit_id)
        self.assertTrue(rb["ok"])
        self.assertEqual(adapter.read_state()[0]["data"]["company_name"], "Hexaniva")

        deleted = adapter.delete_record(rec_id)
        self.assertTrue(deleted["ok"])
        self.assertEqual(len(adapter.read_state()), 0)

        del_audit_id = self.storage.list_audit_log()[0]["id"]
        rb_del = self.tm.rollback_audit(del_audit_id)
        self.assertTrue(rb_del["ok"])
        self.assertEqual(len(adapter.read_state()), 1)

    def test_ai_inspect_stage_and_commit_saved_form_update(self) -> None:
        created = self.registry.execute(
            "commit_staged_action",
            {
                "target_id": "onboarding_form",
                "fields": {
                    "company_name": "Hexaniva",
                    "contact_name": "Alex",
                    "email": "alex@hexaniva.com",
                    "category": "Other",
                    "contract_amount": 100,
                    "start_date": "2026-12-09",
                },
            },
        )
        self.assertTrue(created["ok"])
        rec_id = created["record_id"]

        schema_res = self.registry.execute("get_target_schema", {"target_id": "onboarding_form"})
        self.assertEqual(schema_res["current_state"]["recent_records"][0]["record_id"], rec_id)

        staged = self.registry.execute(
            "stage_action_draft",
            {"target_id": "onboarding_form", "record_id": rec_id, "fields": {"contract_amount": 500}},
        )
        self.assertTrue(staged["ok"])
        self.assertEqual(staged["draft"]["record_id"], rec_id)
        self.assertTrue(any(d["key"] == "contract_amount" and d["new"] == 500 for d in staged["draft"]["diffs"]))

        committed = self.registry.execute(
            "commit_staged_action",
            {"target_id": "onboarding_form", "record_id": rec_id, "fields": {"contract_amount": 750}},
        )
        self.assertTrue(committed["ok"])
        records = self.tm.get_adapter("onboarding_form").read_state()
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0]["data"]["contract_amount"], 750)

    def test_partial_case_builder_stage_preserves_existing_fields(self) -> None:
        slides = [
            {
                "slide_no": 1,
                "slide_title": "Slide - 1",
                "image_ids": [],
                "questions": [{"question_type": "MCQ", "question": "Q1", "options": ["A", "B"], "answer": "A"}],
            }
        ]
        first = self.registry.execute(
            "stage_action_draft",
            {
                "target_id": "case_builder",
                "fields": {
                    "case_name": "Liver Case",
                    "case_category": "Liver",
                    "case_description": "Original description.",
                    "slides_json": slides,
                },
                "notes": "Initial draft",
            },
        )
        self.assertTrue(first["ok"])

        updated = self.registry.execute(
            "stage_action_draft",
            {
                "target_id": "case_builder",
                "fields": {"case_category": "Bleed"},
            },
        )
        self.assertTrue(updated["ok"])
        fields = updated["draft"]["fields"]
        self.assertEqual(fields["case_category"], "Bleed")
        self.assertEqual(fields["case_name"], "Liver Case")
        self.assertEqual(fields["case_description"], "Original description.")
        self.assertEqual(len(fields["slides_json"]), len(first["draft"]["fields"]["slides_json"]))

    def test_broken_slides_json_repair_preserves_draft_and_update_case_slide(self) -> None:
        import json

        from actions.case_api import normalize_case_payload

        mixed_escaped = (
            '[{"slide_no": 1, "slide_title": "Slide 1", "image_ids": [], '
            '"questions": [{"question_type": "MCQ", "question": "Q1?", '
            '"options": ["Yes", "No"], "answer": "Yes", '
            '"seconds_per_item": 10, "explanation": \\"Mixed quotes repaired cleanly."}]}]'
        )
        norm, warns = normalize_case_payload({"case_name": "Repair Test", "slides_json": mixed_escaped})
        self.assertEqual(len(norm["slides"]), 1)
        self.assertEqual(warns, [])

        nested_q_str = (
            '[{"question_no": 1, "question_type": "MCQ", "question": "Q1?", '
            '"options": ["Yes", "No"], "answer": "Yes"}, '
            '{"question_no": 2, "question_type": "Rapid", "question": "Rapid", '
            '"items": [{"statement": "Test ______", "answer": "ok"}], "seconds_per_item": 15}]'
        )
        nested_str_slides = [
            {
                "slide_no": 1,
                "slide_title": "Clinical Presentation",
                "questions": [nested_q_str],
            }
        ]
        norm_nested, warns_nested = normalize_case_payload({"case_name": "Nested", "slides": nested_str_slides})
        self.assertEqual(warns_nested, [])
        self.assertEqual(len(norm_nested["slides"][0]["questions"]), 2)
        self.assertEqual(norm_nested["slides"][0]["slide_title"], "Slide - 1")
        self.assertEqual(norm_nested["slides"][0]["questions"][0]["question"], "Q1?")
        self.assertEqual(norm_nested["slides"][0]["questions"][1]["question_type"], "Rapid")

        self.registry.execute(
            "stage_action_draft",
            {
                "target_id": "case_builder",
                "fields": {
                    "case_name": "Vascular Case",
                    "case_category": "Vascular",
                    "case_description": "Angiogram deck",
                    "slides": [
                        {
                            "slide_no": 1,
                            "slide_title": "Slide 1",
                            "questions": [{"question_type": "MCQ", "question": "Keep me?", "options": ["A", "B"], "answer": "A"}],
                        }
                    ],
                },
            },
        )
        bad = self.registry.execute(
            "stage_action_draft",
            {
                "target_id": "case_builder",
                "fields": {"slides_json": "[{not valid json at all"},
            },
        )
        self.assertFalse(bad["ok"])
        kept_slides = json.loads(self.storage.get_staged_draft(self.thread_id)["fields"]["slides_json"])
        self.assertEqual(len(kept_slides), 1)

        incomplete = self.registry.execute(
            "stage_action_draft",
            {
                "target_id": "case_builder",
                "fields": {
                    "slides": [
                        {
                            "slide_no": 1,
                            "slide_title": "Slide 1",
                            "questions": [
                                {"question_type": "Jumbling", "question": "Match?", "left_items": ["A", "B"]},
                                {"question_type": "MCQ", "question": "Pick?", "options": []},
                            ],
                        }
                    ]
                },
            },
        )
        self.assertFalse(incomplete["ok"])
        self.assertIn("Jumbling", incomplete["error"])
        self.assertIn("options", incomplete["error"])

        patched = self.registry.execute(
            "update_case_slide",
            {
                "slide_no": 7,
                "slide_title": "Slide 7",
                "questions": [
                    {
                        "question_type": "Rapid",
                        "question": "Rapid vascular check",
                        "seconds_per_item": 15,
                        "items": [{"statement": "Coil target is ______.", "answer": "GDA"}],
                    }
                ],
            },
        )
        self.assertTrue(patched["ok"])
        final_slides = json.loads(patched["draft"]["fields"]["slides_json"])
        self.assertEqual([s["slide_no"] for s in final_slides], [1, 7])
        self.assertEqual(final_slides[1]["questions"][0]["seconds_per_item"], 15)


if __name__ == "__main__":
    unittest.main()
