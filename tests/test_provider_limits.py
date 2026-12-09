"""Deadlines and request budgets at the I/O boundary: tool dispatch, provider requests, retries, Open Food Facts.

Every test runs on a fake clock. The reviewer's cases: with a 60 s cutoff nine
lookups still started after it, a structured answer was accepted at 140 s, and
10 budgeted Open Food Facts searches sent 20 GETs because redirects were followed.
"""

import os
import sys
import time
from types import SimpleNamespace

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import ai_providers  # noqa: E402
import chef_tools  # noqa: E402
import llm_resilience  # noqa: E402
import nutrition  # noqa: E402
import url_safety  # noqa: E402
from ai_providers import AiProvider, AiSession, DeadlineExceeded  # noqa: E402


@pytest.fixture
def clock(monkeypatch):
    """A clock that only moves when a test (or a fake sleep) moves it."""
    now = [1000.0]
    for module in (ai_providers, llm_resilience, chef_tools):
        monkeypatch.setattr(module.time, "monotonic", lambda: now[0])
    monkeypatch.setattr(llm_resilience.time, "sleep", lambda s: now.__setitem__(0, now[0] + s))
    return now


class FakeClient:
    """An SDK client: ``with_options`` is recorded, every create advances the clock by ``cost``."""

    def __init__(self, clock, cost, reply):
        self.clock, self.cost, self.reply, self.options, self.created = clock, cost, reply, [], []
        self.messages = SimpleNamespace(create=self._create)
        self.responses = SimpleNamespace(create=self._create)

    def with_options(self, **options):
        self.options.append(options)
        return self

    def _create(self, **kwargs):
        self.created.append(self.clock[0])
        self.clock[0] += self.cost
        return self.reply(**kwargs)


def _session(api_type, client):
    session = AiSession(AiProvider(id="p", name="P", api_type=api_type, api_key="k", model="m"), "m")
    session._client = client
    return session


def _lookup_turn(count):
    blocks = [SimpleNamespace(type="tool_use", name="lookup_food_nutrition", id=str(i),
                              input={"food": f"food {i}", "ingredient": f"food {i}"}) for i in range(count)]
    return lambda **_: SimpleNamespace(content=blocks, stop_reason="tool_use")


# ===== Tool dispatch =====

def test_no_tool_call_starts_after_the_deadline(clock):
    """One turn asks for 12 lookups of 8 s each; with 60 s left only those that start before it run."""
    started = []

    def slow_lookup(args):
        started.append(clock[0])
        clock[0] += 8
        return {"found": False}

    session = _session(ai_providers.ANTHROPIC, FakeClient(clock, 0, _lookup_turn(12)))
    records = session.run_tools("s", "u", [], {"lookup_food_nutrition": slow_lookup},
                                max_turns=1, deadline=clock[0] + 60)
    assert started and max(started) < 1060
    assert len(started) == 8
    assert records[-1]["result"] == {"error": "out of time", "not_run": 4}


def test_the_tool_loop_starts_no_turn_after_its_deadline(clock):
    session = _session(ai_providers.ANTHROPIC, FakeClient(clock, 10, _lookup_turn(1)))
    session.run_tools("s", "u", [], {"lookup_food_nutrition": lambda a: {}}, max_turns=6, deadline=clock[0] + 25)
    assert session.client.created == [1000, 1010, 1020]


def test_each_tool_turn_gets_the_time_left_and_no_sdk_retries(clock):
    client = FakeClient(clock, 10, _lookup_turn(1))
    session = _session(ai_providers.ANTHROPIC, client)
    session.run_tools("s", "u", [], {"lookup_food_nutrition": lambda a: {}}, max_turns=3, deadline=clock[0] + 60)
    assert client.options == [{"timeout": 60, "max_retries": 0}, {"timeout": 50, "max_retries": 0},
                              {"timeout": 40, "max_retries": 0}]


def test_a_turn_that_fails_at_the_deadline_keeps_the_calls_already_made(clock):
    turns = iter([_lookup_turn(1), None])

    def reply(**kwargs):
        step = next(turns)
        if step is None:
            raise TimeoutError("Request timed out.")
        return step(**kwargs)

    session = _session(ai_providers.ANTHROPIC, FakeClient(clock, 30, reply))
    records = session.run_tools("s", "u", [], {"lookup_food_nutrition": lambda a: {"found": False}},
                                max_turns=3, deadline=clock[0] + 60)
    assert [r["tool"] for r in records] == ["lookup_food_nutrition"]


