"""Image and PDF inspection helpers."""

from __future__ import annotations

from io import BytesIO
from typing import Any

from PIL import Image
from pypdf import PdfReader


def inspect_image(raw_bytes: bytes) -> tuple[str, dict[str, Any]]:
    """Validate image bytes and extract format and dimension metadata."""
    with Image.open(BytesIO(raw_bytes)) as img:
        img.verify()
    with Image.open(BytesIO(raw_bytes)) as img:
        width, height = img.size
        fmt = img.format or "IMAGE"
    preview = f"Image ({fmt}, {width}x{height}px) passed natively to Gemini Vision."
    return preview, {"width": width, "height": height, "format": fmt}


def inspect_pdf(raw_bytes: bytes) -> tuple[str, dict[str, Any]]:
    """Extract PDF page count and bounded text snippets for UI preview."""
    reader = PdfReader(BytesIO(raw_bytes))
    if reader.is_encrypted:
        return (
            "Encrypted PDF detected. Unlock the PDF before uploading.",
            {"pages": 0, "encrypted": True, "warning": "PDF is password-protected."},
        )

    pages = len(reader.pages)
    if pages == 0:
        return "Empty PDF file.", {"pages": 0, "warning": "PDF contains zero pages."}

    snippets: list[str] = []
    for idx, page in enumerate(reader.pages[:5]):
        txt = (page.extract_text() or "").strip()
        if txt:
            snippets.append(f"[Page {idx + 1}]\n{txt[:1200]}")

    combined = "\n\n".join(snippets)
    if not combined:
        combined = "Scanned/image-based PDF (no text layer; Gemini reads pages natively)."
    return combined[:4500], {"pages": pages, "encrypted": False}
