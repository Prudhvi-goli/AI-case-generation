"""PowerPoint (.pptx/.ppsx/.potx/.ppt) layered slide, shape, note, and media extractor."""

from __future__ import annotations

import hashlib
import shutil
import struct
import subprocess
import tempfile
import zipfile
from io import BytesIO
from pathlib import Path
from typing import Any, Callable

from PIL import Image
from pptx import Presentation
from pptx.enum.shapes import MSO_SHAPE_TYPE
from pptx.oxml.ns import qn

MAX_PPT_SLIDES = 80
MAX_PPT_IMAGES = 30
MAX_PPT_IMAGE_BYTES = 10 * 1024 * 1024
MAX_PPT_PREVIEW_CHARS = 24000

WEB_IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp"}
RASTER_CONVERT_EXTS = {".bmp", ".tif", ".tiff", ".gif"}
ANNOTATION_KEYWORDS = (
    "oval",
    "ellipse",
    "circle",
    "arrow",
    "callout",
    "rect",
    "box",
    "line",
    "connector",
    "freeform",
    "ring",
    "highlight",
    "spot",
)


def _clean_cell(text: str) -> str:
    return text.strip().replace("\n", " ").replace("|", "\\|")


def _pct(val: float, total: float) -> float:
    if total <= 0:
        return 0.0
    return round(max(0.0, min(100.0, (val / total) * 100.0)), 1)


def _fmt_bounds(bounds: tuple[float, float, float, float], sw: float, sh: float) -> str:
    x, y, w, h = bounds
    return f"(x={_pct(x, sw)}%, y={_pct(y, sh)}%, w={_pct(w, sw)}%, h={_pct(h, sh)}%)"


def _rect_center_on_target(
    overlay: tuple[float, float, float, float],
    target: tuple[float, float, float, float],
) -> tuple[float, float] | None:
    """Return normalized (x_pct, y_pct) if overlay intersects target picture bounds."""
    ox, oy, ow, oh = overlay
    px, py, pw, ph = target
    if pw <= 0 or ph <= 0 or ow < 0 or oh < 0:
        return None
    if not (ox < px + pw and ox + max(ow, 1.0) > px and oy < py + ph and oy + max(oh, 1.0) > py):
        return None
    cx = ox + ow / 2.0
    cy = oy + oh / 2.0
    if not (px - pw * 0.08 <= cx <= px + pw * 1.08 and py - ph * 0.08 <= cy <= py + ph * 1.08):
        return None
    rel_x = round(max(0.0, min(100.0, ((cx - px) / pw) * 100.0)), 1)
    rel_y = round(max(0.0, min(100.0, ((cy - py) / ph) * 100.0)), 1)
    return (rel_x, rel_y)


def _normalize_image_bytes(blob: bytes, raw_ext: str) -> tuple[bytes, str] | None:
    """Keep web-native images or convert raster BMP/TIFF/GIF to PNG safely."""
    ext = f".{raw_ext.lower().lstrip('.')}" if raw_ext else ""
    if not blob or len(blob) > MAX_PPT_IMAGE_BYTES:
        return None
    if ext in WEB_IMAGE_EXTS:
        return blob, ext
    if ext not in RASTER_CONVERT_EXTS:
        try:
            with Image.open(BytesIO(blob)) as probe:
                fmt = (probe.format or "").upper()
                if fmt in ("PNG", "JPEG", "WEBP"):
                    return blob, f".{'jpg' if fmt == 'JPEG' else fmt.lower()}"
        except Exception:
            return None
    try:
        with Image.open(BytesIO(blob)) as img:
            converted = img.convert("RGBA" if "A" in img.getbands() else "RGB")
            out = BytesIO()
            converted.save(out, format="PNG")
            return out.getvalue(), ".png"
    except Exception:
        return None


def _table_to_markdown(table: Any) -> str:
    rows = [[_clean_cell(cell.text) for cell in row.cells] for row in table.rows]
    if not rows:
        return ""
    header = rows[0]
    sep = ["---"] * len(header)
    lines = ["| " + " | ".join(header) + " |", "| " + " | ".join(sep) + " |"]
    for row in rows[1:]:
        padded = row + [""] * max(0, len(header) - len(row))
        lines.append("| " + " | ".join(padded[: len(header)]) + " |")
    return "\n".join(lines)


def _text_frame_lines(text_frame: Any) -> list[str]:
    lines: list[str] = []
    for para in text_frame.paragraphs:
        txt = " ".join(para.text.split())
        if not txt:
            continue
        indent = "  " * min(4, int(getattr(para, "level", 0) or 0))
        prefix = "- " if int(getattr(para, "level", 0) or 0) > 0 else ""
        lines.append(f"{indent}{prefix}{txt}")
    return lines