def test_a_lookup_carries_the_run_deadline(clock, monkeypatch):
    seen = []
    monkeypatch.setattr(chef_tools, "lookup_food_nutrition",
                        lambda food, ingredient, overrides=None, deadline=None: seen.append(deadline) or {"found": False})
    run = chef_tools.ToolRun(deadline=clock[0] + 5)
    run.call("lookup_food_nutrition", {"food": "flour", "ingredient": "flour"})
    clock[0] += 6
    assert run.call("lookup_food_nutrition", {"food": "sugar", "ingredient": "sugar"}) == {"error": "out of time"}
    assert seen == [1005]


# ===== Structured calls =====

def test_a_structured_answer_after_the_deadline_is_not_accepted(clock):
    """Started at 0 with 90 s, answered at 140 s: an error, never an answer."""
    reply = lambda **_: SimpleNamespace(output_text='{"facts": []}')  # noqa: E731
    session = _session(ai_providers.OPENAI, FakeClient(clock, 140, reply))
    with pytest.raises(DeadlineExceeded):
        session.complete_json("s", "u", deadline=clock[0] + 90)
    assert session.client.options == [{"timeout": 90, "max_retries": 0}]


def test_no_structured_request_starts_after_the_deadline(clock):
    session = _session(ai_providers.OPENAI, FakeClient(clock, 1, lambda **_: SimpleNamespace(output_text="{}")))
    with pytest.raises(DeadlineExceeded):
        session.complete_json("s", "u", deadline=clock[0] - 1)
    assert session.client.created == []


def test_without_a_deadline_nothing_changes(clock):
    client = FakeClient(clock, 500, lambda **_: SimpleNamespace(output_text="{}"))
    assert _session(ai_providers.OPENAI, client).complete_json("s", "u") == "{}"
    assert client.options == []


def test_transient_retries_fit_inside_the_deadline(clock):
    """503 every time, 12 s left: the 5 s back-off fits, the 15 s one does not."""
    attempts = []

    def overloaded(model):
        attempts.append(clock[0])
        raise RuntimeError("503 overloaded")

    with pytest.raises(DeadlineExceeded):
        llm_resilience.call_with_model_fallback("anthropic", "m", overloaded, persist=False, deadline=clock[0] + 12)
    assert attempts == [1000, 1005]


def test_a_fallback_model_that_answers_after_the_deadline_is_not_persisted(clock):
    """The configured model is gone; the fallback answers at 140 s with 90 s given: nothing is remembered."""
    persisted = []

    def call(model):
        if model == "m":
            raise RuntimeError("404 model not found")
        clock[0] += 140
        return "{}"

    with pytest.raises(DeadlineExceeded):
        llm_resilience.call_with_model_fallback("anthropic", "m", call, persist_model=persisted.append,
                                                deadline=clock[0] + 90)
    assert persisted == []


def test_a_session_keeps_its_model_when_the_fallback_answers_late(clock, monkeypatch):
    session = _session(ai_providers.ANTHROPIC, object())
    remembered = []
    monkeypatch.setattr(session, "_remember_model", remembered.append)

    def call(model):
        if model == "m":
            raise RuntimeError("404 model not found")
        clock[0] += 140
        return "{}"

    with session._time_limit(clock[0] + 90), pytest.raises(DeadlineExceeded):
        session._run(call)
    assert (session.model, remembered) == ("m", [])


def _redirecting_openai(monkeypatch, api_type):
    """A real OpenAI SDK client whose transport answers the first POST with a 307."""
    import httpx2

    sent = []

    def handle(request):
        sent.append(str(request.url))
        if len(sent) == 1:
            return httpx2.Response(307, headers={"Location": "https://other.example/v1/responses"})
        return httpx2.Response(200, json={"output_text": "{}", "output": []})

    session = AiSession(AiProvider(id="p", name="P", api_type=api_type, api_key="k", model="m",
                                   base_url="https://gw.example/v1"), "m")
    session._base_client._client._transport = httpx2.MockTransport(handle)
    return session, sent


@pytest.mark.parametrize("api_type", [ai_providers.OPENAI, ai_providers.OPENAI_COMPATIBLE])
def test_a_deadline_bound_provider_call_follows_no_redirect(clock, monkeypatch, api_type):
    session, sent = _redirecting_openai(monkeypatch, api_type)
    with pytest.raises(Exception):
        session.complete_json("s", "u", deadline=clock[0] + 60)
    assert len(sent) == 1 and sent[0].startswith("https://gw.example/v1/")


# ===== DNS, then the request =====

