"""Safe ZIP bundle ingestion with Zip Slip protection and case.json attachment-ID mapping."""

from __future__ import annotations

import json
import zipfile
from io import BytesIO
from pathlib import Path, PurePosixPath
from typing import Any

from actions.case_api import normalize_case_payload
from actions.local_targets import TargetManager
from actions.registry import ActionRegistry
from core.config import UPLOAD_DIR
from core.storage import Storage
from ingestion.dispatcher import EXT_CATEGORY, ingest_uploaded_file

MAX_ZIP_ENTRIES = 60
MAX_ZIP_ENTRY_BYTES = 20 * 1024 * 1024
MAX_ZIP_TOTAL_BYTES = 50 * 1024 * 1024


def _is_safe_zip_member(raw_name: str) -> bool:
    if not raw_name or raw_name.startswith("/") or raw_name.startswith("\\"):
        return False
    if ":" in raw_name.split("/")[0]:
        return False
    parts = PurePosixPath(raw_name.replace("\\", "/")).parts
    if ".." in parts:
        return False
    lowered_parts = [p.lower() for p in parts]
    if any(p == "__macosx" or p == "_builder" for p in lowered_parts):
        return False
    if parts and parts[-1].startswith("._"):
        return False
    return True


def _resolve_case_json_with_ids(
    raw_case: dict[str, Any],
    name_to_id: dict[str, str],
) -> dict[str, Any]:
    """Map case.json filename references (thumbnail, slide media, hotspot) to file IDs."""
    def _lookup_id(ref: Any) -> str:
        if not ref:
            return ""
        text = str(ref).strip()
        if text in name_to_id.values():
            return text
        norm = text.replace("\\", "/").lower()
        base = Path(norm).name
        return name_to_id.get(norm) or name_to_id.get(base) or ""

    resolved = dict(raw_case)
    thumb_ref = resolved.get("thumbnail_id") or resolved.get("thumbnail") or ""
    thumb_id = _lookup_id(thumb_ref)
    if thumb_id:
        resolved["thumbnail_id"] = thumb_id

    if not resolved.get("case_description"):
        hist = str(resolved.get("clinical_history") or "").strip()
        slide0_desc = ""
        raw_slides = resolved.get("slides") or []
        if isinstance(raw_slides, list) and raw_slides and isinstance(raw_slides[0], dict):
            slide0_desc = str(raw_slides[0].get("description") or raw_slides[0].get("slide_specific_text") or "").strip()
        resolved["case_description"] = slide0_desc or hist or str(resolved.get("case_name") or "")

    out_slides: list[dict[str, Any]] = []
    for idx, slide in enumerate(resolved.get("slides") or []):
        if not isinstance(slide, dict):
            continue
        s_copy = dict(slide)
        img_ids: list[str] = [str(fid) for fid in (s_copy.get("image_ids") or []) if fid]
        media = s_copy.get("media")
        if isinstance(media, dict):
            for mf in media.get("files") or []:
                if isinstance(mf, dict):
                    fid = _lookup_id(mf.get("file_id") or mf.get("file"))
                    if fid:
                        img_ids.append(fid)
        s_copy["image_ids"] = list(dict.fromkeys(img_ids))

        out_qs: list[dict[str, Any]] = []
        for q in s_copy.get("questions") or []:
            if not isinstance(q, dict):
                continue
            q_copy = dict(q)
            if q_copy.get("image_id") or q_copy.get("image"):
                q_fid = _lookup_id(q_copy.get("image_id") or q_copy.get("image"))
                if q_fid:
                    q_copy["image_id"] = q_fid
            if isinstance(q_copy.get("hotspot"), dict):
                hs = dict(q_copy["hotspot"])
                hs_fid = _lookup_id(hs.get("image_id") or hs.get("image"))
                if hs_fid:
                    hs["image_id"] = hs_fid
                q_copy["hotspot"] = hs
            out_qs.append(q_copy)
        s_copy["questions"] = out_qs
        s_copy.setdefault("slide_no", idx + 1)
        s_copy.setdefault("slide_title", f"Slide - {idx + 1}")
        out_slides.append(s_copy)

    resolved["slides"] = out_slides
    return resolved