def _extract_chart_summary(chart: Any) -> str:
    parts: list[str] = []
    if getattr(chart, "has_title", False) and chart.chart_title and chart.chart_title.has_text_frame:
        title = " ".join(chart.chart_title.text_frame.text.split())
        if title:
            parts.append(f"title={title}")
    try:
        plots = list(chart.plots)
        if plots and getattr(plots[0], "categories", None):
            cats = [str(c) for c in list(plots[0].categories)[:10]]
            if cats:
                parts.append(f"categories={cats}")
        for idx, series in enumerate(list(chart.series)[:6]):
            s_name = str(getattr(series, "name", "") or f"Series {idx + 1}")
            vals = [v for v in list(getattr(series, "values", []) or [])[:10]]
            parts.append(f"{s_name}={vals}")
    except Exception:
        pass
    return "; ".join(parts)


def _extract_xml_text(shape: Any) -> str:
    texts: list[str] = []
    try:
        for node in shape._element.iter(qn("a:t")):
            if node.text and node.text.strip():
                texts.append(node.text.strip())
    except Exception:
        return ""
    return " | ".join(dict.fromkeys(texts))


def _group_child_transform(group_shape: Any, parent_bounds: tuple[float, float, float, float]) -> dict[str, float]:
    """Read group child coordinate space so child shape bounds map onto the slide canvas."""
    gx, gy, gw, gh = parent_bounds
    xfrm = group_shape._element.find(f"./{qn('p:grpSpPr')}/{qn('a:xfrm')}")
    if xfrm is None:
        return {"gx": gx, "gy": gy, "chx": gx, "chy": gy, "sx": 1.0, "sy": 1.0}
    ch_off = xfrm.find(qn("a:chOff"))
    ch_ext = xfrm.find(qn("a:chExt"))
    if ch_off is None or ch_ext is None:
        return {"gx": gx, "gy": gy, "chx": gx, "chy": gy, "sx": 1.0, "sy": 1.0}
    chx = float(ch_off.get("x") or 0)
    chy = float(ch_off.get("y") or 0)
    chw = float(ch_ext.get("cx") or 0)
    chh = float(ch_ext.get("cy") or 0)
    sx = (gw / chw) if chw > 0 else 1.0
    sy = (gh / chh) if chh > 0 else 1.0
    return {"gx": gx, "gy": gy, "chx": chx, "chy": chy, "sx": sx, "sy": sy}


def _map_bounds(
    shape: Any,
    transform: dict[str, float] | None = None,
) -> tuple[float, float, float, float]:
    left = float(getattr(shape, "left", 0) or 0)
    top = float(getattr(shape, "top", 0) or 0)
    width = float(getattr(shape, "width", 0) or 0)
    height = float(getattr(shape, "height", 0) or 0)
    if not transform:
        return (left, top, width, height)
    mx = transform["gx"] + (left - transform["chx"]) * transform["sx"]
    my = transform["gy"] + (top - transform["chy"]) * transform["sy"]
    mw = width * transform["sx"]
    mh = height * transform["sy"]
    return (mx, my, mw, mh)


def _extract_ole_ppt_text(raw_bytes: bytes) -> list[str]:
    """Scan legacy binary .ppt records for PowerPoint TextCharsAtom/TextBytesAtom runs."""
    out: list[str] = []
    seen: set[str] = set()
    idx = 0
    total = len(raw_bytes)
    while idx + 8 <= total and len(out) < 200:
        rec_ver_inst, rec_type, rec_len = struct.unpack_from("<HHI", raw_bytes, idx)
        if rec_type == 0x0FA0 and (rec_ver_inst & 0x000F) == 0 and 2 <= rec_len <= 32768 and idx + 8 + rec_len <= total:
            text = raw_bytes[idx + 8 : idx + 8 + rec_len].decode("utf-16-le", errors="ignore").strip()
            cleaned = " ".join(text.replace("\r", "\n").split())
            if cleaned and len(cleaned) >= 2 and cleaned not in seen:
                seen.add(cleaned)
                out.append(cleaned)
            idx += 8 + rec_len
            continue
        if rec_type == 0x0FA8 and (rec_ver_inst & 0x000F) == 0 and 2 <= rec_len <= 32768 and idx + 8 + rec_len <= total:
            text = raw_bytes[idx + 8 : idx + 8 + rec_len].decode("latin-1", errors="ignore").strip()
            cleaned = " ".join(text.replace("\r", "\n").split())
            if cleaned and sum(c.isprintable() for c in cleaned) / max(1, len(cleaned)) > 0.9 and cleaned not in seen:
                seen.add(cleaned)
                out.append(cleaned)
            idx += 8 + rec_len
            continue
        idx += 1
    return out


