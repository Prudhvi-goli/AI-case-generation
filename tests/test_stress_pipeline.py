"""Adversarial stress tests across messy LLM JSON outputs, aliases, tool recovery, and all 5 UI types."""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from PIL import Image
from streamlit.testing.v1 import AppTest

from actions.case_api import find_incomplete_questions, normalize_case_payload
from actions.local_targets import TargetManager
from actions.registry import ActionRegistry
from agent.gemini_service import ResiliencePolicy, run_agent_turn
from agent.intent_router import parse_user_intent
from core.config import APP_ROOT
from core.storage import Storage
from ingestion.dispatcher import ingest_uploaded_file


class _FakeModels:
    def __init__(self, handler) -> None:
        self._handler = handler

    def generate_content(self, model: str, contents, config):
        return self._handler(model, contents, config)


class _FakeClient:
    def __init__(self, handler) -> None:
        self.models = _FakeModels(handler)


class TestStressPipeline(unittest.TestCase):
    """Stress-test JSON repair, question aliases, tool loop recovery, and 5-type UI rendering."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.db_path = self.root / "stress.db"
        self.upload_dir = self.root / "uploads"
        self.upload_dir.mkdir(parents=True, exist_ok=True)
        self.storage = Storage(self.db_path)
        self.tid = self.storage.ensure_default_thread()
        self.tm = TargetManager(self.storage)
        self.reg = ActionRegistry(self.storage, self.tid, self.tm)

        buf = BytesIO()
        Image.new("RGB", (60, 60), color=(30, 80, 120)).save(buf, format="PNG")
        self.img_rec = ingest_uploaded_file(
            self.storage, self.tid, "ct_lesion.png", buf.getvalue(), upload_dir=self.upload_dir
        )
        self.img_id = self.img_rec["id"]
        self.valid_ids = {self.img_id}
        self.name_map = {"ct_lesion.png": self.img_id}

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_malformed_json_variants_all_parse_cleanly(self) -> None:
        variants = [
            '```json\n[{"slide_no": 1, "questions": [{"question_type": "MCQ", "question": "A?", "options": ["X", "Y"], "answer": "X",}],},]\n```',
            '[{"slide_no": 1, "questions": [{"question_type": "MCQ", "question": “Smart quote?”, "options": ["X", "Y"], "answer": \\"X\\"}]}]',
            "[{'slide_no': 1, 'questions': [{'question_type': 'MCQ', 'question': 'Single quoted?', 'options': ['X', 'Y'], 'answer': 'X'}]}]",
            '{"slides": [{"slide_no": 1, "questions": [{"question_type": "MCQ", "question": "Wrapped?", "options": ["X", "Y"], "answer": "X"}]}]}',
            '{"slide_no": 1, "questions": [{"question_type": "MCQ", "question": "Single slide dict?", "options": ["X", "Y"], "answer": "X"}]}',
        ]
        for idx, raw_str in enumerate(variants):
            norm, warns = normalize_case_payload({"case_name": f"V{idx}", "slides_json": raw_str})
            self.assertEqual(len(norm["slides"]), 1, f"Variant {idx} failed: {warns}")
            self.assertEqual(len(norm["slides"][0]["questions"]), 1)
            self.assertEqual(find_incomplete_questions(norm["slides"]), [])

    def test_all_five_question_type_aliases_and_filename_resolution(self) -> None:
        messy_slides = [
            {
                "slide_no": 1,
                "slide_title": "Slide 1",
                "image_ids": ["ct_lesion.png"],
                "questions": [
                    json.dumps(
                        [
                            {
                                "question_type": "MCQ",
                                "question_text": "Pick correct diagnosis",
                                "choices": ["Cyst", "Pseudoaneurysm"],
                                "correct_option": "B",
                            },
                            {
                                "question_type": "Fill in the blanks",
                                "prompt": "Feeds from the ______ artery.",
                                "correct_answer": "supraduodenal",
                            },
                            {
                                "question_type": "abnormality",
                                "stem": "Click the pseudoaneurysm",
                                "image": "ct_lesion.png",
                                "x": 42.5,
                                "y": 58.0,
                                "radius": 9.0,
                            },
                            {
                                "question_type": "Jumbling",
                                "question": "Match phase to action",
                                "left_items": ["Step A", "Step B"],
                                "right_items": ["Access", "Embolize"],
                            },
                            {
                                "question_type": "Rapid",
                                "question": "Quick recall",
                                "time_limit": 15,
                                "statements": [
                                    {"text": "First-line repair: ______", "expected": "coiling"}
                                ],
                            },
                        ]
                    )
                ],
            }
        ]
        res = self.reg.execute(
            "stage_action_draft",
            {
                "fields": {
                    "target_id": "case_builder",
                    "case_name": "Messy Aliases Case",
                    "case_category": "Vascular",
                    "thumbnail": "ct_lesion.png",
                    "case_description": "Testing messy LLM aliases end to end.",
                    "slides": messy_slides,
                }
            },
        )
        self.assertTrue(res["ok"], f"Failed staging: {res}")
        fields = res["draft"]["fields"]
        self.assertEqual(fields["thumbnail_id"], self.img_id)
        parsed = json.loads(fields["slides_json"])
        qs = parsed[0]["questions"]
        self.assertEqual([q["question_type"] for q in qs], ["MCQ", "Fill in the blanks", "Abnormality", "Jumbling", "Rapid"])
        self.assertEqual(qs[0]["answer"], "Pseudoaneurysm")
        self.assertEqual(qs[0]["correct_index"], 1)
        self.assertEqual(qs[1]["accepted_answers"], ["supraduodenal"])
        self.assertEqual(qs[2]["hotspot"]["image_id"], self.img_id)
        self.assertEqual(qs[2]["hotspot"]["x_pct"], 42.5)
        self.assertEqual(qs[3]["correct_order"], ["Access", "Embolize"])
        self.assertEqual(qs[4]["seconds_per_item"], 15)
        self.assertEqual(qs[4]["items"][0]["answer"], "coiling")
        self.assertEqual(find_incomplete_questions(parsed), [])

    def test_tool_loop_recovers_from_incomplete_then_stages_ui(self) -> None:
        step = 0

        def handler(model, contents, config):
            nonlocal step
            step += 1
            if step == 1:
                call = SimpleNamespace(
                    name="stage_action_draft",
                    args={
                        "target_id": "case_builder",
                        "fields": {
                            "case_name": "Recovery Case",
                            "case_category": "Bleed",
                            "case_description": "Self-healing case.",
                            "slides": [
                                {
                                    "slide_no": 1,
                                    "image_ids": [self.img_id],
                                    "questions": [{"question_type": "Jumbling", "question": "Match", "left_items": ["L1", "L2"]}],
                                }
                            ],
                        },
                    },
                )
                return SimpleNamespace(candidates=[], function_calls=[call], text="")
            if step == 2:
                call = SimpleNamespace(
                    name="stage_action_draft",
                    args={
                        "target_id": "case_builder",
                        "fields": {
                            "case_name": "Recovery Case",
                            "case_category": "Bleed",
                            "thumbnail_id": self.img_id,
                            "case_description": "Self-healing case.",
                            "slides": [
                                {
                                    "slide_no": 1,
                                    "slide_title": "Slide 1",
                                    "description": "Angio + recall",
                                    "image_ids": [self.img_id],
                                    "questions": [
                                        {"question_type": "Jumbling", "question": "Match", "pairs": [{"left": "L1", "right": "R1"}, {"left": "L2", "right": "R2"}]},
                                        {"question_type": "Mark the spot", "question": "Tap spot", "hotspot": {"image_id": self.img_id, "x_pct": 40.0, "y_pct": 50.0, "radius_pct": 10.0}},
                                        {"question_type": "Rapid", "question": "Fast", "seconds_per_item": 12, "items": [{"statement": "Vessel: ______", "answer": "GDA"}]},
                                    ],
                                }
                            ],
                        },
                    },
                )
                return SimpleNamespace(candidates=[], function_calls=[call], text="")
            return SimpleNamespace(candidates=[], function_calls=[], text="Recovered and staged cleanly.")

        turn = run_agent_turn(
            api_key="test-key",
            model_name="gemini-3.5-flash-lite",
            user_prompt="Create a bleed case",
            history=[],
            attached_files=[self.img_rec],
            intent=parse_user_intent("Create a bleed case", "smart", locked_target="case_builder"),
            targets_summary=self.tm.list_targets(),
            tool_declarations=self.reg.get_tool_declarations(),
            tool_executor=self.reg.execute,
            policy=ResiliencePolicy(max_tool_steps=4, base_delay_sec=0.01),
            client_factory=lambda k, t: _FakeClient(handler),
            sleep_fn=lambda _: None,
        )
        self.assertEqual(step, 3)
        self.assertFalse(turn.tool_trace[0]["result"]["ok"])
        self.assertTrue(turn.tool_trace[1]["result"]["ok"])

        with (
            patch.dict(os.environ, {"AI_POC_DB_PATH": str(self.db_path)}, clear=False),
            patch("core.config.UPLOAD_DIR", self.upload_dir),
            patch("ui.chat_view._cached_models", return_value=["gemini-3.5-flash"]),
            patch("core.config.resolve_api_key", return_value="test-key"),
        ):
            at = AppTest.from_file(str(APP_ROOT / "app.py"), default_timeout=20)
            at.session_state["active_thread_id"] = self.tid
            at.session_state["session_gemini_key"] = "test-key"
            at.run()
            at.button(key="create_case_ai_btn").click().run()
            self.assertEqual(len(at.exception), 0)
            all_caps = " ".join(c.value for c in at.caption)
            self.assertIn("target highlighted in green", all_caps)
            self.assertNotIn("Target point: X =", all_caps)

            at.button(key=f"preview_btn_{self.tid}").click().run()
            self.assertEqual(len(at.exception), 0)
            at.session_state[f"pv_jumble_{self.tid}_0_0"] = {"order": ["R1", "R2"]}
            at.run()
            at.button(key=f"pv_submit_{self.tid}_0_0").click().run()
            self.assertTrue(any("All 2 / 2 positions matched!" in s.value for s in at.success))
            at.button(key=f"pv_next_q_{self.tid}_0").click().run()
            at.session_state[f"pv_spot_ccv2_{self.tid}_0_1"] = {"point": {"x_pct": 41.0, "y_pct": 51.0}}
            at.run()
            at.button(key=f"pv_submit_{self.tid}_0_1").click().run()
            self.assertTrue(any("Abnormality matched!" in s.value for s in at.success))
            at.button(key=f"pv_next_q_{self.tid}_0").click().run()
            at.text_input(key=f"pv_rapid_dash_{self.tid}_0_2_0").set_value("GDA").run()
            at.button(key=f"pv_rapid_submit_{self.tid}_0_2_0").click().run()
            self.assertTrue(any("Correct!" in s.value for s in at.success))


if __name__ == "__main__":
    unittest.main()
