"""Unified multimodal file ingestion router with path safety and error resilience."""

from __future__ import annotations

import mimetypes
import re
import uuid
from pathlib import Path
from typing import Any

from core.config import UPLOAD_DIR, safe_path_within
from core.storage import Storage
from ingestion.docx_parser import parse_docx
from ingestion.excel_parser import parse_spreadsheet
from ingestion.media import inspect_image, inspect_pdf
from ingestion.pptx_parser import parse_pptx_layers

EXT_CATEGORY = {
    ".png": ("image", "image/png"),
    ".jpg": ("image", "image/jpeg"),
    ".jpeg": ("image", "image/jpeg"),
    ".webp": ("image", "image/webp"),
    ".pdf": ("pdf", "application/pdf"),
    ".docx": ("docx", "application/vnd.openxmlformats-officedocument.wordprocessingml.document"),
    ".pptx": ("pptx", "application/vnd.openxmlformats-officedocument.presentationml.presentation"),
    ".ppsx": ("pptx", "application/vnd.openxmlformats-officedocument.presentationml.slideshow"),
    ".potx": ("pptx", "application/vnd.openxmlformats-officedocument.presentationml.template"),
    ".ppt": ("pptx", "application/vnd.ms-powerpoint"),
    ".xlsx": ("excel", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
    ".xlsm": ("excel", "application/vnd.ms-excel.sheet.macroEnabled.12"),
    ".csv": ("excel", "text/csv"),
    ".xls": ("excel", "application/vnd.ms-excel"),
    ".json": ("text", "application/json"),
    ".txt": ("text", "text/plain"),
    ".md": ("text", "text/markdown"),
}


def _safe_filename(name: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", Path(name).name).strip("._")
    return cleaned or "attachment"


def _safe_segment(segment: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_-]+", "", segment)
    return cleaned or "default"


def ingest_uploaded_file(
    storage: Storage,
    thread_id: str,
    filename: str,
    raw_bytes: bytes,
    upload_dir: Path = UPLOAD_DIR,
) -> dict[str, Any]:
    """Validate, persist, parse, and register an uploaded file attachment."""
    safe_name = _safe_filename(filename)
    ext = Path(safe_name).suffix.lower()
    file_id = uuid.uuid4().hex[:10]

    thread_dir = safe_path_within(upload_dir, upload_dir / _safe_segment(thread_id))
    thread_dir.mkdir(parents=True, exist_ok=True)
    disk_path = safe_path_within(thread_dir, thread_dir / f"{file_id}_{safe_name}")
    disk_path.write_bytes(raw_bytes)

    category, default_mime = EXT_CATEGORY.get(
        ext, ("unsupported", mimetypes.guess_type(safe_name)[0] or "application/octet-stream")
    )
    preview_text = ""
    metadata: dict[str, Any] = {}

    if not raw_bytes:
        category = "unsupported"
        metadata = {"warning": f"Uploaded file `{safe_name}` is empty."}
        preview_text = metadata["warning"]
    else:
        try:
            if category == "image":
                preview_text, metadata = inspect_image(raw_bytes)
            elif category == "pdf":
                preview_text, metadata = inspect_pdf(raw_bytes)
            elif category == "docx":
                preview_text, metadata = parse_docx(raw_bytes)
            elif category == "pptx":
                preview_text, metadata = parse_pptx_layers(
                    raw_bytes,
                    filename=safe_name,
                    ext=ext,
                    image_register_fn=lambda img_name, img_bytes: ingest_uploaded_file(
                        storage,
                        thread_id,
                        img_name,
                        img_bytes,
                        upload_dir=upload_dir,
                    ),
                )
            elif category == "excel":
                index_path = safe_path_within(
                    thread_dir, disk_path.with_suffix(disk_path.suffix + ".sheets.json")
                )
                preview_text, metadata = parse_spreadsheet(raw_bytes, ext, index_path)
            elif category == "text":
                decoded = raw_bytes.decode("utf-8", errors="replace")
                preview_text = decoded[:16000]
                metadata = {"chars": len(decoded), "truncated": len(decoded) > 16000}
            else:
                metadata = {"warning": f"Unsupported file type `{ext or 'unknown'}`."}
                preview_text = metadata["warning"]
        except Exception as exc:
            category = "unsupported"
            metadata = {"warning": f"Could not parse `{safe_name}`: {exc}"}
            preview_text = metadata["warning"]

    if metadata.get("warning"):
        category = "unsupported"

    record = {
        "id": file_id,
        "thread_id": thread_id,
        "filename": safe_name,
        "ext": ext,
        "mime_type": default_mime,
        "category": category,
        "size_bytes": len(raw_bytes),
        "path": str(disk_path),
        "preview_text": preview_text,
        "metadata": metadata,
    }
    storage.save_file_record(record)
    return record
