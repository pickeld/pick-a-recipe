"""Tests for the LLM resilience layer (llm_resilience.py).

Run with: python -m unittest discover -s tests
These cover the pure logic - error classification, candidate ordering, and the
fallback control flow - without needing the provider SDKs or network.
"""

import os
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from llm_resilience import (  # noqa: E402
    FALLBACK_MODELS,
    ModelUnavailableError,
    call_with_model_fallback,
    candidate_models,
    is_billing_error,
    is_model_unavailable_error,
    is_transient_error,
)


class _FakeStatusError(Exception):
    def __init__(self, message, status_code=None):
        super().__init__(message)
        self.status_code = status_code


class IsModelUnavailableErrorTests(unittest.TestCase):
    def test_404_status_code(self):
        self.assertTrue(is_model_unavailable_error(_FakeStatusError("boom", 404)))

    def test_404_in_message(self):
        self.assertTrue(is_model_unavailable_error(
            Exception("404 NOT_FOUND: model models/gemini-2.0-flash is no longer available")))

    def test_deprecated_marker(self):
        self.assertTrue(is_model_unavailable_error(Exception("This model is deprecated")))

    def test_model_not_found_marker(self):
        self.assertTrue(is_model_unavailable_error(Exception("model_not_found")))

    def test_unrelated_error_is_not_model_unavailable(self):
        self.assertFalse(is_model_unavailable_error(Exception("connection reset by peer")))

    def test_auth_error_is_not_model_unavailable(self):
        self.assertFalse(is_model_unavailable_error(_FakeStatusError("invalid api key", 401)))


class CandidateModelsTests(unittest.TestCase):
    def test_configured_model_is_first(self):
        cands = candidate_models("gemini", "gemini-2.5-flash")
        self.assertEqual(cands[0], "gemini-2.5-flash")

    def test_custom_model_prepended_to_fallbacks(self):
        cands = candidate_models("openai", "gpt-custom")
        self.assertEqual(cands[0], "gpt-custom")
        self.assertIn("gpt-4o-mini", cands)

    def test_no_duplicates(self):
        cands = candidate_models("gemini", "gemini-2.5-flash")
        self.assertEqual(len(cands), len(set(cands)))

    def test_unknown_provider_returns_just_configured(self):
        self.assertEqual(candidate_models("mystery", "m1"), ["m1"])