def _coerce_presentation_bytes(raw_bytes: bytes, ext: str) -> tuple[bytes | None, dict[str, Any] | None]:
    """Return OOXML zip bytes directly, via LibreOffice conversion, or legacy binary text fallback."""
    if zipfile.is_zipfile(BytesIO(raw_bytes)):
        return raw_bytes, None

    if ext == ".ppt" and raw_bytes.startswith(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"):
        soffice = shutil.which("soffice") or shutil.which("libreoffice")
        if soffice:
            try:
                with tempfile.TemporaryDirectory() as tmp:
                    in_path = Path(tmp) / "deck.ppt"
                    in_path.write_bytes(raw_bytes)
                    subprocess.run(
                        [soffice, "--headless", "--convert-to", "pptx", "--outdir", tmp, str(in_path)],
                        check=True,
                        timeout=25,
                        capture_output=True,
                    )
                    out_path = Path(tmp) / "deck.pptx"
                    if out_path.exists():
                        return out_path.read_bytes(), None
            except Exception:
                pass

        runs = _extract_ole_ppt_text(raw_bytes)
        if runs:
            body = "\n".join(f"- {r}" for r in runs[:120])
            md = f"## Legacy PowerPoint (.ppt) Text Extraction\n{body}"
            return None, {
                "preview_text": md[:MAX_PPT_PREVIEW_CHARS],
                "metadata": {
                    "slides": 0,
                    "layers": len(runs),
                    "extracted_image_ids": [],
                    "conversion_note": "Legacy .ppt parsed via binary text-atom scan; save as .pptx for full layer & media extraction.",
                },
            }
        return None, {
            "preview_text": "Could not extract layers from legacy binary `.ppt` file. Please save as `.pptx` and re-upload.",
            "metadata": {
                "warning": "Legacy binary `.ppt` requires conversion to `.pptx` (no LibreOffice found).",
                "extracted_image_ids": [],
            },
        }

    return raw_bytes, None


def _shape_image(shape: Any) -> Any | None:
    try:
        return shape.image
    except Exception:
        return None


def parse_pptx_layers(
    raw_bytes: bytes,
    filename: str = "presentation.pptx",
    ext: str = ".pptx",
    image_register_fn: Callable[[str, bytes], dict[str, Any]] | None = None,
) -> tuple[str, dict[str, Any]]:
    """Parse .pptx/.ppsx/.potx/.ppt into slide layers, tables, charts, notes, and extracted images."""
    coerced, fallback = _coerce_presentation_bytes(raw_bytes, ext.lower())
    if fallback is not None:
        return fallback["preview_text"], fallback["metadata"]

    prs = Presentation(BytesIO(coerced or raw_bytes))
    sw = float(prs.slide_width or 9144000)
    sh = float(prs.slide_height or 6858000)

    seen_hashes: dict[str, dict[str, Any]] = {}
    extracted_image_ids: list[str] = []
    image_count = 0
    total_layers = 0
    notes_count = 0
    slides_meta: list[dict[str, Any]] = []
    md_sections: list[str] = []
    stem = Path(filename).stem or "slide"

    all_slides = list(prs.slides)
    truncated_slides = len(all_slides) > MAX_PPT_SLIDES
    for s_idx, slide in enumerate(all_slides[:MAX_PPT_SLIDES], start=1):
        hidden = slide._element.get("show") == "0"
        layout_name = getattr(getattr(slide, "slide_layout", None), "name", "") or "Default"
        title_txt = ""
        try:
            if slide.shapes.title and slide.shapes.title.has_text_frame:
                title_txt = " ".join(slide.shapes.title.text_frame.text.split())
        except Exception:
            title_txt = ""

        slide_header = f"## Slide {s_idx}" + (f": {title_txt}" if title_txt else "")
        meta_bits = [f"layout={layout_name}"]
        if hidden:
            meta_bits.append("hidden=true")
        slide_lines = [slide_header, f"*Metadata: {', '.join(meta_bits)}*", "### Layers (back-to-front Z-order)"]

        z_counter = 0
        slide_pictures: list[dict[str, Any]] = []
        slide_overlays: list[dict[str, Any]] = []
        slide_layer_summaries: list[dict[str, Any]] = []
        slide_image_ids: list[str] = []

        def _walk_shapes(
            shapes: Any,
            prefix_path: str = "",
            transform: dict[str, float] | None = None,
        ) -> None:
            nonlocal z_counter, image_count, total_layers
            for local_i, shape in enumerate(shapes, start=1):
                layer_label = f"{prefix_path}.{local_i}" if prefix_path else str(local_i)
                z_counter += 1
                total_layers += 1
                cur_z = z_counter
                bounds = _map_bounds(shape, transform)
                b_str = _fmt_bounds(bounds, sw, sh)
                s_name = getattr(shape, "name", "") or f"Shape {layer_label}"
                s_type = shape.shape_type

                if s_type == MSO_SHAPE_TYPE.GROUP:
                    slide_lines.append(f"- **Layer L{layer_label} [Group: {s_name}]** pos={b_str}")
                    slide_layer_summaries.append({"layer": f"L{layer_label}", "z": cur_z, "kind": "group", "name": s_name})
                    child_tf = _group_child_transform(shape, bounds)
                    _walk_shapes(shape.shapes, layer_label, child_tf)
                    continue

                pic_obj = _shape_image(shape)
                if s_type == MSO_SHAPE_TYPE.PICTURE or pic_obj is not None:
                    img_info = None
                    raw_ext = ""
                    try:
                        img = pic_obj or shape.image
                        raw_ext = str(getattr(img, "ext", "") or "png").lower()
                        norm = _normalize_image_bytes(img.blob, raw_ext)
                        if norm is not None:
                            img_bytes, out_ext = norm
                            digest = hashlib.sha256(img_bytes).hexdigest()
                            if digest in seen_hashes:
                                img_info = seen_hashes[digest]
                            elif image_count < MAX_PPT_IMAGES:
                                img_name = f"{stem}_s{s_idx}_L{layer_label.replace('.', '_')}{out_ext}"
                                if image_register_fn is not None:
                                    rec = image_register_fn(img_name, img_bytes)
                                    img_info = {"id": rec["id"], "filename": rec["filename"]}
                                else:
                                    img_info = {"id": digest[:10], "filename": img_name}
                                seen_hashes[digest] = img_info
                                image_count += 1
                                if img_info["id"] not in extracted_image_ids:
                                    extracted_image_ids.append(img_info["id"])
                    except Exception:
                        img_info = None

                    if img_info:
                        if img_info["id"] not in slide_image_ids:
                            slide_image_ids.append(img_info["id"])
                        slide_pictures.append({"layer": f"L{layer_label}", "z": cur_z, "bounds": bounds, **img_info})
                        slide_lines.append(
                            f"- **Layer L{layer_label} [Picture: {s_name}]** "
                            f"[Attachment id={img_info['id']} name={img_info['filename']} type=image] pos={b_str}"
                        )
                        slide_layer_summaries.append(
                            {"layer": f"L{layer_label}", "z": cur_z, "kind": "picture", "file_id": img_info["id"]}
                        )
                    else:
                        slide_lines.append(
                            f"- **Layer L{layer_label} [Graphic/Metafile: {s_name}.{raw_ext or 'img'}]** pos={b_str}"
                        )
                    continue

                if getattr(shape, "has_table", False):
                    tbl_md = _table_to_markdown(shape.table)
                    slide_lines.append(f"- **Layer L{layer_label} [Table: {s_name}]** pos={b_str}\n{tbl_md}")
                    slide_layer_summaries.append({"layer": f"L{layer_label}", "z": cur_z, "kind": "table", "name": s_name})
                    continue

                if getattr(shape, "has_chart", False):
                    chart_txt = _extract_chart_summary(shape.chart)
                    slide_lines.append(f"- **Layer L{layer_label} [Chart: {s_name}]** pos={b_str}: {chart_txt}")
                    slide_layer_summaries.append({"layer": f"L{layer_label}", "z": cur_z, "kind": "chart", "name": s_name})
                    continue

                text_lines = _text_frame_lines(shape.text_frame) if getattr(shape, "has_text_frame", False) else []
                kind_label = "TextBox" if s_type == MSO_SHAPE_TYPE.TEXT_BOX else (
                    "Placeholder" if getattr(shape, "is_placeholder", False) else "Shape"
                )
                auto_hint = ""
                try:
                    if hasattr(shape, "auto_shape_type") and shape.auto_shape_type:
                        auto_hint = f"/{shape.auto_shape_type.name.lower()}"
                except Exception:
                    auto_hint = ""

                if text_lines:
                    joined = " ; ".join(text_lines)
                    slide_lines.append(f"- **Layer L{layer_label} [{kind_label}{auto_hint}: {s_name}]** pos={b_str}: {joined}")
                    slide_overlays.append(
                        {"layer": f"L{layer_label}", "z": cur_z, "kind": f"{kind_label}{auto_hint}", "name": s_name, "text": joined, "bounds": bounds}
                    )
                    slide_layer_summaries.append({"layer": f"L{layer_label}", "z": cur_z, "kind": kind_label.lower(), "name": s_name})
                    continue

                xml_txt = _extract_xml_text(shape)
                if xml_txt:
                    slide_lines.append(f"- **Layer L{layer_label} [Diagram/Graphic: {s_name}]** pos={b_str}: {xml_txt}")
                    slide_overlays.append(
                        {"layer": f"L{layer_label}", "z": cur_z, "kind": "diagram", "name": s_name, "text": xml_txt, "bounds": bounds}
                    )
                    continue

                marker_hint = f"{s_name} {auto_hint} {s_type}".lower()
                if any(k in marker_hint for k in ANNOTATION_KEYWORDS):
                    slide_overlays.append(
                        {"layer": f"L{layer_label}", "z": cur_z, "kind": f"annotation{auto_hint}", "name": s_name, "text": "", "bounds": bounds}
                    )
                    slide_lines.append(f"- **Layer L{layer_label} [Annotation{auto_hint}: {s_name}]** pos={b_str}")

        _walk_shapes(slide.shapes)

        overlap_notes: list[str] = []
        overlap_meta: list[dict[str, Any]] = []
        for ov in slide_overlays:
            for pic in slide_pictures:
                if ov["z"] <= pic["z"]:
                    continue
                rel = _rect_center_on_target(ov["bounds"], pic["bounds"])
                if rel is None:
                    continue
                rx, ry = rel
                note_txt = f" label=\"{ov['text'][:120]}\"" if ov["text"] else ""
                overlap_notes.append(
                    f"- **{ov['layer']} ({ov['kind']} `{ov['name']}`)** overlaps "
                    f"Picture {pic['layer']} `[id={pic['id']} name={pic['filename']}]` at **(x={rx}%, y={ry}%)**{note_txt}"
                )
                overlap_meta.append(
                    {
                        "overlay_layer": ov["layer"],
                        "picture_id": pic["id"],
                        "x_pct": rx,
                        "y_pct": ry,
                        "label": ov["text"][:120],
                    }
                )
        if overlap_notes:
            slide_lines.append("#### Image Overlay & Hotspot Mapping")
            slide_lines.extend(overlap_notes)

        try:
            layout_extras: list[str] = []
            for lsh in getattr(slide.slide_layout, "shapes", []):
                if not getattr(lsh, "is_placeholder", False) and getattr(lsh, "has_text_frame", False):
                    txt = " ".join(lsh.text_frame.text.split())
                    if txt:
                        layout_extras.append(txt)
            if layout_extras:
                slide_lines.append("#### Layout Layer Text")
                slide_lines.extend(f"- {t}" for t in dict.fromkeys(layout_extras))
        except Exception:
            pass

        if getattr(slide, "has_notes_slide", False):
            try:
                notes_txt = " ".join(slide.notes_slide.notes_text_frame.text.split())
                if notes_txt:
                    notes_count += 1
                    slide_lines.append("#### Speaker Notes Layer")
                    slide_lines.append(notes_txt)
            except Exception:
                pass

        md_sections.append("\n".join(slide_lines))
        slides_meta.append(
            {
                "slide_no": s_idx,
                "title": title_txt,
                "layout": layout_name,
                "hidden": hidden,
                "image_ids": slide_image_ids,
                "layers_count": len(slide_layer_summaries),
                "overlays": overlap_meta[:10],
            }
        )

    full_md = "\n\n---\n\n".join(md_sections).strip() or "(Empty PowerPoint deck)"
    if truncated_slides:
        full_md += f"\n\n*(Showing first {MAX_PPT_SLIDES} of {len(all_slides)} slides)*"
    truncated_chars = len(full_md) > MAX_PPT_PREVIEW_CHARS
    return full_md[:MAX_PPT_PREVIEW_CHARS], {
        "slides": len(all_slides),
        "parsed_slides": len(slides_meta),
        "layers": total_layers,
        "images": len(extracted_image_ids),
        "notes_slides": notes_count,
        "extracted_image_ids": extracted_image_ids,
        "slide_summaries": slides_meta[:30],
        "truncated": truncated_slides or truncated_chars,
    }
