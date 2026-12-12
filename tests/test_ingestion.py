"""Unit tests for ingestion parsers, dispatcher resilience, and sample pack."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from core.storage import Storage
from ingestion.dispatcher import ingest_uploaded_file
from ingestion.excel_parser import query_spreadsheet_index
from ui.samples import load_sample_pack


class TestIngestionAndSamples(unittest.TestCase):
    """Verify Image, PDF, DOCX, Excel/CSV parsing, security, and error resilience."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.storage = Storage(self.root / "test.db")
        self.upload_dir = self.root / "uploads"
        self.upload_dir.mkdir(parents=True, exist_ok=True)
        self.thread_id = self.storage.ensure_default_thread()

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_sample_pack_parses_all_four_formats_and_is_idempotent(self) -> None:
        created = load_sample_pack(self.storage, self.thread_id, upload_dir=self.upload_dir)
        self.assertEqual(len(created), 4)
        self.assertEqual(load_sample_pack(self.storage, self.thread_id, upload_dir=self.upload_dir), [])

        by_name = {f["filename"]: f for f in created}
        self.assertEqual(by_name["vendor_badge.png"]["category"], "image")
        self.assertEqual(by_name["vendor_badge.png"]["metadata"]["width"], 820)

        self.assertEqual(by_name["invoice_novacloud.pdf"]["category"], "pdf")
        self.assertIn("VENDOR INVOICE", by_name["invoice_novacloud.pdf"]["preview_text"])

        docx_preview = by_name["launch_brief.docx"]["preview_text"]
        self.assertIn("# Q1 AI Automation Rollout", docx_preview)
        self.assertIn("| Milestone | Owner | Status |", docx_preview)

        xlsx = by_name["onboarding_batch.xlsx"]
        self.assertEqual(xlsx["category"], "excel")
        q_vendors = query_spreadsheet_index(xlsx["metadata"]["index_path"], "Vendors", offset=1, limit=1)
        self.assertTrue(q_vendors["ok"])
        self.assertEqual(q_vendors["total_matching_rows"], 3)
        self.assertEqual(len(q_vendors["rows"]), 1)

        q_settings = query_spreadsheet_index(
            xlsx["metadata"]["index_path"],
            "Settings",
            filter_column="setting_key",
            filter_contains="alert",
        )
        self.assertEqual(q_settings["rows"][0]["setting_value"], 7500)

    def test_csv_with_latin1_and_pipe_escaping(self) -> None:
        raw = "name,note\nCaf\xe9,a|b\n".encode("latin-1")
        rec = ingest_uploaded_file(
            self.storage, self.thread_id, "notes.csv", raw, upload_dir=self.upload_dir
        )
        self.assertEqual(rec["category"], "excel")
        self.assertIn("a\\|b", rec["preview_text"])

    def test_corrupt_empty_unsupported_and_traversal_safety(self) -> None:
        corrupt_pdf = ingest_uploaded_file(
            self.storage, self.thread_id, "broken.pdf", b"not-a-pdf", upload_dir=self.upload_dir
        )
        self.assertEqual(corrupt_pdf["category"], "unsupported")
        self.assertIn("warning", corrupt_pdf["metadata"])

        empty_img = ingest_uploaded_file(
            self.storage, self.thread_id, "empty.png", b"", upload_dir=self.upload_dir
        )
        self.assertEqual(empty_img["category"], "unsupported")

        legacy_xls = ingest_uploaded_file(
            self.storage, self.thread_id, "old.xls", b"dummy", upload_dir=self.upload_dir
        )
        self.assertEqual(legacy_xls["category"], "unsupported")

        from ingestion.dispatcher import _safe_segment

        self.assertEqual(_safe_segment("../../outside"), "outside")
        traversal = ingest_uploaded_file(
            self.storage,
            self.thread_id,
            "../../secret.csv",
            b"col\nval\n",
            upload_dir=self.upload_dir,
        )
        saved_path = Path(traversal["path"]).resolve()
        self.assertIn(self.upload_dir.resolve(), saved_path.parents)
        self.assertTrue(saved_path.name.endswith("_secret.csv"))

    def test_zip_case_bundle_extraction_and_wipe(self) -> None:
        import json
        import zipfile
        from io import BytesIO
        from PIL import Image
        from actions.local_targets import TargetManager
        from ingestion.zip_parser import ingest_zip_bundle

        def _png_bytes(color):
            b = BytesIO()
            Image.new("RGB", (40, 40), color=color).save(b, format="PNG")
            return b.getvalue()

        case_json = {
            "case_name": "Hepatic Artery Pseudoaneurysm",
            "category": "Liver",
            "thumbnail": "thumbnail.png",
            "clinical_history": "Acute RUQ pain.",
            "slides": [
                {
                    "slide_no": 1,
                    "description": "Contrast CT",
                    "questions": [{"question_type": "MCQ", "question": "Diagnosis?", "options": ["A", "B"], "answer": "A"}],
                    "media": {"type": "image", "files": [{"file": "slide1_img1.png", "kind": "image"}]},
                },
                {
                    "slide_no": 2,
                    "description": "Coronal CT",
                    "questions": [
                        {
                            "question_type": "Mark the spot",
                            "question": "Tap lesion",
                            "hotspot": {"image": "slide2_img1.png", "x_pct": 33.6, "y_pct": 38.4, "radius_pct": 6.5},
                        }
                    ],
                    "media": {"type": "image", "files": [{"file": "slide2_img1.png", "kind": "image"}]},
                },
            ],
        }

        zbuf = BytesIO()
        with zipfile.ZipFile(zbuf, "w") as zf:
            zf.writestr("case/case.json", json.dumps(case_json))
            zf.writestr("case/thumbnail.png", _png_bytes((10, 20, 30)))
            zf.writestr("case/slide1_img1.png", _png_bytes((40, 50, 60)))
            zf.writestr("case/slide2_img1.png", _png_bytes((70, 80, 90)))
            zf.writestr("case/_builder/project.json", "{}")
            zf.writestr("../evil.txt", "blocked")

        tm = TargetManager(self.storage)
        res = ingest_zip_bundle(
            self.storage,
            self.thread_id,
            "sample_case.zip",
            zbuf.getvalue(),
            target_manager=tm,
            upload_dir=self.upload_dir,
        )
        self.assertTrue(res["ok"])
        names = {r["filename"] for r in res["records"]}
        self.assertEqual(names, {"case.json", "thumbnail.png", "slide1_img1.png", "slide2_img1.png"})
        self.assertNotIn("project.json", names)
        self.assertNotIn("evil.txt", names)

        draft = self.storage.get_staged_draft(self.thread_id)
        self.assertIsNotNone(draft)
        self.assertEqual(draft["target_id"], "case_builder")
        self.assertEqual(draft["fields"]["thumbnail_id"], res["name_to_id"]["thumbnail.png"])
        slides = json.loads(draft["fields"]["slides_json"])
        self.assertEqual(slides[0]["image_ids"], [res["name_to_id"]["slide1_img1.png"]])
        self.assertEqual(slides[1]["questions"][0]["hotspot"]["image_id"], res["name_to_id"]["slide2_img1.png"])

        new_tid = self.storage.wipe_all_data()
        self.assertEqual(len(self.storage.list_threads()), 1)
        self.assertEqual(self.storage.list_threads()[0]["id"], new_tid)
        self.assertEqual(self.storage.list_files(new_tid), [])
        self.assertIsNone(self.storage.get_staged_draft(new_tid))

    def test_pptx_layered_extraction_groups_overlays_notes_and_legacy_ppt(self) -> None:
        import struct
        from io import BytesIO
        from PIL import Image
        from pptx import Presentation
        from pptx.chart.data import CategoryChartData
        from pptx.enum.chart import XL_CHART_TYPE
        from pptx.enum.shapes import MSO_SHAPE
        from pptx.util import Inches

        img_buf = BytesIO()
        Image.new("RGB", (80, 60), color=(25, 90, 140)).save(img_buf, format="PNG")
        img_bytes = img_buf.getvalue()

        prs = Presentation()
        s1 = prs.slides.add_slide(prs.slide_layouts[1])
        s1.shapes.title.text = "Hepatic CT Case"
        s1.shapes.add_picture(BytesIO(img_bytes), Inches(1), Inches(1.5), Inches(4), Inches(4))

        grp = s1.shapes.add_group_shape()
        ov = grp.shapes.add_shape(MSO_SHAPE.OVAL, Inches(2), Inches(2.5), Inches(1), Inches(1))
        ov.text = "Lesion marker"

        tbl = s1.shapes.add_table(2, 2, Inches(5.5), Inches(1.5), Inches(3), Inches(1.2)).table
        tbl.cell(0, 0).text = "Metric"
        tbl.cell(0, 1).text = "Value"
        tbl.cell(1, 0).text = "Size"
        tbl.cell(1, 1).text = "2.4 cm"
        s1.notes_slide.notes_text_frame.text = "Confirmed hepatic artery pseudoaneurysm."

        s2 = prs.slides.add_slide(prs.slide_layouts[5])
        s2.shapes.title.text = "Summary"
        s2.shapes.add_picture(BytesIO(img_bytes), Inches(1), Inches(1.5), Inches(2), Inches(2))
        chart_data = CategoryChartData()
        chart_data.categories = ["Pre", "Post"]
        chart_data.add_series("Flow", (12.0, 2.5))
        s2.shapes.add_chart(XL_CHART_TYPE.COLUMN_CLUSTERED, Inches(4), Inches(1.5), Inches(4), Inches(3), chart_data)

        deck_buf = BytesIO()
        prs.save(deck_buf)

        rec = ingest_uploaded_file(
            self.storage,
            self.thread_id,
            "radiology_case.pptx",
            deck_buf.getvalue(),
            upload_dir=self.upload_dir,
        )
        self.assertEqual(rec["category"], "pptx")
        self.assertEqual(rec["metadata"]["slides"], 2)
        self.assertEqual(rec["metadata"]["images"], 1)
        self.assertEqual(rec["metadata"]["notes_slides"], 1)

        extracted_ids = rec["metadata"]["extracted_image_ids"]
        self.assertEqual(len(extracted_ids), 1)
        img_rec = self.storage.get_file(extracted_ids[0])
        self.assertIsNotNone(img_rec)
        self.assertEqual(img_rec["category"], "image")

        preview = rec["preview_text"]
        self.assertIn("Layers (back-to-front Z-order)", preview)
        self.assertIn("[Group:", preview)
        self.assertIn(f"[Attachment id={extracted_ids[0]}", preview)
        self.assertIn("Image Overlay & Hotspot Mapping", preview)
        self.assertIn("Lesion marker", preview)
        self.assertIn("| Metric | Value |", preview)
        self.assertIn("#### Speaker Notes Layer", preview)
        self.assertIn("Confirmed hepatic artery pseudoaneurysm.", preview)
        self.assertIn("Flow=[12.0, 2.5]", preview)

        text_bytes = "Legacy PPT Slide Title".encode("utf-16-le")
        ole_hdr = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x00" * 16
        atom = struct.pack("<HHI", 0x0000, 0x0FA0, len(text_bytes)) + text_bytes
        ppt_rec = ingest_uploaded_file(
            self.storage,
            self.thread_id,
            "legacy_deck.ppt",
            ole_hdr + atom,
            upload_dir=self.upload_dir,
        )
        self.assertEqual(ppt_rec["category"], "pptx")
        self.assertIn("Legacy PPT Slide Title", ppt_rec["preview_text"])


if __name__ == "__main__":
    unittest.main()
