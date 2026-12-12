"""Structured Case API supporting 5 question types, official categories, and attachment IDs."""

from __future__ import annotations

import ast
import json
import re
import uuid
from typing import Any, Literal

from pydantic import BaseModel, Field

from core.storage import Storage

QuestionType = Literal["MCQ", "Fill in the blanks", "Abnormality", "Jumbling", "Rapid"]

SUPPORTED_QUESTION_TYPES: tuple[str, ...] = (
    "MCQ",
    "Fill in the blanks",
    "Abnormality",
    "Jumbling",
    "Rapid",
)

CASE_CATEGORIES: tuple[str, ...] = (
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
)

MAX_CASE_DESCRIPTION_CHARS = 2000


class RapidItem(BaseModel):
    """Single dash/short-answer (or boolean) item inside a Rapid fire question."""

    statement: str
    answer: str | bool = ""
    accepted_answers: list[str] = Field(default_factory=list)


class JumblePair(BaseModel):
    """Single left-fixed / right-repositionable match pair for Jumbling."""

    left: str
    right: str


class HotspotSpec(BaseModel):
    """Normalized percentage coordinates for a Mark the spot target."""

    image_id: str = ""
    image: str = ""
    x_pct: float = 50.0
    y_pct: float = 50.0
    radius_pct: float = 6.5


class CaseQuestion(BaseModel):
    """Canonical question model across all five supported question types."""

    question_no: int = 1
    question_type: QuestionType = "MCQ"
    question: str
    image_id: str = ""
    options: list[str] = Field(default_factory=list)
    answer: str | None = None
    correct_index: int | None = None
    accepted_answers: list[str] = Field(default_factory=list)
    hotspot: HotspotSpec | None = None
    left_items: list[str] = Field(default_factory=list)
    correct_order: list[str] = Field(default_factory=list)
    pairs: list[JumblePair] = Field(default_factory=list)
    items: list[RapidItem] = Field(default_factory=list)
    seconds_per_item: int = 10
    explanation: str = ""


class CaseSlide(BaseModel):
    """Single slide holding media attachment IDs and ordered questions."""

    slide_no: int = 1
    slide_title: str = ""
    description: str = ""
    image_ids: list[str] = Field(default_factory=list)
    questions: list[CaseQuestion] = Field(default_factory=list)


class CasePayload(BaseModel):
    """Top-level structured case contract aligned with case.json."""

    case_key: str = ""
    case_name: str
    category: str = "Bundle"
    price: str = ""
    thumbnail_id: str = ""
    case_description: str = ""
    slides: list[CaseSlide] = Field(default_factory=list)


def _normalize_price(raw_price: Any) -> tuple[str, str | None]:
    """Normalize a case-level USD dollar price, leaving unspecified values empty."""
    if raw_price is None or isinstance(raw_price, bool):
        return "", None
    text = str(raw_price).strip()
    if not text or text.lower() in {"none", "null", "n/a", "na", "unspecified", "missing", "not specified", "empty"}:
        return "", None
    cleaned = re.sub(r"^\s*(?:usd|\$)\s*", "", text, flags=re.I).strip()
    cleaned = re.sub(r"\s*(?:usd|dollars?)\s*$", "", cleaned, flags=re.I).replace(",", "").strip()
    try:
        amount = float(cleaned)
    except ValueError:
        return "", f"Price `{text}` was invalid; left empty (expecting USD amount)."
    if amount < 0:
        return "", f"Negative price `{text}` is invalid; left empty."
    return f"{amount:.2f}", None


def normalize_category(raw_category: Any) -> tuple[str, str | None]:
    """Match category against CASE_CATEGORIES, handling apostrophe variants."""
    text = str(raw_category or "").strip()
    if not text:
        return "Bundle", None
    canon_key = text.replace("'", "’").lower()
    for cat in CASE_CATEGORIES:
        if cat.lower() == canon_key:
            return cat, None
    return "Bundle", (
        f"Category `{text}` is outside allowed categories {list(CASE_CATEGORIES)}; defaulted to `Bundle`."
    )


