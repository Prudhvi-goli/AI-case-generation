"""Gemini SDK client with dynamic models, bounded retries, model fallback, and tool loop."""

from __future__ import annotations

import json
import random
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from google import genai
from google.genai import errors, types

from agent.intent_router import IntentDecision, build_system_instruction
from core.config import DEFAULT_MODELS

MAX_INLINE_BYTES = 18 * 1024 * 1024
FALLBACK_LADDER = [
    "gemini-3.5-flash",
    "gemini-3.6-flash",
    "gemini-3.8-flash",
    "gemini-3.5-flash-lite",
    "gemini-3.7-flash",
    "gemini-4-hydrogen",
]
EXCLUDED_MODEL_MARKERS = ("embedding", "image", "nano-banana", "omni")


@dataclass(frozen=True)
class ResiliencePolicy:
    """Bounded retry, fallback, and wall-clock timeout settings per user turn."""

    max_retries_per_model: int = 1
    max_fallback_models: int = 3
    base_delay_sec: float = 1.0
    max_delay_sec: float = 4.0
    request_timeout_ms: int = 25_000
    max_turn_seconds: float = 90.0
    max_tool_steps: int = 6


@dataclass
class AgentTurnResult:
    """Structured output returned from one Gemini chat or agent turn."""

    reply_text: str
    model_used: str = ""
    fallback_events: list[str] = field(default_factory=list)
    tool_trace: list[dict[str, Any]] = field(default_factory=list)
    staged_draft: dict[str, Any] | None = None
    committed_result: dict[str, Any] | None = None
    exported_file: dict[str, Any] | None = None
    stopped_early: bool = False


def _create_client(api_key: str, timeout_ms: int = 20_000) -> genai.Client:
    http_opts = types.HttpOptions(
        timeout=timeout_ms,
        retry_options=types.HttpRetryOptions(attempts=1),
    )
    return genai.Client(api_key=api_key, http_options=http_opts)


def list_available_models(api_key: str) -> list[str]:
    """List text/multimodal Gemini models supporting generateContent, with fallback."""
    if not api_key:
        return list(DEFAULT_MODELS)
    try:
        client = _create_client(api_key, timeout_ms=10_000)
        names: list[str] = []
        for model in client.models.list():
            actions = getattr(model, "supported_actions", None) or []
            if "generateContent" not in actions:
                continue
            short = getattr(model, "name", "").removeprefix("models/")
            lower = short.lower()
            if "gemini" in lower and not any(m in lower for m in EXCLUDED_MODEL_MARKERS):
                names.append(short)
        if not names:
            return list(DEFAULT_MODELS)
        priority = [m for m in DEFAULT_MODELS + FALLBACK_LADDER if m in names]
        seen = set(priority)
        rest = sorted(m for m in names if m not in seen)
        return list(dict.fromkeys(priority)) + rest
    except Exception:
        return list(DEFAULT_MODELS)


def generate_thread_title(
    api_key: str,
    user_prompt: str,
    reply_text: str = "",
    attachments: list[dict[str, Any]] | None = None,
    model_name: str = "gemini-3.5-flash-lite",
    client_factory: Callable[[str, int], Any] | None = None,
) -> str:
    """Generate a concise 3-6 word thread title using Gemini with safe fallback."""
    fallback = (user_prompt.strip() or "New Chat")[:45]
    if not api_key or api_key == "test-key":
        return fallback
    files_note = ", ".join(str(a.get("filename", "")) for a in (attachments or []) if a.get("filename"))
    prompt = (
        "Generate a concise 3 to 6 word title for this chat thread. "
        "Return ONLY the plain title text with no quotes, emojis, or trailing punctuation.\n"
        f"User message: {user_prompt[:300]}\n"
        + (f"Files: {files_note}\n" if files_note else "")
        + (f"Assistant summary: {reply_text[:200]}" if reply_text else "")
    )
    try:
        client = (client_factory or _create_client)(api_key, 8_000)
        resp = client.models.generate_content(
            model=model_name,
            contents=prompt,
            config=types.GenerateContentConfig(temperature=0.2, max_output_tokens=24),
        )
        cleaned = re.sub(r'^["\'\s]+|["\'\s.:;!?]+$', "", (resp.text or "").strip())
        return cleaned[:60] if cleaned else fallback
    except Exception:
        return fallback


