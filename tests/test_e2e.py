"""End-to-end UI AppTest verification for main case buttons, AI side drawer, and full Case Preview."""

from __future__ import annotations

import json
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
    """Exercise the Streamlit Case Studio UI and Case Preview flow with temporary storage."""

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

    def test_main_buttons_ai_drawer_and_full_case_preview(self) -> None:
        storage = Storage(self.db_path)
        tid = storage.ensure_default_thread()

        def fake_turn(**kwargs):
            exec_fn = kwargs["tool_executor"]
            img_file = next(
                f for f in Storage(self.db_path).list_files(tid) if f["category"] == "image"
            )
            slides = [
                {
                    "slide_title": "Slide - 1",
                    "image_ids": [img_file["id"]],
                    "questions": [
                        {
                            "question": "What is the most likely diagnosis?",
                            "options": [
                                "Hepatic artery pseudoaneurysm",
                                "Hypervascular metastasis",
                                "Haemangioma",
                            ],
                            "correct_index": 0,
                        },
                        {
                            "question": "Which imaging modality confirms the lesion?",
                            "options": ["CT Angiography", "Plain X-ray"],
                            "correct_index": 0,
                        },
                    ],
                },
                {
                    "slide_title": "Slide - 2",
                    "image_ids": [],
                    "questions": [
                        {
                            "question": "Single follow-up management question?",
                            "options": ["Endovascular embolization", "Observation"],
                            "correct_index": 0,
                        }
                    ],
                },
            ]
            staged = exec_fn(
                "stage_action_draft",
                {
                    "target_id": "case_builder",
                    "fields": {
                        "case_name": "Hepatic Artery Pseudoaneurysm",
                        "case_category": "Vascular",
                        "case_description": "45-year-old presenting with abdominal pain and enhancing right lobe liver lesion.",
                        "slides_json": json.dumps(slides),
                    },
                },
            )
            return AgentTurnResult(
                reply_text="Generated Hepatic Artery Pseudoaneurysm case. Click Preview to review.",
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

            main_labels = [b.label for b in at.main.button]
            self.assertIn("Create case with AI", main_labels)
            self.assertIn("Create case", main_labels)
            self.assertTrue(at.button(key="create_case_btn").disabled)
            self.assertFalse(at.button(key="create_case_ai_btn").disabled)

            at.sidebar.button(key="load_samples_btn").click().run()
            self.assertEqual(len(at.exception), 0, f"Sample load failed: {at.exception}")

            at.button(key="create_case_ai_btn").click().run()
            self.assertEqual(len(at.exception), 0, f"Open AI drawer failed: {at.exception}")
            self.assertTrue(at.session_state["ai_drawer_open"])
            self.assertEqual(len(at.pills), 0)
            self.assertEqual(at.button(key=f"preview_btn_{tid}").label, "Preview")

            at.chat_input[0].set_value("Create a case with 2 slides from this image").run()
            self.assertEqual(len(at.exception), 0, f"Drawer chat submit failed: {at.exception}")
            self.assertTrue(at.session_state["ai_drawer_open"])

            at.button(key=f"preview_btn_{tid}").click().run()
            self.assertEqual(len(at.exception), 0, f"Preview page failed: {at.exception}")
            self.assertEqual(at.session_state["active_view"], "preview")
            self.assertFalse(at.session_state["ai_drawer_open"])
            self.assertEqual(len(at.sidebar.button), 0, "Sidebar must be hidden in Case Preview.")

            md_text = " ".join(m.value for m in at.markdown)
            cap_text = " ".join(c.value for c in at.caption)
            self.assertIn("Case Description", md_text)
            self.assertIn("Vascular", cap_text)
            self.assertIn("Question 1 Of 2", md_text)
            self.assertIn("What is the most likely diagnosis?", md_text)
            self.assertEqual(len(at.progress), 1, "Multi-question slide must show progress bar.")
            self.assertEqual(at.progress[0].value, 0)

            at.button(key=f"pv_opt_{tid}_0_0_0").click().run()
            at.button(key=f"pv_submit_{tid}_0_0").click().run()
            self.assertEqual(len(at.exception), 0, f"Question submit failed: {at.exception}")
            self.assertEqual(at.progress[0].value, 50, "1 of 2 questions completed should show 50%.")

            at.button(key=f"pv_next_q_{tid}_0").click().run()
            self.assertEqual(len(at.exception), 0, f"Next question failed: {at.exception}")
            self.assertIn("Question 2 Of 2", " ".join(m.value for m in at.markdown))

            at.button(key=f"pv_slide_tab_{tid}_1").click().run()
            self.assertEqual(len(at.exception), 0, f"Slide 2 tab failed: {at.exception}")
            self.assertEqual(len(at.progress), 0, "Single-question slide must NOT show progress bar.")

            at.button(key="pv_upload_btn").click().run()
            self.assertEqual(len(at.exception), 0, f"Upload case failed: {at.exception}")
            saved_cases = TargetManager(Storage(self.db_path)).get_adapter("case_builder").read_state()
            self.assertEqual(len(saved_cases), 1)
            self.assertEqual(saved_cases[0]["title"], "Hepatic Artery Pseudoaneurysm")

            at.button(key="pv_back_btn").click().run()
            self.assertEqual(len(at.exception), 0, f"Back button failed: {at.exception}")
            self.assertEqual(at.session_state["active_view"], "studio")
            self.assertTrue(at.session_state["ai_drawer_open"])

            at.button(key=f"preview_btn_{tid}").click().run()
            at.button(key="pv_cancel_btn").click().run()
            self.assertEqual(len(at.exception), 0, f"Cancel button failed: {at.exception}")
            self.assertEqual(at.session_state["active_view"], "studio")
            self.assertFalse(at.session_state["ai_drawer_open"])

    def test_forms_page_removed(self) -> None:
        self.assertFalse((APP_ROOT / "app_pages" / "forms.py").exists())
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
            self.assertEqual(len(at.exception), 0)
            with self.assertRaises(ValueError):
                at.switch_page("app_pages/forms.py").run()

    def test_empty_preview_template_shows_zero_questions_and_clean_layout(self) -> None:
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
            at.session_state["active_view"] = "preview"
            at.run()
            self.assertEqual(len(at.exception), 0, f"Empty preview template failed: {at.exception}")
            md_text = " ".join(m.value for m in at.markdown)
            cap_text = " ".join(c.value for c in at.caption)
            self.assertIn("Untitled Case", md_text)
            self.assertIn("Case Description", md_text)
            self.assertIn("Category", cap_text)
            self.assertIn("0", md_text)
            self.assertNotIn("Hepatic Artery Pseudoaneurysm", md_text)
            self.assertEqual(len(at.progress), 0)
            self.assertTrue(at.button(key="pv_upload_btn").disabled)
            self.assertEqual(at.button(key=f"pv_slide_tab_{tid}_0").label, "Slide - 1")

    def test_five_question_types_rapid_one_at_a_time_and_attachment_ids(self) -> None:
        from actions.local_targets import TargetManager as TM
        from actions.registry import ActionRegistry

        storage = Storage(self.db_path)
        tid = storage.ensure_default_thread()
        with (
            patch.dict(os.environ, {"AI_POC_DB_PATH": str(self.db_path)}, clear=False),
            patch("core.config.UPLOAD_DIR", self.upload_dir),
            patch("ingestion.dispatcher.UPLOAD_DIR", self.upload_dir),
            patch("ui.samples.UPLOAD_DIR", self.upload_dir),
            patch("ui.chat_view._cached_models", return_value=["gemini-3.5-flash"]),
            patch("core.config.resolve_api_key", return_value="test-key"),
        ):
            from ui.samples import load_sample_pack

            files = load_sample_pack(storage, tid, upload_dir=self.upload_dir)
            img_id = next(f["id"] for f in files if f["category"] == "image")

            reg = ActionRegistry(storage, tid, TM(storage))
            slides = [
                {
                    "slide_no": 1,
                    "slide_title": "Slide - 1",
                    "image_ids": [img_id, "missing_bad_id"],
                    "questions": [
                        {
                            "question_type": "MCQ",
                            "question": "Pick diagnosis",
                            "options": ["Pseudoaneurysm", "Cyst"],
                            "answer": "Pseudoaneurysm",
                        },
                        {
                            "question_type": "Fill in the blanks",
                            "question": "Enhances like the ______.",
                            "accepted_answers": ["aorta"],
                        },
                    ],
                },
                {
                    "slide_no": 2,
                    "slide_title": "Slide - 2",
                    "image_ids": [img_id],
                    "questions": [
                        {
                            "question_type": "Mark the spot",
                            "question": "Tap the lesion.",
                            "hotspot": {"image_id": img_id, "x_pct": 33.6, "y_pct": 38.4, "radius_pct": 6.5},
                        }
                    ],
                },
                {
                    "slide_no": 3,
                    "slide_title": "Slide - 3",
                    "image_ids": [img_id],
                    "questions": [
                        {
                            "question_type": "Jumbling",
                            "question": "Match each phase to the step.",
                            "left_items": ["Phase 1", "Phase 2", "Phase 3"],
                            "correct_order": ["Access", "Coil", "Confirm"],
                        }
                    ],
                },
                {
                    "slide_no": 4,
                    "slide_title": "Slide - 4",
                    "image_ids": [img_id],
                    "questions": [
                        {
                            "question_type": "Rapid",
                            "question": "Rapid fire dash in 10s",
                            "seconds_per_item": 10,
                            "items": [
                                {"statement": "First rapid dash: ______ vein supplies the liver.", "answer": "portal"},
                                {"statement": "Second rapid statement hidden initially: ______ phase.", "answer": "arterial"},
                            ],
                        }
                    ],
                },
            ]
            staged = reg.execute(
                "stage_action_draft",
                {
                    "target_id": "case_builder",
                    "fields": {
                        "case_name": "Hepatic Artery Pseudoaneurysm",
                        "case_category": "Bleed",
                        "thumbnail_id": img_id,
                        "case_description": "Full 5-type case test.",
                        "slides_json": json.dumps(slides),
                    },
                },
            )
            self.assertTrue(staged["ok"])
            self.assertTrue(any("missing_bad_id" in w for w in staged["draft"]["warnings"]))
            saved_slides = json.loads(staged["draft"]["fields"]["slides_json"])
            self.assertEqual(saved_slides[0]["image_ids"], [img_id])

            at = AppTest.from_file(str(APP_ROOT / "app.py"), default_timeout=20)
            at.session_state["active_thread_id"] = tid
            at.session_state["session_gemini_key"] = "test-key"
            at.session_state["active_view"] = "preview"
            at.run()
            self.assertEqual(len(at.exception), 0, f"5-type preview failed: {at.exception}")

            at.button(key=f"pv_next_q_{tid}_0").click().run()
            at.text_input(key=f"pv_blank_{tid}_0_1").set_value("aorta")
            at.button(key=f"pv_submit_{tid}_0_1").click().run()
            self.assertTrue(any("Correct" in s.value for s in at.success))

            at.button(key=f"pv_slide_tab_{tid}_1").click().run()
            self.assertTrue(at.button(key=f"pv_submit_{tid}_1_0").disabled)
            at.session_state[f"pv_spot_ccv2_{tid}_1_0"] = {"point": {"x_pct": 34.0, "y_pct": 38.0}}
            at.run()
            at.button(key=f"pv_submit_{tid}_1_0").click().run()
            self.assertTrue(any("Abnormality matched!" in s.value for s in at.success))

            at.button(key=f"pv_slide_tab_{tid}_2").click().run()
            self.assertEqual(len(at.exception), 0)
            at.session_state[f"pv_jumble_{tid}_2_0"] = {"order": ["Access", "Coil", "Confirm"]}
            at.run()
            at.button(key=f"pv_submit_{tid}_2_0").click().run()
            self.assertTrue(any("All 3 / 3 positions matched!" in s.value for s in at.success))

            at.button(key=f"pv_slide_tab_{tid}_3").click().run()
            at.session_state[f"pv_rapid_ans_{tid}_3_0"] = {0: True}
            at.run()
            self.assertEqual(len(at.exception), 0, f"Legacy rapid bool state crashed: {at.exception}")
            md_s4 = " ".join(m.value for m in at.markdown)
            self.assertIn("First rapid dash", md_s4)
            self.assertNotIn("Second rapid statement hidden initially", md_s4)

            at.text_input(key=f"pv_rapid_dash_{tid}_3_0_0").set_value("portal").run()
            at.button(key=f"pv_rapid_submit_{tid}_3_0_0").click().run()
            self.assertTrue(any("Correct!" in s.value for s in at.success))
            self.assertEqual(at.button(key=f"pv_rapid_retry_{tid}_3_0_0").label, "Retry (10s)")
            at.button(key=f"pv_rapid_next_{tid}_3_0").click().run()
            md_s4_next = " ".join(m.value for m in at.markdown)
            self.assertNotIn("First rapid dash", md_s4_next)
            self.assertIn("Second rapid statement hidden initially", md_s4_next)
            at.button(key=f"pv_slide_tab_{tid}_2").click().run()
            at.session_state[f"pv_rapid_ts_{tid}_3_0_1"] = 0.0
            at.button(key=f"pv_slide_tab_{tid}_3").click().run()
            self.assertGreater(float(at.session_state[f"pv_rapid_ts_{tid}_3_0_1"]), 1.0)

    def test_preview_auto_generates_course_when_chat_had_no_staged_case(self) -> None:
        storage = Storage(self.db_path)
        tid = storage.ensure_default_thread()
        call_count = 0

        def fake_turn(**kwargs):
            nonlocal call_count
            call_count += 1
            if call_count == 1:
                return AgentTurnResult(reply_text="I see a liver CT scan.", model_used=kwargs["model_name"])
            exec_fn = kwargs["tool_executor"]
            img_id = next(f["id"] for f in Storage(self.db_path).list_files(tid) if f["category"] == "image")
            staged = exec_fn(
                "stage_action_draft",
                {
                    "target_id": "case_builder",
                    "fields": {
                        "case_name": "Auto Generated Bleed Case",
                        "case_category": "Bleed",
                        "thumbnail_id": img_id,
                        "case_description": "Auto generated from chat and attached image.",
                        "slides_json": [
                            {
                                "slide_no": 1,
                                "slide_title": "Slide - 1",
                                "image_ids": [img_id],
                                "questions": [
                                    {
                                        "question_type": "MCQ",
                                        "question": "Generated question from image?",
                                        "options": ["Option A", "Option B"],
                                        "answer": "Option A",
                                    }
                                ],
                            }
                        ],
                    },
                },
            )
            return AgentTurnResult(
                reply_text="Case created.",
                model_used=kwargs["model_name"],
                staged_draft=staged.get("draft"),
            )

        with (
            patch.dict(os.environ, {"AI_POC_DB_PATH": str(self.db_path)}, clear=False),
            patch("core.config.UPLOAD_DIR", self.upload_dir),
            patch("ingestion.dispatcher.UPLOAD_DIR", self.upload_dir),
            patch("ui.samples.UPLOAD_DIR", self.upload_dir),
            patch("ui.chat_view._cached_models", return_value=["gemini-3.5-flash"]),
            patch("ui.chat_view.run_agent_turn", side_effect=fake_turn),
            patch("core.config.resolve_api_key", return_value="test-key"),
        ):
            at = AppTest.from_file(str(APP_ROOT / "app.py"), default_timeout=20)
            at.session_state["active_thread_id"] = tid
            at.session_state["session_gemini_key"] = "test-key"
            at.run()
            at.sidebar.button(key="load_samples_btn").click().run()
            at.button(key="create_case_ai_btn").click().run()
            at.chat_input[0].set_value("Analyze this image").run()
            self.assertEqual(call_count, 1)
            self.assertIsNone(Storage(self.db_path).get_staged_draft(tid))

            at.button(key=f"preview_btn_{tid}").click().run()
            self.assertEqual(len(at.exception), 0, f"Auto-generate on Preview failed: {at.exception}")
            self.assertEqual(call_count, 2)
            self.assertEqual(at.session_state["active_view"], "preview")
            md_text = " ".join(m.value for m in at.markdown)
            self.assertIn("Auto Generated Bleed Case", md_text)
            self.assertIn("Generated question from image?", md_text)

    def test_categories_desc_limit_single_thumb_and_slide_vs_spot_images(self) -> None:
        from io import BytesIO
        from PIL import Image
        from actions.case_api import CASE_CATEGORIES, MAX_CASE_DESCRIPTION_CHARS, normalize_case_payload
        from ingestion.dispatcher import ingest_uploaded_file

        self.assertEqual(
            CASE_CATEGORIES,
            (
                "Chest",
                "Gastrointestinal",
                "Liver",
                "Genitourinary",
                "Vascular",
                "Lymphatics",
                "Trauma",
                "Venous",
                "Bleed",
                "Women’s health",
                "Men’s health",
                "Bundle",
            ),
        )

        storage = Storage(self.db_path)
        tid = storage.ensure_default_thread()
        with (
            patch.dict(os.environ, {"AI_POC_DB_PATH": str(self.db_path)}, clear=False),
            patch("core.config.UPLOAD_DIR", self.upload_dir),
            patch("ingestion.dispatcher.UPLOAD_DIR", self.upload_dir),
            patch("ui.chat_view._cached_models", return_value=["gemini-3.5-flash"]),
            patch("core.config.resolve_api_key", return_value="test-key"),
        ):
            img_recs = []
            for idx in range(3):
                buf = BytesIO()
                Image.new("RGB", (60, 60), color=(20 * idx, 80, 120)).save(buf, format="PNG")
                img_recs.append(
                    ingest_uploaded_file(storage, tid, f"scan_{idx}.png", buf.getvalue(), upload_dir=self.upload_dir)
                )
            ids = [r["id"] for r in img_recs]

            norm_wh, warns_wh = normalize_case_payload(
                {
                    "case_name": "Pelvic Case",
                    "case_category": "Women's health",
                    "thumbnail_id": [ids[0], ids[1]],
                    "case_description": "A" * 2500,
                    "slides_json": [],
                },
                valid_file_ids=set(ids),
            )
            self.assertEqual(norm_wh["category"], "Women’s health")
            self.assertEqual(norm_wh["thumbnail_id"], ids[0])
            self.assertEqual(len(norm_wh["case_description"]), MAX_CASE_DESCRIPTION_CHARS)
            self.assertTrue(any("Only one thumbnail" in w for w in warns_wh))
            self.assertTrue(any("2000" in w for w in warns_wh))

            norm_bad, warns_bad = normalize_case_payload({"case_name": "X", "case_category": "Cardiology"})
            self.assertEqual(norm_bad["category"], "Bundle")
            self.assertTrue(any("Cardiology" in w for w in warns_bad))

            slides = [
                {
                    "slide_no": 1,
                    "slide_title": "Slide - 1",
                    "image_ids": [ids[0], ids[1]],
                    "questions": [
                        {
                            "question_type": "MCQ",
                            "question": "Check slide images",
                            "options": ["Yes", "No"],
                            "answer": "Yes",
                        },
                        {
                            "question_type": "Mark the spot",
                            "question": "Identify specific point on abnormality image",
                            "hotspot": {"image_id": ids[2], "x_pct": 40.0, "y_pct": 50.0, "radius_pct": 8.0},
                        },
                    ],
                },
                {
                    "slide_no": 2,
                    "slide_title": "Slide - 2",
                    "image_ids": [ids[1]],
                    "questions": [
                        {
                            "question_type": "MCQ",
                            "question": "Slide 2 question",
                            "options": ["A", "B"],
                            "answer": "A",
                        }
                    ],
                },
            ]
            storage.save_staged_draft(
                tid,
                {
                    "target_id": "case_builder",
                    "target_name": "Interactive Case Builder",
                    "fields": {
                        "case_name": "Multi Image Bleed Case",
                        "case_category": "Bleed",
                        "thumbnail_id": ids[0],
                        "case_description": "Detailed case history.",
                        "slides_json": json.dumps(slides),
                    },
                },
            )

            at = AppTest.from_file(str(APP_ROOT / "app.py"), default_timeout=20)
            at.session_state["active_thread_id"] = tid
            at.session_state["session_gemini_key"] = "test-key"
            at.session_state["active_view"] = "preview"
            at.run()
            self.assertEqual(len(at.exception), 0, f"Multi-image preview failed: {at.exception}")
            self.assertIn("1 / 2", " ".join(c.value for c in at.caption))

            at.button(key=f"pv_img_next_{tid}_0").click().run()
            self.assertIn("2 / 2", " ".join(c.value for c in at.caption))

            at.button(key=f"pv_next_q_{tid}_0").click().run()
            self.assertEqual(len(at.exception), 0)
            self.assertIn("2 / 2", " ".join(c.value for c in at.caption))
            self.assertTrue(at.button(key=f"pv_submit_{tid}_0_1").disabled)
            at.session_state[f"pv_spot_ccv2_{tid}_0_1"] = {"point": {"x_pct": 40.0, "y_pct": 50.0}}
            at.run()
            at.button(key=f"pv_submit_{tid}_0_1").click().run()
            self.assertTrue(any("Abnormality matched!" in s.value for s in at.success))
            at.button(key=f"pv_spot_clear_{tid}_0_1").click().run()
            self.assertTrue(at.button(key=f"pv_submit_{tid}_0_1").disabled)

            at.button(key=f"pv_slide_tab_{tid}_1").click().run()
            self.assertIn("Multi Image Bleed Case", " ".join(m.value for m in at.markdown))
            self.assertIn("Bleed", " ".join(c.value for c in at.caption))

    def test_upload_persists_draft_updates_in_place_and_switches_saved_cases(self) -> None:
        storage = Storage(self.db_path)
        tid1 = storage.ensure_default_thread()
        tid2 = storage.create_thread("Second Case Thread")

        from io import BytesIO
        from PIL import Image
        from ingestion.dispatcher import ingest_uploaded_file

        png_buf = BytesIO()
        Image.new("RGB", (20, 20), color=(90, 90, 90)).save(png_buf, format="PNG")
        ingest_uploaded_file(storage, tid1, "scan.png", png_buf.getvalue(), upload_dir=self.upload_dir)
        ingest_uploaded_file(storage, tid1, "scan.png", png_buf.getvalue(), upload_dir=self.upload_dir)

        storage.save_staged_draft(
            tid1,
            {
                "target_id": "case_builder",
                "target_name": "Interactive Case Builder",
                "fields": {
                    "case_name": "Case One",
                    "case_category": "Liver",
                    "case_description": "First uploaded case.",
                    "slides_json": json.dumps(
                        [
                            {
                                "slide_no": 1,
                                "slide_title": "Slide - 1",
                                "image_ids": [],
                                "questions": [{"question_type": "MCQ", "question": "Q1", "options": ["A", "B"], "answer": "A"}],
                            }
                        ]
                    ),
                },
            },
        )
        TargetManager(storage).get_adapter("case_builder").apply(
            {
                "case_name": "Case Two",
                "case_category": "Chest",
                "case_description": "Second saved case.",
                "source_thread_id": tid2,
                "slides_json": json.dumps(
                    [
                        {
                            "slide_no": 1,
                            "slide_title": "Slide - 1",
                            "image_ids": [],
                            "questions": [{"question_type": "MCQ", "question": "Q2", "options": ["X", "Y"], "answer": "X"}],
                        }
                    ]
                ),
            }
        )

        with (
            patch.dict(os.environ, {"AI_POC_DB_PATH": str(self.db_path)}, clear=False),
            patch("core.config.UPLOAD_DIR", self.upload_dir),
            patch("ui.chat_view._cached_models", return_value=["gemini-3.5-flash"]),
            patch("core.config.resolve_api_key", return_value="test-key"),
        ):
            at = AppTest.from_file(str(APP_ROOT / "app.py"), default_timeout=20)
            at.session_state["active_thread_id"] = tid1
            at.session_state["session_gemini_key"] = "test-key"
            at.session_state["active_view"] = "preview"
            at.run()

            at.button(key="pv_upload_btn").click().run()
            self.assertEqual(len(at.exception), 0, f"First upload failed: {at.exception}")
            saved = TargetManager(Storage(self.db_path)).get_adapter("case_builder").read_state()
            self.assertEqual(len(saved), 2)
            kept = Storage(self.db_path).get_staged_draft(tid1)
            self.assertIsNotNone(kept)
            rec1_id = kept["record_id"]

            kept["fields"]["case_category"] = "Bleed"
            Storage(self.db_path).save_staged_draft(tid1, kept)
            at.run()
            at.button(key="pv_upload_btn").click().run()
            saved_after = TargetManager(Storage(self.db_path)).get_adapter("case_builder").read_state()
            self.assertEqual(len(saved_after), 2, "Re-uploading edited case must update in place, not duplicate.")
            rec1 = next(r for r in saved_after if r["id"] == rec1_id)
            self.assertEqual(rec1["data"]["case_category"], "Bleed")

            at.button(key="pv_cancel_btn").click().run()
            self.assertEqual(at.session_state["active_view"], "studio")
            at.sidebar.button(key=f"load_case_prev_{saved_after[0]['id']}").click().run()
            self.assertEqual(at.session_state["active_view"], "preview")
            self.assertEqual(len(at.exception), 0)

    def test_chat_drawer_renders_slide_question_list_and_spot_overlay(self) -> None:
        from actions.local_targets import TargetManager as TM
        from actions.registry import ActionRegistry
        from ui.samples import load_sample_pack

        storage = Storage(self.db_path)
        tid = storage.ensure_default_thread()
        with (
            patch.dict(os.environ, {"AI_POC_DB_PATH": str(self.db_path)}, clear=False),
            patch("core.config.UPLOAD_DIR", self.upload_dir),
            patch("ingestion.dispatcher.UPLOAD_DIR", self.upload_dir),
            patch("ui.samples.UPLOAD_DIR", self.upload_dir),
            patch("ui.chat_view._cached_models", return_value=["gemini-3.5-flash"]),
            patch("core.config.resolve_api_key", return_value="test-key"),
        ):
            files = load_sample_pack(storage, tid, upload_dir=self.upload_dir)
            img_id = next(f["id"] for f in files if f["category"] == "image")
            reg = ActionRegistry(storage, tid, TM(storage))
            staged = reg.execute(
                "stage_action_draft",
                {
                    "target_id": "case_builder",
                    "fields": {
                        "case_name": "GDA Pseudoaneurysm Chat Review",
                        "case_category": "Vascular",
                        "thumbnail_id": img_id,
                        "case_description": "Full vascular case review in chat.",
                        "slides": [
                            {
                                "slide_no": 1,
                                "slide_title": "Slide 1",
                                "description": "Baseline CT evaluation.",
                                "image_ids": [img_id],
                                "questions": [
                                    {"question_type": "MCQ", "question": "Diagnosis?", "options": ["PSA", "Cyst"], "answer": "PSA"},
                                    {"question_type": "Fill in the blanks", "question": "Vessel is ______.", "accepted_answers": ["GDA"]},
                                ],
                            },
                            {
                                "slide_no": 2,
                                "slide_title": "Slide 2",
                                "description": "Angiogram abnormality check.",
                                "image_ids": [img_id],
                                "questions": [
                                    {
                                        "question_type": "Mark the spot",
                                        "question": "Locate the pseudoaneurysm.",
                                        "image_id": img_id,
                                        "hotspot": {"image_id": img_id, "x_pct": 33.6, "y_pct": 38.4, "radius_pct": 8.0},
                                    },
                                    {
                                        "question_type": "Rapid",
                                        "question": "Rapid check",
                                        "seconds_per_item": 15,
                                        "items": [{"statement": "First-line fix is ______.", "answer": "coiling"}],
                                    },
                                ],
                            },
                        ],
                    },
                },
            )
            self.assertTrue(staged["ok"])

            at = AppTest.from_file(str(APP_ROOT / "app.py"), default_timeout=20)
            at.session_state["active_thread_id"] = tid
            at.session_state["session_gemini_key"] = "test-key"
            at.run()
            at.button(key="create_case_ai_btn").click().run()
            self.assertEqual(len(at.exception), 0, f"Chat summary drawer crashed: {at.exception}")

            all_md = " ".join(m.value for m in at.markdown)
            all_cap = " ".join(c.value for c in at.caption)
            self.assertIn("GDA Pseudoaneurysm Chat Review", all_md)
            self.assertIn("Full vascular case review in chat.", all_md)
            self.assertIn("Baseline CT evaluation.", all_md)
            self.assertIn("Angiogram abnormality check.", all_md)
            self.assertIn("Diagnosis?", all_md)
            self.assertIn("Locate the pseudoaneurysm.", all_md)
            self.assertIn("Abnormality image:", all_cap)
            self.assertIn("target highlighted in green", all_cap)
            self.assertNotIn("Target point: X =", all_cap)
            self.assertNotIn("Action Workbench", all_md + " " + all_cap)
            self.assertNotIn(img_id, all_cap)
            self.assertIn("Timer: 15s per item", all_cap)

    def test_chat_summary_only_on_change_and_case_price_handling(self) -> None:
        from agent.gemini_service import AgentTurnResult

        storage = Storage(self.db_path)
        tid = storage.ensure_default_thread()
        call_no = 0

        def fake_turn(**kwargs):
            nonlocal call_no
            call_no += 1
            executor = kwargs["tool_executor"]
            if call_no == 1:
                staged = executor(
                    "stage_case_builder",
                    {
                        "case_name": "Price & Snapshot Case",
                        "case_category": "Liver",
                        "case_description": "Turn 1 created without price.",
                        "slides": [
                            {
                                "slide_no": 1,
                                "slide_title": "Slide 1",
                                "description": "CT abdomen",
                                "image_ids": [],
                                "questions": [
                                    {
                                        "question_no": 1,
                                        "question_type": "MCQ",
                                        "question": "Primary organ involved?",
                                        "options": ["Liver", "Spleen"],
                                        "answer": "Liver",
                                        "explanation": "Lesion is in the right hepatic lobe.",
                                    }
                                ],
                            }
                        ],
                    },
                )
                return AgentTurnResult(
                    reply_text="Created case without price (left empty).",
                    model_used=kwargs["model_name"],
                    tool_trace=[{"tool": "stage_case_builder", "args": {}, "result": staged}],
                    staged_draft=staged.get("draft"),
                )
            if call_no == 2:
                return AgentTurnResult(
                    reply_text="Q1 answer is Liver based on the right lobe lesion.",
                    model_used=kwargs["model_name"],
                    tool_trace=[],
                    staged_draft=storage.get_staged_draft(tid),
                )
            staged = executor(
                "stage_action_draft",
                {"target_id": "case_builder", "fields": {"price": "$35"}},
            )
            return AgentTurnResult(
                reply_text="Updated case price to $35.00 USD.",
                model_used=kwargs["model_name"],
                tool_trace=[{"tool": "stage_action_draft", "args": {"fields": {"price": "$35"}}, "result": staged}],
                staged_draft=staged.get("draft"),
            )

        with (
            patch.dict(os.environ, {"AI_POC_DB_PATH": str(self.db_path)}, clear=False),
            patch("core.config.UPLOAD_DIR", self.upload_dir),
            patch("ui.chat_view._cached_models", return_value=["gemini-3.5-flash"]),
            patch("ui.chat_view.run_agent_turn", side_effect=fake_turn),
            patch("core.config.resolve_api_key", return_value="test-key"),
        ):
            at = AppTest.from_file(str(APP_ROOT / "app.py"), default_timeout=20)
            at.session_state["active_thread_id"] = tid
            at.session_state["session_gemini_key"] = "test-key"
            at.run()
            at.button(key="create_case_ai_btn").click().run()

            at.chat_input[0].set_value("Create a liver case").run()
            self.assertEqual(len(at.exception), 0)
            draft1 = storage.get_staged_draft(tid)
            self.assertEqual(draft1["fields"]["price"], "")
            self.assertIn("price", draft1["missing_fields"])
            md1 = " ".join(m.value for m in at.markdown)
            self.assertEqual(md1.count("Price & Snapshot Case"), 1)

            at.chat_input[0].set_value("Why is Q1 Liver?").run()
            self.assertEqual(len(at.exception), 0)
            msgs_after_t2 = storage.list_messages(tid)
            t2_snaps = [t for t in msgs_after_t2[-1]["tool_trace"] if t.get("tool") == "case_review_snapshot"]
            self.assertEqual(t2_snaps, [])
            md2 = " ".join(m.value for m in at.markdown)
            self.assertEqual(md2.count("Price & Snapshot Case"), 1)

            at.chat_input[0].set_value("Set price to 35 dollars").run()
            self.assertEqual(len(at.exception), 0)
            draft3 = storage.get_staged_draft(tid)
            self.assertEqual(draft3["fields"]["price"], "35.00")
            self.assertNotIn("price", draft3["missing_fields"])
            md3 = " ".join(m.value for m in at.markdown)
            self.assertEqual(md3.count("Price & Snapshot Case"), 2)

            at.button(key=f"preview_btn_{tid}").click().run()
            self.assertEqual(len(at.exception), 0)
            cap_prev = " ".join(c.value for c in at.caption)
            self.assertIn("Liver • $35.00 USD", cap_prev)


if __name__ == "__main__":
    unittest.main()
