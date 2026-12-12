"""Full-page interactive Case Preview supporting all 5 question types and interactive spot picker."""

from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path
from typing import Any

import streamlit as st

from actions.case_api import normalize_case_payload
from actions.local_targets import TargetManager
from core.storage import Storage
from ui.spot_picker import spot_image_picker

OPTION_LETTERS = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"


def _pick_thumbnail_path(
    storage: Storage,
    slides: list[dict[str, Any]],
    image_files: list[dict[str, Any]],
    thumbnail_id: str = "",
) -> str | None:
    if thumbnail_id:
        rec = storage.get_file(thumbnail_id)
        if rec and rec.get("category") == "image" and Path(rec.get("path", "")).exists():
            return str(rec["path"])
    for slide in slides:
        for fid in slide.get("image_ids", []):
            rec = storage.get_file(str(fid))
            if rec and rec.get("category") == "image" and Path(rec.get("path", "")).exists():
                return str(rec["path"])
    if image_files:
        return str(image_files[0]["path"])
    return None


def build_case_preview_data(storage: Storage, thread_id: str) -> dict[str, Any]:
    """Assemble staged case data or an empty Preview template when none is staged."""
    draft = storage.get_staged_draft(thread_id)
    files = storage.list_files(thread_id)
    image_files = [f for f in files if f.get("category") == "image" and Path(f.get("path", "")).exists()]
    fallback_image_ids = [f["id"] for f in image_files]
    valid_ids = {f["id"] for f in files}

    if draft and draft.get("target_id") == "case_builder":
        fields = draft.get("fields", {})
        norm, _ = normalize_case_payload(fields, valid_file_ids=valid_ids)
        slides = norm.get("slides") or []
        if not slides:
            slides = [{"slide_no": 1, "slide_title": "Slide - 1", "image_ids": fallback_image_ids, "questions": []}]
        elif not any(s.get("image_ids") for s in slides) and fallback_image_ids:
            slides[0]["image_ids"] = fallback_image_ids
        return {
            "has_case_data": True,
            "case_name": norm["case_name"],
            "case_category": norm["category"],
            "thumbnail_id": norm.get("thumbnail_id", ""),
            "thumbnail_path": _pick_thumbnail_path(storage, slides, image_files, norm.get("thumbnail_id", "")),
            "case_description": norm["case_description"] or "No description provided.",
            "slides": slides,
        }

    return {
        "has_case_data": False,
        "case_name": "Untitled Case",
        "case_category": "Category",
        "thumbnail_id": "",
        "thumbnail_path": None,
        "case_description": "No case generated yet. Click Back to chat with AI or attach files/ZIP to populate this template.",
        "slides": [
            {
                "slide_no": 1,
                "slide_title": "Slide - 1",
                "description": "",
                "image_ids": [],
                "questions": [],
            }
        ],
    }


def _resolve_slide_images(storage: Storage, image_ids: list[str]) -> list[dict[str, Any]]:
    resolved: list[dict[str, Any]] = []
    for fid in image_ids:
        rec = storage.get_file(str(fid))
        if rec and rec.get("category") == "image" and Path(rec.get("path", "")).exists():
            resolved.append(rec)
    return resolved


@st.fragment(run_every="1s")
def _render_rapid_timer(
    ts_key: str,
    seconds_limit: int,
    r_ans: dict[int, dict[str, Any]],
    r_idx: int,
    dash_key: str,
    item: dict[str, Any],
    total_items: int,
    ans_state: dict[str, Any],
) -> None:
    start_ts = float(st.session_state.get(ts_key, time.monotonic()))
    remaining = max(0, seconds_limit - int(time.monotonic() - start_ts))
    if remaining == 0:
        if r_idx not in r_ans:
            typed = str(st.session_state.get(dash_key, "") or "")
            _, expected_disp = _check_rapid_answer(typed, item)
            r_ans[r_idx] = {
                "text": typed,
                "correct": False,
                "expected": expected_disp,
                "elapsed": seconds_limit,
                "on_time": False,
                "timed_out": True,
            }
            if len(r_ans) == total_items:
                ans_state["submitted"] = True
            st.rerun(scope="app")
        st.badge("0s left — Time's up", icon=":material/timer_off:", color="red")
    elif remaining <= 3:
        st.badge(f"{remaining}s left", icon=":material/timer:", color="red")
    else:
        st.badge(f"{remaining}s left", icon=":material/timer:", color="violet")