def build_model_chain(
    primary_model: str,
    available_models: list[str] | None = None,
    max_fallbacks: int = 3,
) -> list[str]:
    """Build an ordered, bounded list of models starting with primary_model."""
    pool = set(available_models) if available_models else None
    chain = [primary_model]
    for candidate in FALLBACK_LADDER:
        if candidate in chain:
            continue
        if pool is not None and candidate not in pool:
            continue
        chain.append(candidate)
        if len(chain) >= 1 + max(0, max_fallbacks):
            break
    return chain


def classify_api_error(exc: Exception) -> tuple[str, bool, bool]:
    """Classify an error into (category, retry_same_model, allow_fallback)."""
    mro_names = " ".join(cls.__name__.lower() for cls in type(exc).__mro__)
    if isinstance(exc, (TimeoutError, ConnectionError)) or any(
        k in mro_names for k in ("timeout", "transport", "connecterror", "protocol")
    ):
        return ("transient_network", True, True)

    code = getattr(exc, "code", None)
    msg = str(exc).lower()

    if code in (401, 403):
        return ("auth_error", False, False)
    if code == 400:
        if "tool" in msg or "function" in msg:
            return ("unsupported_feature", False, True)
        return ("bad_request", False, False)
    if code == 404:
        return ("model_unavailable", False, True)
    if code == 429 or "resource_exhausted" in msg or "rate limit" in msg:
        if "limit: 0" in msg or "daily" in msg or "quota exceeded" in msg:
            return ("quota_exhausted", False, True)
        return ("rate_limit", True, True)
    if (
        code in (408, 500, 502, 503, 504, 529)
        or "unavailable" in msg
        or "timeout" in msg
        or "timed out" in msg
    ):
        return ("server_transient", True, True)
    if isinstance(exc, errors.APIError):
        return ("api_error", False, False)
    return ("unexpected_error", False, False)


def _file_to_parts(file_record: dict[str, Any], remaining_media_budget: int) -> tuple[list[types.Part], int]:
    """Convert an uploaded file record into Gemini parts within payload budget."""
    category = file_record["category"]
    filename = file_record["filename"]
    file_id = file_record["id"]
    path = Path(file_record["path"])

    parts: list[types.Part] = [
        types.Part.from_text(text=f"[Attachment id={file_id} name={filename} type={category}]")
    ]
    used = 0

    if category in ("image", "pdf") and path.exists():
        try:
            raw = path.read_bytes()
        except OSError:
            raw = b""
        if raw and len(raw) <= remaining_media_budget:
            parts.append(types.Part.from_bytes(data=raw, mime_type=file_record["mime_type"]))
            used = len(raw)
        if file_record.get("preview_text"):
            parts.append(types.Part.from_text(text=file_record["preview_text"][:4000]))
        return parts, used

    if file_record.get("preview_text"):
        char_cap = 20000 if category == "pptx" else 14000
        parts.append(types.Part.from_text(text=file_record["preview_text"][:char_cap]))
    return parts, used


def _build_contents(
    history: list[dict[str, Any]],
    user_prompt: str,
    attached_files: list[dict[str, Any]],
) -> list[types.Content]:
    contents: list[types.Content] = []
    for msg in history[-12:]:
        role = "model" if msg["role"] == "assistant" else "user"
        text = msg.get("content", "").strip()
        if text:
            contents.append(types.Content(role=role, parts=[types.Part.from_text(text=text)]))

    current_parts: list[types.Part] = []
    budget = MAX_INLINE_BYTES
    for file_rec in attached_files:
        file_parts, used = _file_to_parts(file_rec, budget)
        budget = max(0, budget - used)
        current_parts.extend(file_parts)

    current_parts.append(types.Part.from_text(text=user_prompt))
    contents.append(types.Content(role="user", parts=current_parts))
    return contents