class CallWithModelFallbackTests(unittest.TestCase):
    def test_first_model_succeeds(self):
        calls = []

        def call(model):
            calls.append(model)
            return f"ok:{model}"

        result, used = call_with_model_fallback(
            "openai", "gpt-5-mini-2025-08-07", call, persist=False)
        self.assertEqual(result, "ok:gpt-5-mini-2025-08-07")
        self.assertEqual(used, "gpt-5-mini-2025-08-07")
        self.assertEqual(calls, ["gpt-5-mini-2025-08-07"])

    def test_falls_over_to_next_model_on_404(self):
        attempted = []

        def call(model):
            attempted.append(model)
            if model == "gemini-2.0-flash":
                raise Exception("404 model models/gemini-2.0-flash is no longer available")
            return "recovered"

        result, used = call_with_model_fallback(
            "gemini", "gemini-2.0-flash", call, persist=False)
        self.assertEqual(result, "recovered")
        self.assertEqual(used, "gemini-3.6-flash")
        self.assertEqual(attempted[:2], ["gemini-2.0-flash", "gemini-3.6-flash"])

    def test_a_new_gemini_project_does_not_die_on_retired_2_5_models(self):
        """Issue #54: 2.5 Flash 404s, and the old chain stopped on Flash-Lite."""
        gone = (
            "404 NOT_FOUND. This model models/gemini-2.5-flash is no longer "
            "available to new users. Please update your code to use a newer model"
        )
        self.assertTrue(is_model_unavailable_error(Exception(gone)))
        attempted = []

        def call(model):
            attempted.append(model)
            if "2.5" in model or "2.0" in model:
                raise Exception(gone.replace("gemini-2.5-flash", model))
            return "recipe"

        result, used = call_with_model_fallback(
            "gemini", "gemini-2.5-flash", call, persist=False)
        self.assertEqual(result, "recipe")
        self.assertEqual(used, "gemini-3.6-flash")
        self.assertEqual(attempted[:2], ["gemini-2.5-flash", "gemini-3.6-flash"])
        self.assertNotIn("gemini-2.5-pro", attempted)
        self.assertNotIn("gemini-2.5-flash-lite", attempted)

    def test_defaults_point_new_users_at_a_current_gemini_model(self):
        from ai_providers import API_TYPES
        from config import DEFAULT_CONFIG

        self.assertEqual(DEFAULT_CONFIG["gemini_model"], "gemini-3.6-flash")
        self.assertEqual(API_TYPES["gemini"]["example_model"], "gemini-3.6-flash")
        self.assertNotIn("gemini-2.5-flash-lite", FALLBACK_MODELS["gemini"])
        self.assertEqual(FALLBACK_MODELS["gemini"][0], "gemini-3.6-flash")

    def test_non_model_error_is_reraised_immediately(self):
        attempted = []

        def call(model):
            attempted.append(model)
            raise ValueError("bad content")

        with self.assertRaises(ValueError):
            call_with_model_fallback("openai", "gpt-4o-mini", call, persist=False)
        # Should not have churned through fallbacks for a real error.
        self.assertEqual(attempted, ["gpt-4o-mini"])

    def test_all_models_unavailable_raises_actionable_error(self):
        def call(model):
            raise Exception("404 not found")

        with self.assertRaises(ModelUnavailableError) as ctx:
            call_with_model_fallback("openai", "gpt-dead", call, persist=False)
        msg = str(ctx.exception)
        self.assertIn("openai", msg)
        self.assertIn("Settings", msg)


class BillingErrorTests(unittest.TestCase):
    GEMINI_DEPLETED = (
        "402 RESOURCE_EXHAUSTED. {'error': {'code': 402, 'message': 'Your prepayment "
        "credits are depleted. Please go to AI Studio at https://ai.studio/projects to "
        "manage your project and billing.', 'status': 'RESOURCE_EXHAUSTED'}}"
    )

    def test_depleted_credits_are_billing_not_transient(self):
        for exc in (
            Exception(self.GEMINI_DEPLETED),
            _FakeStatusError("Payment Required", 402),
            _FakeStatusError("You exceeded your current quota. insufficient_quota", 429),
            Exception("Your credit balance is too low to access the Anthropic API"),
        ):
            self.assertTrue(is_billing_error(exc), exc)
            self.assertFalse(is_transient_error(exc), exc)

    def test_per_minute_quota_is_still_transient(self):
        exc = Exception(
            "429 RESOURCE_EXHAUSTED. You exceeded your current quota, please check "
            "your plan and billing details.")
        self.assertFalse(is_billing_error(exc))
        self.assertTrue(is_transient_error(exc))

    def test_depleted_credits_fail_fast_without_retries_or_fallbacks(self):
        attempted = []

        def call(model):
            attempted.append(model)
            raise Exception(self.GEMINI_DEPLETED)

        with patch("llm_resilience.time.sleep") as sleep, self.assertRaises(Exception) as ctx:
            call_with_model_fallback("gemini", "gemini-2.5-flash", call, persist=False)
        self.assertIn("credits are depleted", str(ctx.exception))
        self.assertEqual(attempted, ["gemini-2.5-flash"])
        sleep.assert_not_called()