def _check_rapid_answer(user_text: str, item: dict[str, Any]) -> tuple[bool, str]:
    cleaned = user_text.strip().lower()
    accepted = [str(a).strip() for a in (item.get("accepted_answers") or []) if str(a).strip()]
    if accepted:
        return cleaned in {a.lower() for a in accepted}, ", ".join(accepted)
    ans = item.get("answer", "")
    if isinstance(ans, bool):
        expected = "true" if ans else "false"
        aliases = {"true", "t", "yes"} if ans else {"false", "f", "no"}
        return cleaned in aliases, expected.title()
    ans_str = str(ans or "").strip()
    if ans_str:
        return cleaned == ans_str.lower(), ans_str
    return bool(cleaned), ""


def _render_question_body(
    storage: Storage,
    slide_image_ids: list[str],
    thread_id: str,
    slide_idx: int,
    q_idx: int,
    active_q: dict[str, Any],
    ans_state: dict[str, Any],
) -> None:
    """Render interactive controls for MCQ, Fill in the blanks, Mark the spot, Jumbling, or Rapid."""
    q_type = active_q.get("question_type", "MCQ")
    prefix = f"{thread_id}_{slide_idx}_{q_idx}"

    if q_type == "Rapid":
        items = active_q.get("items") or []
        sec = int(active_q.get("seconds_per_item") or 10)
        if not items:
            st.caption("No rapid-fire items provided.")
            return
        r_idx_key = f"pv_rapid_idx_{prefix}"
        r_ans_key = f"pv_rapid_ans_{prefix}"
        r_idx = max(0, min(int(st.session_state.get(r_idx_key, 0)), len(items) - 1))
        st.session_state[r_idx_key] = r_idx
        raw_ans = st.session_state.get(r_ans_key)
        r_ans: dict[int, dict[str, Any]] = (
            {k: v for k, v in raw_ans.items() if isinstance(v, dict)}
            if isinstance(raw_ans, dict)
            else {}
        )
        st.session_state[r_ans_key] = r_ans
        item = items[r_idx]
        ts_key = f"pv_rapid_ts_{prefix}_{r_idx}"
        dash_key = f"pv_rapid_dash_{prefix}_{r_idx}"
        slot_key = f"pv_rapid_active_slot_{thread_id}"
        current_slot = (slide_idx, q_idx, r_idx)
        if st.session_state.get(slot_key) != current_slot:
            st.session_state[slot_key] = current_slot
            if r_idx not in r_ans:
                st.session_state[ts_key] = time.monotonic()
        elif ts_key not in st.session_state:
            st.session_state[ts_key] = time.monotonic()

        item_record = r_ans.get(r_idx)
        with st.container(horizontal=True, horizontal_alignment="distribute", vertical_alignment="center"):
            st.caption(f"Item {r_idx + 1} of {len(items)}")
            if not isinstance(item_record, dict):
                _render_rapid_timer(ts_key, sec, r_ans, r_idx, dash_key, item, len(items), ans_state)
            elif item_record.get("timed_out"):
                st.badge(f"Time's up ({sec}s)", icon=":material/timer_off:", color="red")
            else:
                on_time = bool(item_record.get("on_time", True))
                st.badge(
                    f"Answered in {item_record.get('elapsed', 0)}s",
                    icon=":material/check_circle:",
                    color="green" if on_time else "orange",
                )

        st.markdown(item["statement"])
        dash_val = st.text_input(
            "Rapid answer",
            value=str(item_record.get("text", "")) if isinstance(item_record, dict) else "",
            placeholder=f"Fill in the dash within {sec}s...",
            label_visibility="collapsed",
            key=dash_key,
        )
        with st.container(horizontal=True, vertical_alignment="center", gap="small"):
            if st.button("Submit", type="primary", key=f"pv_rapid_submit_{prefix}_{r_idx}"):
                elapsed = max(0, round(time.monotonic() - float(st.session_state.get(ts_key, time.monotonic()))))
                is_correct, expected_disp = _check_rapid_answer(dash_val, item)
                r_ans[r_idx] = {
                    "text": dash_val,
                    "correct": is_correct,
                    "expected": expected_disp,
                    "elapsed": elapsed,
                    "on_time": elapsed <= sec,
                    "timed_out": False,
                }
                if len(r_ans) == len(items):
                    ans_state["submitted"] = True
                st.rerun()
            if isinstance(item_record, dict):
                if st.button(f"Retry ({sec}s)", icon=":material/replay:", key=f"pv_rapid_retry_{prefix}_{r_idx}"):
                    r_ans.pop(r_idx, None)
                    ans_state["submitted"] = False
                    st.session_state.pop(dash_key, None)
                    st.session_state[ts_key] = time.monotonic()
                    st.rerun()

        if isinstance(item_record, dict):
            on_time = bool(item_record.get("on_time", True))
            timing_note = "" if on_time else f" (exceeded {sec}s limit)"
            expected_txt = str(item_record.get("expected") or "")
            if item_record.get("timed_out"):
                msg = f"Time's up! Expected answer: **{expected_txt}**." if expected_txt else "Time's up!"
                st.warning(msg, icon=":material/timer_off:")
            elif item_record.get("correct"):
                st.success(f"Correct!{timing_note}", icon=":material/check_circle:")
            elif expected_txt:
                st.info(f"Recorded{timing_note}. Answer: **{expected_txt}**.")
            else:
                st.info(f"Recorded{timing_note}.")

        with st.container(horizontal=True, horizontal_alignment="distribute", vertical_alignment="center"):
            if st.button(
                "Prev item",
                icon=":material/chevron_left:",
                disabled=r_idx <= 0,
                key=f"pv_rapid_prev_{prefix}",
            ):
                st.session_state[r_idx_key] = r_idx - 1
                st.rerun()
            if st.button(
                "Next item",
                icon=":material/chevron_right:",
                icon_position="right",
                disabled=r_idx >= len(items) - 1,
                key=f"pv_rapid_next_{prefix}",
            ):
                next_idx = r_idx + 1
                st.session_state[r_idx_key] = next_idx
                st.session_state.setdefault(f"pv_rapid_ts_{prefix}_{next_idx}", time.monotonic())
                st.rerun()

        if len(r_ans) == len(items):
            score = sum(1 for i in range(len(items)) if r_ans.get(i, {}).get("correct"))
            st.success(f"Rapid fire completed: {score} / {len(items)} correct.", icon=":material/check_circle:")
            if active_q.get("explanation"):
                st.caption(active_q["explanation"])
        return

    if q_type == "Fill in the blanks":
        blank_val = st.text_input(
            "Fill in the blank",
            value=str(ans_state.get("selected") or ""),
            placeholder="Type the missing word or phrase...",
            label_visibility="collapsed",
            key=f"pv_blank_{prefix}",
        )
        ans_state["selected"] = blank_val
        if st.button("Submit", type="primary", key=f"pv_submit_{prefix}"):
            ans_state["submitted"] = True
            st.rerun()
        if ans_state.get("submitted"):
            accepted = [str(a).strip().lower() for a in (active_q.get("accepted_answers") or [])]
            if accepted and blank_val.strip().lower() in accepted:
                st.success("Correct answer recorded.", icon=":material/check_circle:")
            elif accepted:
                st.info(f"Recorded. Accepted: **{', '.join(active_q.get('accepted_answers', []))}**")
            else:
                st.success("Response submitted.", icon=":material/check_circle:")
            if active_q.get("explanation"):
                st.caption(active_q["explanation"])
        return

    if q_type == "Mark the spot":
        comp_key = f"pv_spot_ccv2_{prefix}"
        comp_state = st.session_state.get(comp_key)
        pt = (
            comp_state.get("point")
            if isinstance(comp_state, dict) and isinstance(comp_state.get("point"), dict)
            else (ans_state.get("selected") if isinstance(ans_state.get("selected"), dict) else None)
        )
        spot_q_img_id = str(
            active_q.get("image_id") or (active_q.get("hotspot") or {}).get("image_id") or ""
        ).strip()
        spot_candidates = (
            _resolve_slide_images(storage, [spot_q_img_id])
            if spot_q_img_id
            else _resolve_slide_images(storage, slide_image_ids)
        )
        if spot_candidates:
            tgt_spec = (
                active_q.get("hotspot")
                if ans_state.get("submitted") and isinstance(active_q.get("hotspot"), dict)
                else None
            )
            val = spot_image_picker(
                spot_candidates[0]["path"],
                key=comp_key,
                point=pt,
                target=tgt_spec,
            )
            if isinstance(val, dict) and "x_pct" in val and "y_pct" in val:
                pt = val
        else:
            with st.container(border=True, height=220, vertical_alignment="center"):
                st.markdown(":gray[Abnormality image not found]", text_alignment="center")

        if pt and "x_pct" in pt and "y_pct" in pt:
            ans_state["selected"] = pt
        else:
            st.caption("Click directly on the abnormality image above to mark the spot, then click **Submit**.")

        with st.container(horizontal=True, vertical_alignment="center", gap="small"):
            if st.button("Submit", type="primary", disabled=pt is None or not spot_candidates, key=f"pv_submit_{prefix}"):
                ans_state["submitted"] = True
                st.rerun()
            if pt is not None:
                if st.button("Clear mark", icon=":material/backspace:", key=f"pv_spot_clear_{prefix}"):
                    st.session_state.pop(comp_key, None)
                    ans_state["selected"] = None
                    ans_state["submitted"] = False
                    st.rerun()

        if ans_state.get("submitted") and isinstance(ans_state.get("selected"), dict):
            sel = ans_state["selected"]
            ux, uy = float(sel["x_pct"]), float(sel["y_pct"])
            spot = active_q.get("hotspot") or {}
            tx, ty, rad = float(spot.get("x_pct", 50.0)), float(spot.get("y_pct", 50.0)), float(spot.get("radius_pct", 6.5))
            dist = ((ux - tx) ** 2 + (uy - ty) ** 2) ** 0.5
            if dist <= rad:
                st.success("Spot matched!", icon=":material/check_circle:")
            else:
                st.info("Not matched. Adjust your marker on the image and click **Submit** again.")
            if active_q.get("explanation"):
                st.caption(active_q["explanation"])
        return

    if q_type == "Jumbling":
        correct_order = list(active_q.get("correct_order") or [])
        left_items = list(active_q.get("left_items") or [])
        if not correct_order:
            st.warning(
                "Matching pairs are missing for this Jumbling question. Click **Back** and ask AI to add matching left/right pairs.",
                icon=":material/warning:",
            )
            if left_items:
                for item_txt in left_items:
                    with st.container(border=True, gap=None):
                        st.markdown(item_txt)
            return
        if len(left_items) != len(correct_order):
            left_items = [f"Step {i + 1}" for i in range(len(correct_order))]
        j_key = f"pv_jumble_{prefix}"
        existing_jumble = st.session_state.get(j_key)
        if not isinstance(existing_jumble, list) or len(existing_jumble) != len(correct_order):
            initial = list(reversed(correct_order)) if len(correct_order) > 1 else list(correct_order)
            st.session_state[j_key] = initial
        current_order: list[str] = list(st.session_state[j_key])

        hdr_l, hdr_r = st.columns([0.85, 1.35], gap="small")
        with hdr_l:
            st.caption("**Fixed (Left)**")
        with hdr_r:
            st.caption("**Match Position (Right)**")

        for row_idx, right_text in enumerate(current_order):
            l_col, r_col = st.columns([0.85, 1.35], gap="small", vertical_alignment="center")
            with l_col:
                with st.container(border=True, gap=None):
                    st.markdown(f"**{left_items[row_idx]}**")
            with r_col:
                with st.container(border=True, gap=None):
                    with st.container(
                        horizontal=True,
                        horizontal_alignment="distribute",
                        vertical_alignment="center",
                        gap="xsmall",
                    ):
                        st.markdown(right_text)
                        with st.container(horizontal=True, gap="xsmall"):
                            if st.button("", icon=":material/arrow_upward:", disabled=row_idx == 0, key=f"pv_j_up_{prefix}_{row_idx}"):
                                current_order[row_idx - 1], current_order[row_idx] = current_order[row_idx], current_order[row_idx - 1]
                                st.session_state[j_key] = current_order
                                st.rerun()
                            if st.button("", icon=":material/arrow_downward:", disabled=row_idx >= len(current_order) - 1, key=f"pv_j_dn_{prefix}_{row_idx}"):
                                current_order[row_idx + 1], current_order[row_idx] = current_order[row_idx], current_order[row_idx + 1]
                                st.session_state[j_key] = current_order
                                st.rerun()

        ans_state["selected"] = current_order
        if st.button("Submit", type="primary", key=f"pv_submit_{prefix}"):
            ans_state["submitted"] = True
            st.rerun()
        if ans_state.get("submitted"):
            matched = sum(1 for a, b in zip(current_order, correct_order) if a == b)
            if current_order == correct_order:
                st.success(f"All {matched} / {len(correct_order)} positions matched!", icon=":material/check_circle:")
            else:
                st.info(f"{matched} / {len(correct_order)} positions matched. Adjust positions to match the left column.")
            if active_q.get("explanation"):
                st.caption(active_q["explanation"])
        return

    options = active_q.get("options") or []
    if options:
        for opt_idx, opt_text in enumerate(options):
            letter = OPTION_LETTERS[opt_idx] if opt_idx < len(OPTION_LETTERS) else str(opt_idx + 1)
            is_selected = ans_state.get("selected") == opt_idx
            if st.button(
                f"{letter}   {opt_text}",
                type="primary" if is_selected else "secondary",
                width="stretch",
                key=f"pv_opt_{prefix}_{opt_idx}",
            ):
                ans_state["selected"] = opt_idx
                st.rerun()
    else:
        ans_state["selected"] = st.text_area(
            "Your answer",
            value=str(ans_state.get("selected") or ""),
            placeholder="Enter your answer...",
            label_visibility="collapsed",
            height=110,
            key=f"pv_free_{prefix}",
        )

    if st.button("Submit", type="primary", key=f"pv_submit_{prefix}"):
        ans_state["submitted"] = True
        st.rerun()

    if ans_state.get("submitted"):
        correct_idx = active_q.get("correct_index")
        if isinstance(correct_idx, int) and options and 0 <= correct_idx < len(options):
            if ans_state.get("selected") == correct_idx:
                st.success("Correct answer recorded.", icon=":material/check_circle:")
            else:
                corr_letter = OPTION_LETTERS[correct_idx]
                st.info(f"Answer recorded. Expected option: **{corr_letter}**.")
        else:
            st.success("Response submitted.", icon=":material/check_circle:")
        if active_q.get("explanation"):
            st.caption(active_q["explanation"])