def _pin_after(clock, seconds):
    def pin(url):
        clock[0] += seconds
        return "example.org", url, "https"
    return pin


def test_a_get_after_slow_dns_gets_only_the_time_left(clock, monkeypatch):
    sent = []
    monkeypatch.setattr(url_safety, "pin_public_http_url", _pin_after(clock, 2))
    monkeypatch.setattr(url_safety, "_session_get", lambda session, url, scheme, host, kwargs: sent.append(
        kwargs["timeout"]) or SimpleNamespace(is_redirect=False, status_code=200))
    url_safety.safe_get(None, "https://example.org/", timeout=10, deadline=clock[0] + 5)
    assert sent == [3]


def test_no_get_is_sent_when_dns_used_up_the_time(clock, monkeypatch):
    """1 s left, 2 s of DNS: the request is never dispatched."""
    sent = []
    monkeypatch.setattr(url_safety, "pin_public_http_url", _pin_after(clock, 2))
    monkeypatch.setattr(url_safety, "_session_get", lambda *a: sent.append(a))
    with pytest.raises(url_safety.requests.Timeout):
        url_safety.safe_get(None, "https://example.org/", timeout=10, deadline=clock[0] + 1)
    assert sent == []


def _redirecting_gemini():
    """A real Gemini SDK client whose transport answers the first request with a 307."""
    import httpx2

    sent = []

    def handle(request):
        sent.append(str(request.url))
        if len(sent) == 1:
            return httpx2.Response(307, headers={"Location": str(request.url)})
        return httpx2.Response(200, json={"candidates": [{"content": {"parts": [{"text": "{}"}], "role": "model"}}]})

    session = AiSession(AiProvider(id="p", name="P", api_type=ai_providers.GEMINI, api_key="k", model="m"), "m")
    session._base_client._api_client._httpx_client._transport = httpx2.MockTransport(handle)
    return session, sent


def test_a_deadline_bound_gemini_call_follows_no_redirect():
    session, sent = _redirecting_gemini()
    with pytest.raises(Exception):
        session.complete_json("s", "u", deadline=time.monotonic() + 60)
    assert len(sent) == 1


def test_gemini_still_follows_a_redirect_without_a_deadline():
    session, sent = _redirecting_gemini()
    assert session.complete_json("s", "u") == "{}"
    assert len(sent) == 2


def test_a_gemini_request_gets_the_time_left_as_its_http_timeout(clock):
    session = _session(ai_providers.GEMINI, object())
    with session._time_limit(clock[0] + 30):
        config = ai_providers._gemini_timed(session, None)
    assert config.http_options.timeout == 30000
    assert ai_providers._gemini_timed(session, None) is None


# ===== Open Food Facts =====

@pytest.fixture
def off_http(monkeypatch):
    """The HTTP layer under safe_get: every GET is counted and answered with a redirect."""
    gets = []
    monkeypatch.setattr(nutrition, "_lookup_enabled", lambda: True)
    monkeypatch.setattr(nutrition, "_off_budget", nutrition._SearchBudget())
    nutrition._off_cache.clear()
    monkeypatch.setattr(url_safety, "pin_public_http_url", lambda url: ("search.openfoodfacts.org", url, "https"))

    def get(session, url, scheme, hostname, kwargs):
        gets.append({"url": url, "timeout": kwargs.get("timeout"),
                     "retries": session.get_adapter("https://x").max_retries.total})
        return SimpleNamespace(is_redirect=True, status_code=302,
                               headers={"Location": "https://world.openfoodfacts.org/search"})

    monkeypatch.setattr(url_safety, "_session_get", get)
    yield gets
    nutrition._off_cache.clear()


def test_open_food_facts_sends_one_get_per_budgeted_search(off_http):
    for i in range(11):
        assert nutrition._search_open_food_facts(f"unobtainium {i}") is None
    # Ten searches fit the budget, the eleventh is skipped; no redirect is followed and no adapter retry is made.
    assert len(off_http) == 10
    assert {g["retries"] for g in off_http} == {0}


def test_open_food_facts_waits_no_longer_than_the_time_left(clock, off_http):
    nutrition._search_open_food_facts("unobtainium", deadline=clock[0] + 3.5)
    nutrition._search_open_food_facts("unobtainium 2")
    assert [g["timeout"] for g in off_http] == [3.5, nutrition._OFF_TIMEOUT]
    assert nutrition._search_open_food_facts("unobtainium 3", deadline=clock[0]) is None
    assert len(off_http) == 2