def _build_tools(tool_declarations: list[dict[str, Any]]) -> list[types.Tool]:
    declarations = [
        types.FunctionDeclaration(
            name=spec["name"],
            description=spec["description"],
            parameters_json_schema=spec["parameters"],
        )
        for spec in tool_declarations
    ]
    return [types.Tool(function_declarations=declarations)] if declarations else []


def _generate_with_resilience(
    client: genai.Client,
    model_chain: list[str],
    contents: list[types.Content],
    config: types.GenerateContentConfig,
    policy: ResiliencePolicy,
    deadline: float,
    sleep_fn: Callable[[float], None],
) -> tuple[Any, str, list[str]]:
    """Invoke generate_content with bounded retries and situation-based model fallback."""
    events: list[str] = []
    last_error: Exception | None = None

    for idx, model_name in enumerate(model_chain):
        attempts_left = 1 + max(0, policy.max_retries_per_model)
        for attempt in range(attempts_left):
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError(
                    f"Stopped after {policy.max_turn_seconds:.0f}s time budget to avoid infinite wait."
                )
            try:
                response = client.models.generate_content(
                    model=model_name, contents=contents, config=config
                )
                return response, model_name, events
            except Exception as exc:
                last_error = exc
                category, retry_same, allow_fallback = classify_api_error(exc)

                if not retry_same and not allow_fallback:
                    raise

                can_retry_same = retry_same and (attempt + 1 < attempts_left)
                if can_retry_same:
                    raw_delay = policy.base_delay_sec * (2**attempt) + random.uniform(0.0, 0.35)
                    delay = min(raw_delay, policy.max_delay_sec, max(0.0, remaining - 0.5))
                    events.append(f"{model_name} hit {category}; retrying in {delay:.1f}s")
                    if delay > 0:
                        sleep_fn(delay)
                    continue

                if allow_fallback and idx + 1 < len(model_chain):
                    next_model = model_chain[idx + 1]
                    events.append(f"{model_name} hit {category}; falling back to {next_model}")
                    break

                raise

    if last_error:
        raise last_error
    raise RuntimeError("No Gemini models available for generation.")


