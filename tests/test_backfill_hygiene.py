"""Final-check fixes: the model step raises sanitized errors, failed tool turns fail, logs carry no queries."""

import logging
import os
import sys
import traceback
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import ai_providers  # noqa: E402
import nutrition  # noqa: E402
from kitchen import backfill_model  # noqa: E402

SECRET = "sk-dummy-credential-0123456789"


def test_a_provider_error_in_the_model_step_is_reduced_to_type_and_status(monkeypatch):
    class Upstream(Exception):
        status_code = 404

    def boom(*a, **k):
        raise Upstream(f"model not found, key {SECRET}")

    monkeypatch.setattr(backfill_model, "_model_answer", boom)
    with pytest.raises(backfill_model.GroundingFailed) as info:
        backfill_model.model_answer(Mock(), {})
    text = "".join(traceback.format_exception(info.value))
    assert SECRET not in text and "Upstream" in text
    assert info.value.__cause__ is None and info.value.__suppress_context__


def test_a_failed_responses_turn_raises():
    resp = SimpleNamespace(status="failed", output=[], error=SimpleNamespace(message=SECRET))
    session = SimpleNamespace(_run_pinned=lambda call: resp, client=None)
    log = SimpleNamespace(expired=lambda: False)
    loop = ai_providers._TOOL_LOOPS[ai_providers.OPENAI]
    with pytest.raises(ai_providers.ToolTurnFailed) as info:
        loop(session, "s", "u", [{"name": "t", "description": "d", "input_schema": {"type": "object"}}], log, 2)
    assert SECRET not in str(info.value)


def test_tool_names_and_queries_stay_out_of_the_logs(caplog, monkeypatch):
    caplog.set_level(logging.INFO)
    log = ai_providers._ToolLog({}, 5)
    log.execute("grandmas secret butter note", {"food": "secret"})
    monkeypatch.setattr(nutrition, "_lookup_enabled", lambda: True)
    monkeypatch.setattr(nutrition, "_off_budget", SimpleNamespace(take=lambda: False))
    nutrition._off_cache.clear()
    nutrition._search_open_food_facts("grandmas secret butter note")
    assert "grandmas" not in caplog.text and "secret" not in caplog.text
