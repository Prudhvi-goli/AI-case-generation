"""Unit tests for agent.intent_router and agent.gemini_service."""

from __future__ import annotations

import unittest
from types import SimpleNamespace

import httpx2
from google.genai import errors

from agent.gemini_service import (
    ResiliencePolicy,
    build_model_chain,
    classify_api_error,
    generate_thread_title,
    run_agent_turn,
)
from agent.intent_router import build_system_instruction, parse_user_intent


class _FakeModels:
    def __init__(self, handler) -> None:
        self._handler = handler

    def generate_content(self, model: str, contents, config):
        return self._handler(model, contents, config)


class _FakeClient:
    def __init__(self, handler) -> None:
        self.models = _FakeModels(handler)


def _api_error(code: int, message: str) -> errors.APIError:
    return errors.APIError(code, {"error": {"message": message, "status": message}})


class TestIntentRouter(unittest.TestCase):
    """Verify UI mode resolution, slash triggers, and system instruction generation."""

    def test_chat_vs_smart_vs_slash_modes(self) -> None:
        chat = parse_user_intent("summarize this pdf", ui_mode="chat")
        self.assertEqual(chat.function_calling_mode, "NONE")
        self.assertFalse(chat.allow_auto_commit)

        smart = parse_user_intent("what is the total amount?", ui_mode="smart")
        self.assertEqual(smart.function_calling_mode, "AUTO")
        self.assertFalse(smart.allow_auto_commit)

        slash_fill = parse_user_intent("/fill vendor form from invoice", ui_mode="smart")
        self.assertEqual(slash_fill.forced_target, "onboarding_form")
        self.assertTrue(slash_fill.allow_auto_commit)
        self.assertEqual(slash_fill.cleaned_prompt, "vendor form from invoice")

        slash_chat = parse_user_intent("/chat /fill explain", ui_mode="auto")
        self.assertEqual(slash_chat.function_calling_mode, "NONE")

    def test_system_instruction_includes_active_draft(self) -> None:
        intent = parse_user_intent("Tax ID is 99-123", ui_mode="smart")
        instr = build_system_instruction(
            intent,
            [{"target_id": "onboarding_form", "name": "Onboarding", "description": "Form"}],
            active_draft={"target_id": "onboarding_form", "missing_fields": ["tax_id"]},
        )
        self.assertIn("stage_action_draft", instr)
        self.assertIn("tax_id", instr)


