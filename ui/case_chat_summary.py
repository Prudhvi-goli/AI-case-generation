"""Structured in-chat Case Review summary rendering slides, images, questions, and abnormality spot."""

from __future__ import annotations

import hashlib
import json
from io import BytesIO
from pathlib import Path
from typing import Any

import streamlit as st
from PIL import Image, ImageDraw

from actions.case_api import normalize_case_payload
from core.storage import Storage

OPTION_LETTERS = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"

QTYPE_COLORS = {
    "MCQ": "blue",
    "Fill in the blanks": "green",
    "Abnormality": "red",
    "Jumbling": "violet",
    "Rapid": "orange",
}


@st.cache_data(ttl=300, max_entries=64, show_spinner=False)
def _render_spot_overlay_png(
    path_str: str,
    mtime: float,
    x_pct: float,
    y_pct: float,
    radius_pct: float,
) -> bytes:
    """Draw a medium square hotspot box onto an abnormality image for author review."""
    del mtime
    with Image.open(path_str) as src:
        img = src.convert("RGBA")
        img.thumbnail((720, 720))
        w, h = img.size
        overlay = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        draw = ImageDraw.Draw(overlay)

        cx = max(0, min(w - 1, int(round((x_pct / 100.0) * w))))
        cy = max(0, min(h - 1, int(round((y_pct / 100.0) * h))))
        half = max(14, int(round(min(w, h) * max(0.05, min(0.08, radius_pct / 150.0)))))
        stroke = max(2, min(w, h) // 160)

        draw.rectangle(
            [cx - half, cy - half, cx + half, cy + half],
            fill=(34, 197, 94, 48),
            outline=(34, 197, 94, 240),
            width=stroke + 1,
        )

        combined = Image.alpha_composite(img, overlay).convert("RGB")
        buf = BytesIO()
        combined.save(buf, format="PNG")
        return buf.getvalue()


def _resolve_images(storage: Storage, file_ids: list[str]) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for fid in file_ids:
        rec = storage.get_file(str(fid))
        if rec and rec.get("category") == "image" and Path(rec.get("path", "")).exists():
            items.append(rec)
    return items


def draft_summary_signature(draft: dict[str, Any] | None) -> str:
    """Return a short deterministic hash of the staged case draft for scroll tracking."""
    if not draft or draft.get("target_id") != "case_builder":
        return ""
    raw = json.dumps(draft.get("fields", {}), sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:12]


def _render_question_detail(
    storage: Storage,
    q: dict[str, Any],
    q_idx: int,
    slide_image_ids: list[str],
) -> None:
    q_type = str(q.get("question_type") or "MCQ")
    badge_color = QTYPE_COLORS.get(q_type, "gray")

    with st.container(horizontal=True, vertical_alignment="center", gap="small"):
        st.markdown(f"**Q{q_idx + 1}.**")
        st.badge(q_type, color=badge_color)
    st.markdown(q.get("question", ""))

    if q_type == "MCQ":
        options = q.get("options") or []
        corr_idx = q.get("correct_index")
        corr_ans = str(q.get("answer") or "").strip().lower()
        for o_idx, opt in enumerate(options):
            letter = OPTION_LETTERS[o_idx] if o_idx < len(OPTION_LETTERS) else str(o_idx + 1)
            is_corr = (isinstance(corr_idx, int) and o_idx == corr_idx) or (
                corr_ans and str(opt).strip().lower() == corr_ans
            )
            if is_corr:
                st.markdown(f"- **{letter}. {opt}** ✓")
            else:
                st.markdown(f"- {letter}. {opt}")

    elif q_type == "Fill in the blanks":
        accepted = q.get("accepted_answers") or []
        if accepted:
            st.markdown("Accepted: " + ", ".join(f"`{a}`" for a in accepted))

    elif q_type == "Jumbling":
        left = q.get("left_items") or []
        right = q.get("correct_order") or []
        if len(left) != len(right):
            left = [f"Step {i + 1}" for i in range(len(right))]
        for l_txt, r_txt in zip(left, right):
            st.markdown(f"- {l_txt} → **{r_txt}**")

    elif q_type == "Rapid":
        sec = int(q.get("seconds_per_item") or 10)
        st.caption(f"Timer: {sec}s per item")
        for r_idx, item in enumerate(q.get("items") or [], start=1):
            stmt = item.get("statement", "")
            ans = item.get("answer", "")
            st.markdown(f"{r_idx}. {stmt} → **`{ans}`**")

    elif q_type == "Abnormality":
        spot = q.get("hotspot") or {}
        img_id = str(q.get("image_id") or spot.get("image_id") or "").strip()
        cands = _resolve_images(storage, [img_id] if img_id else slide_image_ids)
        x_pct = float(spot.get("x_pct", 50.0))
        y_pct = float(spot.get("y_pct", 50.0))
        rad = float(spot.get("radius_pct", 6.5))
        if cands:
            p = Path(cands[0]["path"])
            annotated = _render_spot_overlay_png(str(p), p.stat().st_mtime, x_pct, y_pct, rad)
            st.image(
                annotated,
                width=240,
                alt=f"Abnormality target highlight for Q{q_idx + 1}",
            )
            st.caption(f"Abnormality image: `{cands[0]['filename']}` (target highlighted in green)")
        else:
            st.caption("Abnormality image not attached yet.")

    if q.get("explanation"):
        st.caption(f"Explanation: {q['explanation']}")


def render_case_chat_summary(
    storage: Storage,
    thread_id: str,
    draft: dict[str, Any] | None,
    *,
    key_suffix: str = "",
) -> None:
    """Render staged case overview, per-slide descriptions/images, and full question list inside chat."""
    if not draft or draft.get("target_id") != "case_builder":
        return

    files = storage.list_files(thread_id)
    valid_ids = {f["id"] for f in files}
    norm, _ = normalize_case_payload(draft.get("fields", {}), valid_file_ids=valid_ids)
    slides = norm.get("slides") or []
    total_q = sum(len(s.get("questions") or []) for s in slides)
    k_sfx = f"_{key_suffix}" if key_suffix else ""

    with st.container(border=True, key=f"chat_case_summary_{thread_id}{k_sfx}", gap="small"):
        thumb_cands = _resolve_images(storage, [norm.get("thumbnail_id", "")])
        with st.container(horizontal=True, vertical_alignment="center", gap="small"):
            if thumb_cands:
                st.image(thumb_cands[0]["path"], width=56, alt=f"Thumbnail for {norm['case_name']}")
            with st.container(gap=None):
                st.markdown(f"**{norm['case_name']}**")
                with st.container(horizontal=True, gap="xsmall"):
                    st.badge(norm["category"], color="primary")
                    if norm.get("price"):
                        st.badge(f"${norm['price']} USD", color="green")
                    else:
                        st.badge("Price: Not specified", color="orange")
                    st.caption(f"{len(slides)} slide(s) • {total_q} question(s)")

        if norm.get("case_description"):
            st.markdown(f"**Case Description:** {norm['case_description']}")

        for s_idx, slide in enumerate(slides):
            s_title = slide.get("slide_title") or f"Slide {s_idx + 1}"
            qs = slide.get("questions") or []
            s_imgs = _resolve_images(storage, slide.get("image_ids") or [])
            exp_label = f"{s_title} — {len(qs)} question{'s' if len(qs) != 1 else ''}"
            if s_imgs:
                exp_label += f", {len(s_imgs)} image{'s' if len(s_imgs) != 1 else ''}"

            exp = st.expander(
                exp_label,
                icon=":material/slideshow:",
                expanded=True,
                on_change="rerun",
                key=f"chat_sum_slide_{thread_id}{k_sfx}_{s_idx}",
            )
            if exp.open:
                with exp:
                    if slide.get("description"):
                        st.markdown(f"*{slide['description']}*")
                    if s_imgs:
                        st.caption("Slide images:")
                        with st.container(horizontal=True, gap="small"):
                            for img in s_imgs:
                                with st.container(gap=None, width=112):
                                    st.image(
                                        img["path"],
                                        width=108,
                                        alt=f"{s_title} image {img['filename']}",
                                    )
                                    st.caption(img["filename"])
                    if not qs:
                        st.caption("No questions on this slide yet.")
                    for q_idx, q in enumerate(qs):
                        _render_question_detail(storage, q, q_idx, slide.get("image_ids") or [])
                        if q_idx < len(qs) - 1:
                            st.divider()

        st.caption(
            "Everything looks good? Click **Preview** below to review it live and **Upload**—"
            "or tell me what you would like to change."
        )