class ProviderErrorTextStaysOutOfLogsTests(unittest.TestCase):
    """A provider's error text can echo the request, credential included: only type and status are kept."""

    SECRET = "sk-live-DUMMYCREDENTIAL123"

    def _make(self, status, name):
        exc = type(name, (_FakeStatusError,), {})(f"Error {status}: bad key {self.SECRET}", status)
        return exc

    def _run(self, error, *, models=("m1",), fallbacks=None):
        def call(model):
            raise error

        with patch("llm_resilience.time.sleep"), patch.dict(FALLBACK_MODELS, {"openai": list(fallbacks or [])}):
            with self.assertLogs("llm_resilience", level="DEBUG") as logs:
                with self.assertRaises(Exception) as raised:
                    call_with_model_fallback("openai", models[0], call)
        return "\n".join(logs.output), raised.exception

    def test_retry_and_fallback_paths_log_type_and_status_only(self):
        output, raised = self._run(self._make(429, "RateLimitError"), fallbacks=["m2"])
        self.assertNotIn(self.SECRET, output)
        self.assertNotIn(self.SECRET, str(raised))
        self.assertIn("RateLimitError", output)
        self.assertIn("429", output)

    def test_the_deadline_error_carries_no_provider_text(self):
        import time as _time

        def call(model):
            raise self._make(503, "ServiceUnavailableError")

        with patch("llm_resilience.time.sleep"):
            with self.assertRaises(Exception) as raised:
                call_with_model_fallback("openai", "m1", call, deadline=_time.monotonic() + 1)
        self.assertNotIn(self.SECRET, str(raised.exception))

    def test_model_unavailable_path_logs_type_and_status_only(self):
        output, raised = self._run(self._make(404, "NotFoundError"), fallbacks=["m2"])
        self.assertNotIn(self.SECRET, output)
        self.assertNotIn(self.SECRET, str(raised))
        self.assertIn("NotFoundError", output)
        self.assertIn("404", output)
        self.assertIsInstance(raised, ModelUnavailableError)

    def test_a_persist_failure_logs_only_its_type(self):
        def persist(model):
            raise OSError(f"cannot write {self.SECRET}")

        calls = []

        def call(model):
            calls.append(model)
            if model == "m1":
                raise self._make(404, "NotFoundError")
            return "ok"

        with patch.dict(FALLBACK_MODELS, {"openai": ["m2"]}), self.assertLogs("llm_resilience", level="DEBUG") as logs:
            call_with_model_fallback("openai", "m1", call, persist_model=persist)
        self.assertNotIn(self.SECRET, "\n".join(logs.output))


class SanitizedErrorsChainNothingTests(unittest.TestCase):
    """A sanitized error keeps the provider error's type and status, and no cause or context with its body."""

    SECRET = "sk-live-DUMMYCREDENTIAL456"

    def _error(self, status):
        return _FakeStatusError(f"Error code: {status} - {{'error': 'bad key {self.SECRET}'}}", status)

    def _assert_clean(self, exc, status):
        import traceback

        self.assertNotIn(self.SECRET, "".join(traceback.format_exception(exc)))
        self.assertIsNone(exc.__cause__)
        self.assertIsNone(exc.__context__)
        self.assertIn(f"_FakeStatusError (HTTP {status})", str(exc))

    def _raised(self, status, expected, *, deadline=None, fallbacks=()):
        def call(model):
            raise self._error(status)

        with patch("llm_resilience.time.sleep"), patch.dict(FALLBACK_MODELS, {"openai": list(fallbacks)}):
            with self.assertRaises(expected) as raised:
                call_with_model_fallback("openai", "m1", call, deadline=deadline)
        return raised.exception

    def test_a_429_near_the_deadline(self):
        import time

        from llm_resilience import DeadlineExceeded

        self._assert_clean(self._raised(429, DeadlineExceeded, deadline=time.monotonic() + 1), 429)

    def test_retries_spent_on_every_model(self):
        self._assert_clean(self._raised(503, ModelUnavailableError, fallbacks=["m2"]), 503)
        self._assert_clean(self._raised(429, ModelUnavailableError), 429)

    def test_every_model_gone(self):
        self._assert_clean(self._raised(404, ModelUnavailableError, fallbacks=["m2"]), 404)

    def test_the_tool_loops_transient_retry(self):
        from llm_resilience import _call_with_transient_retry, _TransientExhausted

        def call(model):
            raise self._error(429)

        with patch("llm_resilience.time.sleep"), self.assertRaises(_TransientExhausted) as raised:
            _call_with_transient_retry(call, "m1", "openai")
        self._assert_clean(raised.exception, 429)


if __name__ == "__main__":
    unittest.main()