class TestGeminiResilience(unittest.TestCase):
    """Verify rate-limit classification, bounded retries, fallback, and hard stops."""

    def test_error_classification(self) -> None:
        self.assertEqual(classify_api_error(_api_error(401, "Invalid API key")), ("auth_error", False, False))
        self.assertEqual(classify_api_error(_api_error(404, "Not found")), ("model_unavailable", False, True))
        self.assertEqual(classify_api_error(_api_error(429, "Rate limit exceeded")), ("rate_limit", True, True))
        self.assertEqual(
            classify_api_error(_api_error(429, "Quota exceeded limit: 0")),
            ("quota_exhausted", False, True),
        )
        self.assertEqual(classify_api_error(_api_error(503, "Unavailable")), ("server_transient", True, True))
        self.assertEqual(
            classify_api_error(httpx2.ReadTimeout("The read operation timed out")),
            ("transient_network", True, True),
        )

    def test_read_timeout_retries_then_falls_back(self) -> None:
        calls: list[str] = []

        def handler(model, contents, config):
            calls.append(model)
            if model == "gemini-3.5-flash":
                raise httpx2.ReadTimeout("The read operation timed out")
            return SimpleNamespace(candidates=[], function_calls=[], text="Recovered after timeout")

        result = run_agent_turn(
            api_key="test-key",
            model_name="gemini-3.5-flash",
            user_prompt="Hello",
            history=[],
            attached_files=[],
            intent=parse_user_intent("Hello", "chat"),
            targets_summary=[],
            tool_declarations=[],
            tool_executor=lambda n, a: {},
            available_models=["gemini-3.5-flash", "gemini-3.5-flash-lite"],
            policy=ResiliencePolicy(max_retries_per_model=1, max_fallback_models=2, base_delay_sec=0.01),
            client_factory=lambda k, t: _FakeClient(handler),
            sleep_fn=lambda _: None,
        )
        self.assertFalse(result.stopped_early)
        self.assertEqual(result.model_used, "gemini-3.5-flash-lite")
        self.assertEqual(calls, ["gemini-3.5-flash", "gemini-3.5-flash", "gemini-3.5-flash-lite"])

    def test_build_model_chain_is_bounded(self) -> None:
        chain = build_model_chain("gemini-2.5-pro", max_fallbacks=2)
        self.assertEqual(len(chain), 3)
        self.assertEqual(chain[0], "gemini-2.5-pro")
        self.assertEqual(len(set(chain)), 3)

    def test_rate_limit_retries_then_falls_back(self) -> None:
        calls: list[str] = []
        sleeps: list[float] = []

        def handler(model, contents, config):
            calls.append(model)
            if model == "gemini-2.5-pro":
                raise _api_error(429, "RESOURCE_EXHAUSTED rate limit")
            return SimpleNamespace(candidates=[], function_calls=[], text="Recovered on flash")

        result = run_agent_turn(
            api_key="test-key",
            model_name="gemini-2.5-pro",
            user_prompt="Hello",
            history=[],
            attached_files=[],
            intent=parse_user_intent("Hello", "chat"),
            targets_summary=[],
            tool_declarations=[],
            tool_executor=lambda n, a: {},
            available_models=["gemini-3.5-flash", "gemini-3.5-flash-lite"],
            policy=ResiliencePolicy(max_retries_per_model=1, max_fallback_models=2, base_delay_sec=0.01),
            client_factory=lambda k, t: _FakeClient(handler),
            sleep_fn=sleeps.append,
        )
        self.assertFalse(result.stopped_early)
        self.assertEqual(result.model_used, "gemini-3.5-flash")
        self.assertEqual(result.reply_text, "Recovered on flash")
        self.assertEqual(calls, ["gemini-2.5-pro", "gemini-2.5-pro", "gemini-3.5-flash"])
        self.assertEqual(len(sleeps), 1)

    def test_timeout_budget_stops_retries(self) -> None:
        calls: list[str] = []

        def handler(model, contents, config):
            calls.append(model)
            raise _api_error(429, "Rate limit")

        result = run_agent_turn(
            api_key="test-key",
            model_name="gemini-3.5-flash",
            user_prompt="Hello",
            history=[],
            attached_files=[],
            intent=parse_user_intent("Hello", "chat"),
            targets_summary=[],
            tool_declarations=[],
            tool_executor=lambda n, a: {},
            policy=ResiliencePolicy(max_turn_seconds=0.0),
            client_factory=lambda k, t: _FakeClient(handler),
        )
        self.assertTrue(result.stopped_early)
        self.assertEqual(calls, [])
        self.assertIn("time budget", result.reply_text)

    def test_auth_error_fails_fast_without_retry(self) -> None:
        calls: list[str] = []

        def handler(model, contents, config):
            calls.append(model)
            raise _api_error(403, "API key invalid")

        result = run_agent_turn(
            api_key="bad-key",
            model_name="gemini-2.5-flash",
            user_prompt="Hello",
            history=[],
            attached_files=[],
            intent=parse_user_intent("Hello", "chat"),
            targets_summary=[],
            tool_declarations=[],
            tool_executor=lambda n, a: {},
            client_factory=lambda k, t: _FakeClient(handler),
            sleep_fn=lambda _: None,
        )
        self.assertTrue(result.stopped_early)
        self.assertEqual(len(calls), 1)
        self.assertIn("401/403", result.reply_text)

    def test_duplicate_tool_call_stops_loop_early(self) -> None:
        loop_calls = 0

        def handler(model, contents, config):
            nonlocal loop_calls
            loop_calls += 1
            fc = SimpleNamespace(name="list_targets", args={})
            return SimpleNamespace(candidates=[], function_calls=[fc], text="")

        result = run_agent_turn(
            api_key="test-key",
            model_name="gemini-2.5-flash",
            user_prompt="Fill form",
            history=[],
            attached_files=[],
            intent=parse_user_intent("Fill form", "smart"),
            targets_summary=[{"target_id": "onboarding_form", "name": "Form", "description": "Intake"}],
            tool_declarations=[{"name": "list_targets", "description": "List", "parameters": {"type": "object", "properties": {}}}],
            tool_executor=lambda n, a: {"ok": True},
            policy=ResiliencePolicy(max_tool_steps=6),
            client_factory=lambda k, t: _FakeClient(handler),
        )
        self.assertTrue(result.stopped_early)
        self.assertEqual(loop_calls, 2)
        self.assertIn("Paused after repeating the same step", result.reply_text)
        self.assertNotIn("Action Workbench", result.reply_text)

    def test_manual_tool_execution_stages_draft(self) -> None:
        step = 0

        def handler(model, contents, config):
            nonlocal step
            step += 1
            if step == 1:
                fc = SimpleNamespace(
                    name="stage_action_draft",
                    args={"target_id": "onboarding_form", "fields": {"company_name": "Acme"}},
                )
                return SimpleNamespace(candidates=[], function_calls=[fc], text="")
            return SimpleNamespace(candidates=[], function_calls=[], text="Staged Acme in Workbench.")

        result = run_agent_turn(
            api_key="test-key",
            model_name="gemini-2.5-flash",
            user_prompt="Fill form for Acme",
            history=[],
            attached_files=[],
            intent=parse_user_intent("Fill form for Acme", "smart"),
            targets_summary=[{"target_id": "onboarding_form", "name": "Form", "description": "Intake"}],
            tool_declarations=[
                {
                    "name": "stage_action_draft",
                    "description": "Stage draft",
                    "parameters": {"type": "object", "properties": {"target_id": {"type": "string"}}},
                }
            ],
            tool_executor=lambda n, a: {"ok": True, "draft": a},
            client_factory=lambda k, t: _FakeClient(handler),
        )
        self.assertFalse(result.stopped_early)
        self.assertEqual(result.staged_draft["target_id"], "onboarding_form")
        self.assertEqual(result.reply_text, "Staged Acme in Workbench.")

    def test_generate_thread_title_cleans_ai_output_and_falls_back(self) -> None:
        title = generate_thread_title(
            api_key="real-key",
            user_prompt="Read attached invoice and fill vendor onboarding",
            reply_text="Staged NovaCloud Systems.",
            client_factory=lambda k, t: _FakeClient(
                lambda m, c, cfg: SimpleNamespace(text='"NovaCloud Vendor Onboarding."')
            ),
        )
        self.assertEqual(title, "NovaCloud Vendor Onboarding")

        fallback = generate_thread_title(
            api_key="real-key",
            user_prompt="Summarize invoice",
            client_factory=lambda k, t: _FakeClient(lambda m, c, cfg: (_ for _ in ()).throw(RuntimeError("net"))),
        )
        self.assertEqual(fallback, "Summarize invoice")


if __name__ == "__main__":
    unittest.main()