def _normalize_question_type(raw_type: Any, q: dict[str, Any]) -> QuestionType:
    text = str(raw_type or "").strip().lower()
    if text in {"mcq", "multiple choice", "multiple_choice"}:
        return "MCQ"
    if text in {"fill in the blanks", "fill_in_the_blanks", "fill", "blank"}:
        return "Fill in the blanks"
    if text in {"mark the spot", "mark_the_spot", "hotspot", "spot", "abnormality"}:
        return "Abnormality"
    if text in {"jumbling", "jumble", "order", "ordering", "sequence"}:
        return "Jumbling"
    if text in {"rapid", "rapid fire", "rapid_fire", "true/false", "tf"}:
        return "Rapid"
    if q.get("items"):
        return "Rapid"
    if q.get("correct_order") or q.get("pairs"):
        return "Jumbling"
    if q.get("hotspot"):
        return "Abnormality"
    if q.get("accepted_answers"):
        return "Fill in the blanks"
    return "MCQ"


def _normalize_question(
    raw_q: Any,
    idx: int,
    valid_file_ids: set[str] | None,
    warnings: list[str],
    name_to_id: dict[str, str] | None = None,
) -> dict[str, Any] | None:
    def _resolve_ref(val: Any) -> str:
        text = str(val or "").strip()
        if not text:
            return ""
        if name_to_id and text not in (valid_file_ids or set()):
            mapped = name_to_id.get(text.lower()) or name_to_id.get(text.rsplit("/", 1)[-1].lower())
            if mapped:
                return mapped
        return text

    if isinstance(raw_q, str) and raw_q.strip():
        return CaseQuestion(question_no=idx + 1, question_type="MCQ", question=raw_q.strip()).model_dump()
    if not isinstance(raw_q, dict):
        return None
    q_text = str(
        raw_q.get("question")
        or raw_q.get("question_text")
        or raw_q.get("prompt")
        or raw_q.get("stem")
        or raw_q.get("title")
        or ""
    ).strip()
    if not q_text:
        return None

    q_type = _normalize_question_type(raw_q.get("question_type"), raw_q)
    raw_opts = raw_q.get("options") if raw_q.get("options") is not None else raw_q.get("choices")
    options = list(dict.fromkeys(str(o).strip() for o in (raw_opts or []) if str(o).strip()))
    answer = raw_q.get("answer")
    if answer is None:
        answer = raw_q.get("correct_answer") if raw_q.get("correct_answer") is not None else raw_q.get("correct_option")
    raw_ci = raw_q.get("correct_index")
    correct_idx: int | None = None
    if isinstance(raw_ci, int) and not isinstance(raw_ci, bool):
        correct_idx = raw_ci
    elif isinstance(raw_ci, str) and raw_ci.strip().isdigit():
        correct_idx = int(raw_ci.strip())
    if q_type == "MCQ":
        if correct_idx is None and isinstance(answer, str):
            ans_clean = answer.strip()
            lower_opts = [o.lower() for o in options]
            if ans_clean in options:
                correct_idx = options.index(ans_clean)
            elif ans_clean.lower() in lower_opts:
                correct_idx = lower_opts.index(ans_clean.lower())
                answer = options[correct_idx]
            elif len(ans_clean) == 1 and ans_clean.upper() in "ABCDEFGHIJKLMNOPQRSTUVWXYZ":
                l_idx = ord(ans_clean.upper()) - ord("A")
                if 0 <= l_idx < len(options):
                    correct_idx = l_idx
                    answer = options[l_idx]
        if (answer is None or not str(answer).strip()) and isinstance(correct_idx, int) and 0 <= correct_idx < len(options):
            answer = options[correct_idx]

    raw_acc = raw_q.get("accepted_answers") or raw_q.get("answers") or raw_q.get("blanks") or []
    if isinstance(raw_acc, str):
        raw_acc = [raw_acc]
    accepted = [str(a).strip() for a in raw_acc if str(a).strip()]
    if q_type == "Fill in the blanks" and not accepted and answer not in (None, ""):
        accepted = [str(answer).strip()]

    q_image_id = _resolve_ref(raw_q.get("image_id") or raw_q.get("image"))
    raw_hotspot = raw_q.get("hotspot")
    if not isinstance(raw_hotspot, dict):
        if isinstance(raw_q.get("coordinates"), dict):
            raw_hotspot = raw_q["coordinates"]
        elif any(k in raw_q for k in ("x_pct", "y_pct", "x", "y")):
            raw_hotspot = {
                "image_id": q_image_id,
                "x_pct": raw_q.get("x_pct", raw_q.get("x", 50.0)),
                "y_pct": raw_q.get("y_pct", raw_q.get("y", 50.0)),
                "radius_pct": raw_q.get("radius_pct", raw_q.get("radius", 6.5)),
            }

    hotspot = None
    if isinstance(raw_hotspot, dict):
        hs_img_id = _resolve_ref(raw_hotspot.get("image_id") or raw_hotspot.get("image") or q_image_id)
        if valid_file_ids is not None and hs_img_id and hs_img_id not in valid_file_ids:
            warnings.append(f"Unknown hotspot attachment ID `{hs_img_id}` on Q{idx + 1}.")
            hs_img_id = ""
        if hs_img_id and not q_image_id:
            q_image_id = hs_img_id
        hotspot = HotspotSpec(
            image_id=hs_img_id,
            image=str(raw_hotspot.get("image") or ""),
            x_pct=max(0.0, min(100.0, float(raw_hotspot.get("x_pct", raw_hotspot.get("x", 50.0))))),
            y_pct=max(0.0, min(100.0, float(raw_hotspot.get("y_pct", raw_hotspot.get("y", 50.0))))),
            radius_pct=max(2.0, min(35.0, float(raw_hotspot.get("radius_pct", raw_hotspot.get("radius", 6.5))))),
        )

    if valid_file_ids is not None and q_image_id and q_image_id not in valid_file_ids:
        warnings.append(f"Unknown question image ID `{q_image_id}` on Q{idx + 1}.")
        q_image_id = ""

    left_items = [str(s).strip() for s in (raw_q.get("left_items") or []) if s is not None and str(s).strip()]
    correct_order = [
        str(s).strip()
        for s in (raw_q.get("correct_order") or raw_q.get("right_items") or [])
        if s is not None and str(s).strip()
    ]
    pairs: list[JumblePair] = []
    for p in raw_q.get("pairs") or []:
        if (
            isinstance(p, dict)
            and p.get("left") is not None
            and str(p.get("left")).strip()
            and p.get("right") is not None
            and str(p.get("right")).strip()
        ):
            pairs.append(JumblePair(left=str(p["left"]).strip(), right=str(p["right"]).strip()))
    if pairs and not left_items:
        left_items = [p.left for p in pairs]
    if pairs and not correct_order:
        correct_order = [p.right for p in pairs]

    raw_rapid = raw_q.get("items") or raw_q.get("statements") or raw_q.get("rapid_items") or raw_q.get("questions") or []
    items: list[RapidItem] = []
    for it in raw_rapid:
        if not isinstance(it, dict):
            continue
        stmt = str(it.get("statement") or it.get("question") or it.get("prompt") or it.get("text") or "").strip()
        if not stmt:
            continue
        raw_ans = it.get("answer")
        if raw_ans is None:
            raw_ans = it.get("correct_answer") if it.get("correct_answer") is not None else it.get("expected", "")
        item_acc = [str(a).strip() for a in (it.get("accepted_answers") or []) if str(a).strip()]
        if not item_acc and not isinstance(raw_ans, bool) and not str(raw_ans or "").strip() and it.get("accepted_answers"):
            raw_ans = item_acc[0]
        items.append(
            RapidItem(
                statement=stmt,
                answer=raw_ans if isinstance(raw_ans, bool) else str(raw_ans or "").strip(),
                accepted_answers=item_acc,
            )
        )

    sec_raw = (
        raw_q.get("seconds_per_item")
        or raw_q.get("time_limit")
        or raw_q.get("timer_seconds")
        or raw_q.get("seconds")
        or 10
    )
    sec_match = re.search(r"\d+", str(sec_raw))
    sec_val = max(3, int(sec_match.group(0))) if sec_match else 10
    return CaseQuestion(
        question_no=int(raw_q.get("question_no") or (idx + 1)),
        question_type=q_type,
        question=q_text,
        image_id=q_image_id,
        options=options,
        answer=str(answer) if answer is not None else None,
        correct_index=int(correct_idx) if isinstance(correct_idx, int) else None,
        accepted_answers=accepted,
        hotspot=hotspot,
        left_items=left_items,
        correct_order=correct_order,
        pairs=pairs,
        items=items,
        seconds_per_item=sec_val,
        explanation=str(raw_q.get("explanation") or "").strip(),
    ).model_dump()