def run_agent_turn(
    api_key: str,
    model_name: str,
    user_prompt: str,
    history: list[dict[str, Any]],
    attached_files: list[dict[str, Any]],
    intent: IntentDecision,
    targets_summary: list[dict[str, Any]],
    tool_declarations: list[dict[str, Any]],
    tool_executor: Callable[[str, dict[str, Any]], dict[str, Any]],
    active_draft: dict[str, Any] | None = None,
    available_models: list[str] | None = None,
    policy: ResiliencePolicy | None = None,
    client_factory: Callable[[str, int], Any] | None = None,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> AgentTurnResult:
    """Execute one Gemini turn with bounded retries, model fallback, and manual tool control."""
    if not api_key:
        raise ValueError("Missing Gemini API key. Add GEMINI_API_KEY in `.env` or the sidebar.")

    cfg = policy or ResiliencePolicy()
    client = (client_factory or _create_client)(api_key, cfg.request_timeout_ms)
    system_instruction = build_system_instruction(intent, targets_summary, active_draft)
    contents = _build_contents(history, intent.cleaned_prompt, attached_files)
    tools = _build_tools(tool_declarations) if intent.mode != "chat" else []

    def _make_gen_config(fc_mode: str, allowed_names: tuple[str, ...] = ()) -> types.GenerateContentConfig:
        fc_kwargs: dict[str, Any] = {"mode": fc_mode}
        if allowed_names and fc_mode == "ANY":
            fc_kwargs["allowed_function_names"] = list(allowed_names)
        return types.GenerateContentConfig(
            system_instruction=system_instruction,
            temperature=0.1 if tools else 0.2,
            tools=tools or None,
            automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
            tool_config=types.ToolConfig(function_calling_config=types.FunctionCallingConfig(**fc_kwargs))
            if tools
            else None,
        )

    model_chain = build_model_chain(model_name, available_models, cfg.max_fallback_models)
    deadline = time.monotonic() + cfg.max_turn_seconds
    result = AgentTurnResult(reply_text="", model_used=model_name)
    last_call_sig: str | None = None

    try:
        for step_idx in range(cfg.max_tool_steps):
            step_mode = "ANY" if (step_idx == 0 and intent.forced_tool_names and tools) else intent.function_calling_mode
            gen_config = _make_gen_config(step_mode, intent.forced_tool_names if step_idx == 0 else ())
            response, active_model, events = _generate_with_resilience(
                client, model_chain, contents, gen_config, cfg, deadline, sleep_fn
            )
            result.model_used = active_model
            result.fallback_events.extend(events)

            if active_model in model_chain:
                model_chain = model_chain[model_chain.index(active_model) :]

            candidate = response.candidates[0] if response.candidates else None
            if candidate and candidate.content:
                contents.append(candidate.content)

            calls = response.function_calls or []
            if not calls:
                result.reply_text = (response.text or "").strip() or "Done."
                return result

            call_sig = json.dumps(
                [{"n": c.name, "a": dict(c.args or {})} for c in calls],
                sort_keys=True,
                default=str,
            )
            if call_sig == last_call_sig:
                result.stopped_early = True
                result.reply_text = (
                    "Paused after repeating the same step. Click **Preview** to inspect the current case, "
                    "or clarify what you would like to update."
                )
                return result
            last_call_sig = call_sig

            response_parts: list[types.Part] = []
            for call in calls:
                args = dict(call.args or {})
                output = tool_executor(call.name, args)
                result.tool_trace.append({"tool": call.name, "args": args, "result": output})

                if call.name in ("stage_action_draft", "stage_case_builder", "update_case_slide") and output.get("ok"):
                    result.staged_draft = output.get("draft")
                elif call.name in ("commit_staged_action", "run_excel_batch") and output.get("ok"):
                    result.committed_result = output
                elif call.name in ("export_document", "fill_uploaded_template") and output.get("ok"):
                    result.exported_file = output

                response_parts.append(
                    types.Part.from_function_response(name=call.name, response={"result": output})
                )
            contents.append(types.Content(role="user", parts=response_parts))

        result.stopped_early = True
        result.reply_text = (
            "Reached the step limit for this turn. Click **Preview** to review what has been prepared so far, "
            "or ask for a specific change."
        )
        return result
    except TimeoutError as exc:
        result.stopped_early = True
        if result.committed_result:
            result.reply_text = (
                f"Completed action before time budget expired (`{result.committed_result.get('target_id', 'target')}`). "
                "Check the right pane to inspect the updated records."
            )
        elif result.staged_draft:
            missing = [m for m in (result.staged_draft.get("missing_fields") or []) if m != "price"]
            miss_txt = f" Please confirm: {', '.join(missing)}." if missing else ""
            result.reply_text = (
                f"Prepared the case preview.{miss_txt} "
                "Click **Preview** below the chat to review and **Upload**."
            )
        else:
            result.reply_text = f"⏱️ {exc}"
        return result
    except Exception as exc:
        category, _, _ = classify_api_error(exc)
        result.stopped_early = True
        if category == "auth_error":
            result.reply_text = "🔑 Gemini authentication failed (401/403). Check your `GEMINI_API_KEY`."
        elif category in ("rate_limit", "quota_exhausted"):
            result.reply_text = (
                "⚠️ Gemini rate limit / quota exhausted across fallback models. "
                "Please wait briefly or switch to a lighter model (`gemini-3.5-flash-lite`)."
            )
        else:
            result.reply_text = f"⚠️ Gemini request stopped ({category}): {exc}"
        return result