def ingest_zip_bundle(
    storage: Storage,
    thread_id: str,
    zip_filename: str,
    raw_bytes: bytes,
    target_manager: TargetManager | None = None,
    upload_dir: Path = UPLOAD_DIR,
) -> dict[str, Any]:
    """Safely extract supported files from a ZIP archive and stage case.json if present."""
    records: list[dict[str, Any]] = []
    warnings: list[str] = []
    name_to_id: dict[str, str] = {}
    case_json_raw: dict[str, Any] | None = None
    staged_case: dict[str, Any] | None = None

    if not raw_bytes:
        return {"ok": False, "records": [], "warnings": [f"Uploaded ZIP `{zip_filename}` is empty."]}

    try:
        zf_ctx = zipfile.ZipFile(BytesIO(raw_bytes))
    except zipfile.BadZipFile as exc:
        return {"ok": False, "records": [], "warnings": [f"Could not read `{zip_filename}`: {exc}"]}

    total_uncompressed = 0
    with zf_ctx as zf:
        members = [m for m in zf.infolist() if not m.is_dir()]
        if len(members) > MAX_ZIP_ENTRIES:
            warnings.append(f"`{zip_filename}` has {len(members)} files; capped at {MAX_ZIP_ENTRIES}.")
            members = members[:MAX_ZIP_ENTRIES]

        for info in members:
            if not _is_safe_zip_member(info.filename):
                continue
            if info.file_size > MAX_ZIP_ENTRY_BYTES:
                warnings.append(f"Skipped oversized ZIP entry `{Path(info.filename).name}`.")
                continue
            total_uncompressed += info.file_size
            if total_uncompressed > MAX_ZIP_TOTAL_BYTES:
                warnings.append(f"Stopped extracting `{zip_filename}` after reaching 50 MB size limit.")
                break

            ext = Path(info.filename).suffix.lower()
            if ext not in EXT_CATEGORY:
                continue

            entry_bytes = zf.read(info)
            rel_norm = info.filename.replace("\\", "/").lower()
            base_name = Path(rel_norm).name

            if base_name == "case.json" and case_json_raw is None:
                try:
                    parsed = json.loads(entry_bytes.decode("utf-8", errors="replace"))
                    if isinstance(parsed, dict) and "slides" in parsed:
                        case_json_raw = parsed
                except json.JSONDecodeError as exc:
                    warnings.append(f"Invalid `case.json` inside `{zip_filename}`: {exc}")

            rec = ingest_uploaded_file(storage, thread_id, base_name, entry_bytes, upload_dir=upload_dir)
            records.append(rec)
            if rec.get("category") == "image":
                name_to_id[rel_norm] = rec["id"]
                name_to_id[base_name] = rec["id"]
            elif rec.get("category") == "pptx":
                for img_id in (rec.get("metadata") or {}).get("extracted_image_ids") or []:
                    child = storage.get_file(str(img_id))
                    if child:
                        records.append(child)

    if case_json_raw is not None:
        resolved = _resolve_case_json_with_ids(case_json_raw, name_to_id)
        valid_img_ids = {r["id"] for r in records if r.get("category") == "image"}
        norm_case, case_warns = normalize_case_payload(resolved, valid_file_ids=valid_img_ids)
        warnings.extend(case_warns)
        fields = {
            "case_name": norm_case["case_name"],
            "case_category": norm_case["category"],
            "price": norm_case.get("price", ""),
            "thumbnail_id": norm_case["thumbnail_id"],
            "case_description": norm_case["case_description"],
            "slides_json": json.dumps(norm_case["slides"], ensure_ascii=False),
        }
        if target_manager is not None:
            reg = ActionRegistry(storage, thread_id, target_manager)
            res = reg.execute(
                "stage_action_draft",
                {"target_id": "case_builder", "fields": fields, "notes": f"Extracted from {zip_filename}"},
            )
            if res.get("ok"):
                staged_case = res.get("draft")
        else:
            staged_case = {"target_id": "case_builder", "fields": fields}

    return {
        "ok": True,
        "records": records,
        "warnings": warnings,
        "name_to_id": name_to_id,
        "staged_case": staged_case,
    }