def _parse_slides_lenient(raw_slides: str) -> Any | None:
    """Parse JSON or near-JSON string, stripping fences, trailing commas, and mixed escapes."""
    text = raw_slides.strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json|JSON)?\s*|\s*```$", "", text, flags=re.DOTALL).strip()
    for candidate in (
        text,
        re.sub(r",\s*([\]}])", r"\1", re.sub(r'(?<=[\[{,:\s])\\"|\\"(?=[,:\]}\s])', '"', text.replace("“", '"').replace("”", '"'))),
    ):
        try:
            parsed = json.loads(candidate)
            if isinstance(parsed, dict) and "slides" in parsed and isinstance(parsed["slides"], list):
                return parsed["slides"]
            if isinstance(parsed, dict) and "questions" in parsed and "slide_no" in parsed:
                return [parsed]
            return parsed
        except json.JSONDecodeError:
            continue
    try:
        lit = ast.literal_eval(text)
        if isinstance(lit, (list, dict)):
            return lit["slides"] if isinstance(lit, dict) and isinstance(lit.get("slides"), list) else lit
    except (ValueError, SyntaxError, MemoryError):
        pass
    return None


def _unwrap_question_items(raw_qs: Any) -> list[Any]:
    """Flatten stringified JSON question lists/objects produced by nested LLM tool arguments."""
    if isinstance(raw_qs, str):
        parsed = _parse_slides_lenient(raw_qs)
        raw_qs = parsed if isinstance(parsed, list) else ([parsed] if isinstance(parsed, dict) else [])
    if not isinstance(raw_qs, list):
        return []
    expanded: list[Any] = []
    for entry in raw_qs:
        if isinstance(entry, str) and entry.lstrip().startswith(("[", "{")):
            parsed = _parse_slides_lenient(entry)
            if isinstance(parsed, list):
                for sub in parsed:
                    if isinstance(sub, dict) and "questions" in sub and "question" not in sub:
                        expanded.extend(_unwrap_question_items(sub.get("questions")))
                    else:
                        expanded.append(sub)
                continue
            if isinstance(parsed, dict):
                if "questions" in parsed and "question" not in parsed:
                    expanded.extend(_unwrap_question_items(parsed.get("questions")))
                else:
                    expanded.append(parsed)
                continue
        elif (
            isinstance(entry, dict)
            and isinstance(entry.get("question"), str)
            and entry["question"].lstrip().startswith(("[", "{"))
            and not any(
                entry.get(k)
                for k in ("options", "items", "hotspot", "correct_order", "pairs", "accepted_answers")
            )
        ):
            parsed = _parse_slides_lenient(entry["question"])
            if isinstance(parsed, list):
                expanded.extend(parsed)
                continue
            if isinstance(parsed, dict):
                expanded.append(parsed)
                continue
        expanded.append(entry)
    return expanded


def find_incomplete_questions(slides: list[dict[str, Any]]) -> list[str]:
    """Return human-readable validation errors for questions missing required interactive fields."""
    issues: list[str] = []
    for s_idx, slide in enumerate(slides):
        if not isinstance(slide, dict):
            continue
        s_label = slide.get("slide_title") or f"Slide {s_idx + 1}"
        for q_idx, q in enumerate(slide.get("questions") or []):
            if not isinstance(q, dict):
                continue
            q_type = q.get("question_type", "MCQ")
            prefix = f"{s_label} Q{q_idx + 1} ({q_type})"
            if q_type == "MCQ" and len(q.get("options") or []) < 2:
                issues.append(f"{prefix} is missing `options` (need at least 2 choices)")
            elif q_type == "Fill in the blanks" and len(q.get("accepted_answers") or []) < 1:
                issues.append(f"{prefix} is missing `accepted_answers`")
            elif q_type == "Abnormality" and not isinstance(q.get("hotspot"), dict):
                issues.append(f"{prefix} is missing `hotspot` (`image_id`, `x_pct`, `y_pct`)")
            elif q_type == "Jumbling":
                left = q.get("left_items") or []
                right = q.get("correct_order") or []
                if len(right) < 2 or (left and len(left) != len(right)):
                    issues.append(
                        f"{prefix} must provide `pairs: [{{left, right}}, ...]` "
                        "(or equal-length `left_items` and `correct_order` with at least 2 items)"
                    )
            elif q_type == "Rapid" and len(q.get("items") or []) < 1:
                issues.append(f"{prefix} is missing `items`")
    return issues


def normalize_case_payload(
    raw: dict[str, Any],
    valid_file_ids: set[str] | None = None,
    name_to_id: dict[str, str] | None = None,
) -> tuple[dict[str, Any], list[str]]:
    """Validate and normalize a case payload across categories, single thumbnail, and 5 question types."""
    warnings: list[str] = []

    def _map_id(ref: Any) -> str:
        text = str(ref or "").strip()
        if not text:
            return ""
        if name_to_id and text not in (valid_file_ids or set()):
            return name_to_id.get(text.lower()) or name_to_id.get(text.rsplit("/", 1)[-1].lower()) or text
        return text

    raw_slides = raw.get("slides") if "slides" in raw else raw.get("slides_json")
    if isinstance(raw_slides, str):
        parsed = _parse_slides_lenient(raw_slides)
        if parsed is None:
            warnings.append("`slides_json` could not be parsed as JSON.")
            raw_slides = []
        else:
            raw_slides = parsed
    if not isinstance(raw_slides, list):
        raw_slides = []

    slides: list[dict[str, Any]] = []
    for s_idx, item in enumerate(raw_slides):
        if isinstance(item, str) and item.lstrip().startswith("{"):
            parsed_slide = _parse_slides_lenient(item)
            if isinstance(parsed_slide, dict):
                item = parsed_slide
        if not isinstance(item, dict):
            continue
        slide_no = int(item.get("slide_no") or (s_idx + 1))
        slide_title = str(item.get("slide_title") or item.get("title") or f"Slide - {slide_no}")

        img_ids: list[str] = []
        for fid in item.get("image_ids") or item.get("images") or []:
            if fid:
                img_ids.append(_map_id(fid))
        media = item.get("media")
        if isinstance(media, dict):
            for mf in media.get("files") or []:
                if isinstance(mf, dict) and (mf.get("file_id") or mf.get("id") or mf.get("file")):
                    img_ids.append(_map_id(mf.get("file_id") or mf.get("id") or mf.get("file")))
        img_ids = list(dict.fromkeys(img_ids))

        if valid_file_ids is not None:
            unknown_imgs = [fid for fid in img_ids if fid not in valid_file_ids]
            if unknown_imgs:
                warnings.append(f"Unknown attachment ID(s) on {slide_title}: {', '.join(unknown_imgs)}.")
            img_ids = [fid for fid in img_ids if fid in valid_file_ids]

        raw_qs = _unwrap_question_items(item.get("questions") or [])
        questions: list[dict[str, Any]] = []
        for raw_q in raw_qs:
            norm_q = _normalize_question(raw_q, len(questions), valid_file_ids, warnings, name_to_id=name_to_id)
            if norm_q:
                if (
                    norm_q.get("question_type") == "Abnormality"
                    and isinstance(norm_q.get("hotspot"), dict)
                    and not norm_q["hotspot"].get("image_id")
                    and img_ids
                ):
                    fallback_img = norm_q.get("image_id") or img_ids[0]
                    norm_q["image_id"] = fallback_img
                    norm_q["hotspot"]["image_id"] = fallback_img
                questions.append(norm_q)
        if not questions and (item.get("question") or item.get("question_text") or item.get("prompt")):
            norm_q = _normalize_question(item, 0, valid_file_ids, warnings, name_to_id=name_to_id)
            if norm_q:
                questions.append(norm_q)

        slides.append(
            CaseSlide(
                slide_no=slide_no,
                slide_title=slide_title,
                description=str(item.get("description") or item.get("slide_specific_text") or "").strip(),
                image_ids=img_ids,
                questions=[CaseQuestion(**q) for q in questions],
            ).model_dump()
        )

    raw_thumb = raw.get("thumbnail_id") or raw.get("thumbnail")
    if isinstance(raw_thumb, list):
        if len(raw_thumb) > 1:
            warnings.append("Only one thumbnail image is allowed; kept the first image.")
        thumb_id = _map_id(raw_thumb[0]) if raw_thumb else ""
    else:
        thumb_id = _map_id(raw_thumb)
    if valid_file_ids is not None and thumb_id and thumb_id not in valid_file_ids:
        warnings.append(f"Unknown thumbnail attachment ID `{thumb_id}`.")
        thumb_id = ""

    category, cat_warn = normalize_category(raw.get("category") or raw.get("case_category"))
    if cat_warn:
        warnings.append(cat_warn)

    raw_price = (
        raw["price"]
        if "price" in raw
        else (raw["price_usd"] if "price_usd" in raw else raw.get("price_dollars"))
    )
    price_val, price_warn = _normalize_price(raw_price)
    if price_warn:
        warnings.append(price_warn)

    raw_desc = " ".join(
        str(raw.get("case_description") or raw.get("clinical_history") or "").split()
    )
    if len(raw_desc) > MAX_CASE_DESCRIPTION_CHARS:
        raw_desc = raw_desc[:MAX_CASE_DESCRIPTION_CHARS].rstrip()
        warnings.append(f"Case description exceeded {MAX_CASE_DESCRIPTION_CHARS} characters and was truncated.")

    payload = CasePayload(
        case_key=str(raw.get("case_key") or f"case-{uuid.uuid4().hex[:8]}"),
        case_name=str(raw.get("case_name") or "Untitled Case").strip(),
        category=category,
        price=price_val,
        thumbnail_id=thumb_id,
        case_description=raw_desc,
        slides=[CaseSlide(**s) for s in slides],
    )
    return payload.model_dump(), warnings


def to_case_json(normalized: dict[str, Any], storage: Storage | None = None) -> dict[str, Any]:
    """Convert normalized case data into the canonical case.json export format."""
    def _filename_for(file_id: str) -> str:
        if not storage or not file_id:
            return file_id
        rec = storage.get_file(file_id)
        return rec["filename"] if rec else file_id

    out_slides: list[dict[str, Any]] = []
    for idx, slide in enumerate(normalized.get("slides") or []):
        img_ids = [str(fid) for fid in slide.get("image_ids") or []]
        media_files = [
            {"file_id": fid, "file": _filename_for(fid), "kind": "image"} for fid in img_ids
        ]
        qs = slide.get("questions") or []
        out_slides.append(
            {
                "slide_no": slide.get("slide_no") or (idx + 1),
                "slide_title": slide.get("slide_title") or f"Slide - {idx + 1}",
                "description": slide.get("description") or "",
                "question_count": len(qs),
                "questions": qs,
                "media": {"type": "image", "display": "separate", "files": media_files},
            }
        )

    thumb_id = str(normalized.get("thumbnail_id") or "")
    return {
        "case_key": normalized.get("case_key") or f"case-{uuid.uuid4().hex[:8]}",
        "case_name": normalized.get("case_name") or "Untitled Case",
        "category": normalized.get("category") or "Bundle",
        "price_usd": normalized.get("price") or "",
        "thumbnail_id": thumb_id,
        "thumbnail": _filename_for(thumb_id) if thumb_id else "",
        "clinical_history": normalized.get("case_description") or "",
        "slides": out_slides,
    }