def render_case_preview_page(
    storage: Storage, target_manager: TargetManager, thread_id: str
) -> None:
    """Render the clean full-page interactive Case Preview matching the case schema."""
    case_data = build_case_preview_data(storage, thread_id)
    has_case_data = bool(case_data.get("has_case_data", False))
    case_name = case_data["case_name"]
    case_category = case_data["case_category"]
    thumb_id = case_data.get("thumbnail_id", "")
    thumb_path = case_data.get("thumbnail_path")
    case_desc = case_data["case_description"]
    slides: list[dict[str, Any]] = case_data["slides"]
    total_questions = sum(len(s.get("questions", [])) for s in slides)

    slide_key = f"pv_slide_idx_{thread_id}"
    answers_key = f"pv_answers_{thread_id}"
    sig_key = f"pv_case_sig_{thread_id}"
    cur_sig = hashlib.sha256(json.dumps(slides, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()[:16]
    if st.session_state.get(sig_key) != cur_sig:
        st.session_state[sig_key] = cur_sig
        st.session_state.pop(answers_key, None)
        for k in [
            k
            for k in list(st.session_state.keys())
            if isinstance(k, str)
            and k.startswith(("pv_spot_ccv2_", "pv_jumble_", "pv_rapid_ans_", "pv_rapid_ts_", "pv_rapid_idx_"))
            and f"_{thread_id}_" in k
        ]:
            st.session_state.pop(k, None)
    slide_idx = max(0, min(int(st.session_state.get(slide_key, 0)), len(slides) - 1))
    st.session_state[slide_key] = slide_idx
    answers: dict[str, dict[str, Any]] = st.session_state.setdefault(answers_key, {})

    active_slide = slides[slide_idx]
    slide_questions: list[dict[str, Any]] = active_slide.get("questions", [])
    q_key = f"pv_q_idx_{thread_id}_{slide_idx}"
    q_idx = max(0, min(int(st.session_state.get(q_key, 0)), len(slide_questions) - 1)) if slide_questions else 0
    st.session_state[q_key] = q_idx
    header_desc = " ".join(str(active_slide.get("description") or case_desc).split())

    with st.container(key="case_preview_page"):
        with st.container(border=True, key="preview_header_card", gap=None):
            name_col, desc_col, count_col = st.columns(
                [1.45, 2.0, 0.55], gap="medium", vertical_alignment="center", divider=True
            )
            with name_col:
                if thumb_path:
                    thumb_sub, title_sub = st.columns([0.24, 0.76], gap="small", vertical_alignment="center")
                    with thumb_sub:
                        with st.container(key="preview_thumb"):
                            st.image(thumb_path, width=44, alt=f"{case_name} thumbnail")
                    with title_sub:
                        st.markdown(f"**{case_name}**")
                        st.caption(case_category)
                else:
                    st.markdown(f":primary[:material/clinical_notes:] **{case_name}**")
                    st.caption(case_category)
            with desc_col:
                st.markdown("**Case Description**")
                with st.container(key="preview_desc_clamp"):
                    st.markdown(header_desc)
            with count_col:
                st.markdown("**Total Questions**", text_alignment="center")
                st.markdown(f"### :primary[{total_questions}]", text_alignment="center")

        with st.container(border=True, key="preview_slide_card", gap="medium"):
            with st.container(
                horizontal=True, horizontal_alignment="distribute", vertical_alignment="center"
            ):
                with st.container(horizontal=True, gap="xsmall", wrap=False):
                    for idx, s in enumerate(slides):
                        if st.button(
                            s["slide_title"],
                            type="primary" if idx == slide_idx else "tertiary",
                            key=f"pv_slide_tab_{thread_id}_{idx}",
                        ):
                            st.session_state[slide_key] = idx
                            st.rerun()
                with st.container(horizontal=True, gap="xsmall"):
                    if st.button(
                        "",
                        icon=":material/chevron_left:",
                        type="tertiary",
                        disabled=slide_idx <= 0,
                        key=f"pv_slide_prev_{thread_id}",
                    ):
                        st.session_state[slide_key] = slide_idx - 1
                        st.rerun()
                    if st.button(
                        "",
                        icon=":material/chevron_right:",
                        type="tertiary",
                        disabled=slide_idx >= len(slides) - 1,
                        key=f"pv_slide_next_{thread_id}",
                    ):
                        st.session_state[slide_key] = slide_idx + 1
                        st.rerun()

            left_col, right_col = st.columns([1.2, 1.0], gap="large", vertical_alignment="top")

            with left_col:
                if slide_questions:
                    q_total = len(slide_questions)
                    st.markdown(f"**Question {q_idx + 1} Of {q_total}**")
                    if q_total > 1:
                        completed_q = sum(
                            1
                            for i in range(q_total)
                            if answers.get(f"{slide_idx}:{i}", {}).get("submitted")
                        )
                        st.progress(completed_q / q_total)

                    active_q = slide_questions[q_idx]
                    st.markdown(f"**{active_q['question']}**")
                    ans_state = answers.setdefault(f"{slide_idx}:{q_idx}", {"selected": None, "submitted": False})
                    if active_q.get("question_type") != "Rapid":
                        st.session_state.pop(f"pv_rapid_active_slot_{thread_id}", None)
                    _render_question_body(
                        storage,
                        active_slide.get("image_ids", []),
                        thread_id,
                        slide_idx,
                        q_idx,
                        active_q,
                        ans_state,
                    )
                else:
                    st.info(
                        "No questions structured for this slide yet. Use **Back** to ask AI to add questions.",
                        icon=":material/quiz:",
                    )

            with right_col:
                slide_images = _resolve_slide_images(storage, active_slide.get("image_ids", []))
                if slide_images:
                    img_key = f"pv_img_idx_{thread_id}_{slide_idx}"
                    img_idx = max(0, min(int(st.session_state.get(img_key, 0)), len(slide_images) - 1))
                    st.session_state[img_key] = img_idx
                    active_img = slide_images[img_idx]
                    st.image(
                        active_img["path"],
                        width="stretch",
                        alt=f"{case_name} {active_slide['slide_title']} image {img_idx + 1}",
                    )
                    if len(slide_images) > 1:
                        with st.container(
                            horizontal=True, horizontal_alignment="center", vertical_alignment="center", gap="small"
                        ):
                            if st.button(
                                "",
                                icon=":material/chevron_left:",
                                disabled=img_idx <= 0,
                                key=f"pv_img_prev_{thread_id}_{slide_idx}",
                            ):
                                st.session_state[img_key] = img_idx - 1
                                st.rerun()
                            st.caption(f"{img_idx + 1} / {len(slide_images)}")
                            if st.button(
                                "",
                                icon=":material/chevron_right:",
                                disabled=img_idx >= len(slide_images) - 1,
                                key=f"pv_img_next_{thread_id}_{slide_idx}",
                            ):
                                st.session_state[img_key] = img_idx + 1
                                st.rerun()
                else:
                    with st.container(border=True, height=280, vertical_alignment="center"):
                        st.markdown(":gray[No image attached to this slide]", text_alignment="center")

            if slide_questions:
                with st.container(
                    horizontal=True, horizontal_alignment="distribute", vertical_alignment="center"
                ):
                    if st.button(
                        "Previous",
                        icon=":material/chevron_left:",
                        disabled=q_idx <= 0,
                        key=f"pv_prev_q_{thread_id}_{slide_idx}",
                    ):
                        st.session_state[q_key] = q_idx - 1
                        st.rerun()

                    with st.container(horizontal=True, gap="xsmall"):
                        for i in range(len(slide_questions)):
                            if st.button(
                                str(i + 1),
                                type="primary" if i == q_idx else "secondary",
                                key=f"pv_qnum_{thread_id}_{slide_idx}_{i}",
                            ):
                                st.session_state[q_key] = i
                                st.rerun()

                    if st.button(
                        "Next",
                        icon=":material/chevron_right:",
                        icon_position="right",
                        type="primary" if q_idx < len(slide_questions) - 1 else "secondary",
                        disabled=q_idx >= len(slide_questions) - 1,
                        key=f"pv_next_q_{thread_id}_{slide_idx}",
                    ):
                        st.session_state[q_key] = q_idx + 1
                        st.rerun()

        with st.container(
            horizontal=True,
            horizontal_alignment="distribute",
            vertical_alignment="center",
            key="preview_bottom_bar",
        ):
            if st.button("Back", icon=":material/arrow_back:", type="primary", key="pv_back_btn"):
                st.session_state.pop(f"pv_rapid_active_slot_{thread_id}", None)
                st.session_state["active_view"] = "studio"
                st.session_state["ai_drawer_open"] = True
                st.rerun()

            if st.button(
                "Upload",
                icon=":material/cloud_upload:",
                type="primary",
                disabled=not has_case_data,
                key="pv_upload_btn",
            ):
                adapter = target_manager.get_adapter("case_builder")
                if adapter:
                    existing_draft = storage.get_staged_draft(thread_id) or {}
                    rec_id = (
                        existing_draft.get("record_id")
                        if existing_draft.get("target_id") == "case_builder"
                        else None
                    )
                    payload = {
                        "case_name": case_name,
                        "case_category": case_category,
                        "thumbnail_id": thumb_id,
                        "case_description": case_desc,
                        "slides_json": json.dumps(slides, ensure_ascii=False),
                        "source_thread_id": thread_id,
                    }
                    res = (
                        adapter.update_record(int(rec_id), payload, summary=f"Updated case: {case_name}")
                        if rec_id is not None and hasattr(adapter, "update_record")
                        else adapter.apply(payload, summary=f"Uploaded case: {case_name}")
                    )
                    if not res.get("ok") and rec_id is not None:
                        res = adapter.apply(payload, summary=f"Uploaded case: {case_name}")
                    if res.get("ok"):
                        saved_id = res.get("record_id") or rec_id
                        kept_draft = {
                            "target_id": "case_builder",
                            "target_name": adapter.get_schema().name,
                            "record_id": int(saved_id) if saved_id is not None else None,
                            "fields": {
                                "case_name": case_name,
                                "case_category": case_category,
                                "thumbnail_id": thumb_id,
                                "case_description": case_desc,
                                "slides_json": json.dumps(slides, ensure_ascii=False),
                            },
                            "missing_fields": [],
                            "warnings": [],
                            "source_map": existing_draft.get("source_map", {}),
                            "diffs": [],
                            "notes": f"Saved case #{saved_id}",
                        }
                        if kept_draft["record_id"] is None:
                            kept_draft.pop("record_id")
                        storage.save_staged_draft(thread_id, kept_draft)
                        st.session_state[f"case_dirty_{thread_id}"] = False
                        st.toast(f"Saved case `{case_name}`", icon=":material/check_circle:")
                        st.session_state["pv_upload_msg"] = (
                            f"Saved `{case_name}` (#{saved_id}). Use **Back** to edit or switch cases from the sidebar."
                        )
                        st.rerun()
                    else:
                        st.error(res.get("error", "Upload failed."))

            if st.button("Cancel", icon=":material/close:", type="primary", key="pv_cancel_btn"):
                st.session_state.pop(f"pv_rapid_active_slot_{thread_id}", None)
                st.session_state["active_view"] = "studio"
                st.session_state["ai_drawer_open"] = False
                st.rerun()

        if upload_msg := st.session_state.pop("pv_upload_msg", None):
            st.success(upload_msg, icon=":material/check_circle:")
