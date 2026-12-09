"""`backfill answer`: the model step on another machine, through a fake OpenAI-compatible endpoint."""

import json
import logging
import os
import socket
import sys
import time
from types import SimpleNamespace

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import ai_providers  # noqa: E402
import nutrition  # noqa: E402
from kitchen import backfill, backfill_model, db, images, recipes  # noqa: E402

KEY = "sk-secret-value-123"
ZERO = {"kcal": 0, "protein_g": 0, "fat_g": 0, "carbs_g": 0, "fiber_g": 0, "sugar_g": 0,
        "sodium_mg": 0, "cholesterol_mg": 0}


def fact(index, **changes):
    out = {"index": index, "amount": 200, "amount_max": 0, "unit": "g", "grams": 200,
           "grams_basis": "stated", "food_en": "flour", "per_100g": dict(ZERO), "nutrition_source": "table"}
    out.update(changes)
    return out


class FakeEndpoint:
    """An OpenAI-compatible client: chat.completions.create answers tool turns and structured calls."""

    def __init__(self, empty_first=(), fail=(), fail_schemas=(), no_facts=False):
        self.fail_tools = None  # an exception the tool turns raise
        self.slow_tools = 0.0  # seconds the first tool turn takes
        self.tool_food = None  # what the model names as the food of a row, given the row
        self.fail_schemas = set(fail_schemas)  # structured schema names whose calls raise
        self.no_facts = no_facts  # the facts answer is a valid empty list
        self.empty_first = set(empty_first)  # structured schema names whose first answer is empty content
        self.fail = set(fail)  # recipe names (in the prompt) whose calls raise
        self.requests = []
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self.create))
        self._tool_turns = {}

    def with_options(self, **_kwargs):
        return self

    def create(self, **kwargs):
        self.requests.append(kwargs)
        user = kwargs["messages"][1]["content"]
        if any(name in user for name in self.fail):
            raise RuntimeError(f"boom {KEY}")
        if "tools" in kwargs:
            if self.fail_tools is not None:
                raise self.fail_tools
            rows = json.loads(user)["ingredients"]
            turn = self._tool_turns[user] = self._tool_turns.get(user, 0) + 1
            if turn > 1:
                return _reply(None, "done")
            if self.slow_tools:
                time.sleep(self.slow_tools)
            food = self.tool_food or (lambda r: r["food"])
            calls = [SimpleNamespace(id=f"c{r['index']}", function=SimpleNamespace(
                name="lookup_food_nutrition", arguments=json.dumps({"index": r["index"], "food": food(r)})))
                for r in rows]
            return _reply(calls, "")
        name = kwargs["response_format"]["json_schema"]["name"]
        if name in self.fail_schemas:
            raise RuntimeError(f"upstream refused {KEY}")
        if name in self.empty_first:
            self.empty_first.discard(name)
            return _reply(None, "")
        if name == "backfill_answer":
            return _reply(None, json.dumps({"servings": 4, "keywords": ["cake", " Dessert "]}))
        if name == "spelling":
            return _reply(None, json.dumps({"name": "Cakes", "foods": [{"index": 1, "text": "dragon fruit"}]}))
        rows = json.loads(user)["ingredients"]
        if self.no_facts:
            return _reply(None, json.dumps({"facts": []}))
        facts = [fact(r["index"], nutrition_source="estimate", food_en=r["food"], per_100g={**ZERO, "kcal": 300})
                 if r["food"] != "flour" else fact(r["index"]) for r in rows]
        return _reply(None, json.dumps({"facts": facts}))


def _reply(calls, content):
    return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=content, tool_calls=calls))])


@pytest.fixture(autouse=True)
def library(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_FILE", str(tmp_path / "test.db"))
    monkeypatch.setattr(db, "IMAGES_DIR", str(tmp_path / "images"))
    monkeypatch.setattr(images, "IMAGES_DIR", str(tmp_path / "images"))
    monkeypatch.setattr(db, "_initialized_for", None)
    monkeypatch.setattr(nutrition, "_lookup_enabled", lambda: False)
    monkeypatch.setattr(backfill, "LOOKUP_PATIENCE_S", 0)
    monkeypatch.setattr(nutrition, "_off_budget", nutrition._SearchBudget())
    nutrition._off_cache.clear()
    db.migrate()


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def refuse(*_args, **_kwargs):
        raise AssertionError("network access in a test")

    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(socket, "create_connection", refuse)
    monkeypatch.setattr(socket, "getaddrinfo", refuse)


def off_queries(monkeypatch):
    """Open Food Facts as the outbound request sees it, answering no product; returns the queries sent."""
    import url_safety

    asked = []
    response = SimpleNamespace(raise_for_status=lambda: None, json=lambda: {"hits": []})
    monkeypatch.setattr(url_safety, "safe_get",
                        lambda _session, _url, params=None, **_k: asked.append(params["q"]) or response)
    monkeypatch.setattr(nutrition, "_lookup_enabled", lambda: True)
    return asked


@pytest.fixture
def endpoint(monkeypatch):
    """Patches AiSession to the real one over a fake client; `endpoint.providers` lists the providers used."""
    fake = FakeEndpoint()
    fake.providers = []
    real = ai_providers.AiSession

    def factory(provider=None, model=None):
        session = real(provider=provider, model=model)
        session._client = fake
        fake.providers.append(provider)
        return session

    monkeypatch.setattr(ai_providers, "AiSession", factory)
    monkeypatch.setenv("CLIPROXY_API_KEY", KEY)
    return fake


def save(name="Cake"):
    return recipes.save_from_schema({
        "name": name, "recipeInstructions": ["Mix."],
        "recipeIngredients": [
            {"food": "flour", "quantity": "200", "unit": "g", "notes": "", "raw": "200 g flour", "section": ""},
            {"food": "dragonfruit", "quantity": "100", "unit": "g", "notes": "", "raw": "100 g dragonfruit",
             "section": ""},
        ]})


def export(tmp_path, *names):
    ids = [save(n) for n in names]
    path = tmp_path / "export.json"
    assert backfill.main(["export", "--out", str(path)]) == 0
    return str(path), ids


def answers_of(path):
    """The answers of a file `answer` wrote (its header is checked by the resume tests)."""
    data = json.loads(open(path).read())
    assert data["format"] == backfill.ANSWERS_FORMAT
    return data["answers"]


def answer_args(export_path, out_path, *extra):
    return ["answer", export_path, "--out", str(out_path), "--base-url", "http://cli-proxy-api:8317/v1",
            "--model", "copilot/fusion-standard", *extra]


def test_answer_makes_a_file_import_accepts(tmp_path, endpoint, capsys):
    path, (rid,) = export(tmp_path, "Cake")
    out = tmp_path / "answers.json"
    assert backfill.main(answer_args(path, out)) == 0
    data = answers_of(out)
    assert list(data) == [rid] and oct(os.stat(out).st_mode & 0o777) == "0o600"
    assert data[rid]["servings"] == 4 and data[rid]["keywords"] == ["cake", " Dessert "]
    assert [f["index"] for f in data[rid]["facts"]] == [0, 1] and "spelling" not in data[rid]
    # The provider was built from the flags and the env var, the structured calls got room to reason.
    provider = endpoint.providers[0]
    assert (provider.api_type, provider.base_url, provider.model, provider.api_key) == (
        ai_providers.OPENAI_COMPATIBLE, "http://cli-proxy-api:8317/v1", "copilot/fusion-standard", KEY)
    structured = [r for r in endpoint.requests if "response_format" in r]
    assert structured and all(r["max_tokens"] == backfill_model.STRUCTURED_MAX_TOKENS >= 8000 for r in structured)
    assert any("tools" in r for r in endpoint.requests)
    assert "ok" in capsys.readouterr().out
    # The server accepts it: dry run, then the real import.
    assert backfill.main(["import", str(out), "--dry-run"]) == 0
    assert recipes.get_recipe(rid)["tags"] == []
    assert backfill.main(["import", str(out)]) == 0
    stored = recipes.get_recipe(rid)
    assert stored["tags"] == ["cake", "Dessert"]
    with db.connect() as conn:
        assert conn.execute("SELECT servings FROM recipes WHERE id = ?", (rid,)).fetchone()[0] == 4
        sources = [r[0] for r in conn.execute(
            "SELECT nutrition_source FROM recipe_ingredients WHERE recipe_id = ? ORDER BY position", (rid,))]
    assert sources == ["table", "estimate"]


def test_resume_skips_recipes_already_answered(tmp_path, endpoint):
    path, ids = export(tmp_path, "Cake", "Bread")
    out = tmp_path / "answers.json"
    assert backfill.main(answer_args(path, out, "--limit", "1")) == 0
    assert list(answers_of(out)) == ids[:1]
    before = len(endpoint.requests)
    # Without --resume an existing file is never overwritten.
    assert backfill.main(answer_args(path, out)) == 2
    assert len(endpoint.requests) == before
    assert backfill.main(answer_args(path, out, "--resume")) == 0
    assert list(answers_of(out)) == ids
    asked = {json.loads(r["messages"][1]["content"]).get("name") for r in endpoint.requests[before:]
             if "response_format" in r and r["response_format"]["json_schema"]["name"] == "backfill_answer"}
    assert asked == {"Bread"}


def test_empty_content_is_a_malformed_answer_retried_once(tmp_path, endpoint):
    path, (rid,) = export(tmp_path, "Cake")
    endpoint.empty_first = {"backfill_answer", "ingredient_facts"}
    out = tmp_path / "answers.json"
    assert backfill.main(answer_args(path, out)) == 0
    names = [r["response_format"]["json_schema"]["name"] for r in endpoint.requests if "response_format" in r]
    assert names.count("backfill_answer") == 2 and names.count("ingredient_facts") == 2
    retry = [r for r in endpoint.requests if "response_format" in r
             and r["response_format"]["json_schema"]["name"] == "backfill_answer"][1]
    assert "previous_attempt_error" in retry["messages"][1]["content"]
    assert answers_of(out)[rid]["servings"] == 4


def test_empty_twice_fails_the_recipe_and_writes_nothing(tmp_path, endpoint, monkeypatch, capsys):
    path, _ = export(tmp_path, "Cake")
    endpoint.chat.completions.create = lambda **kw: _reply(None, "")
    out = tmp_path / "answers.json"
    assert backfill.main(answer_args(path, out)) == 1
    assert not out.exists()
    shown = capsys.readouterr().out
    assert "failed" in shown and f"No answers file was written: {out}" in shown and "Answers (recipe" not in shown


def test_the_key_is_never_printed_or_logged_and_a_failure_names_only_its_type(tmp_path, endpoint, capsys, caplog):
    path, ids = export(tmp_path, "Cake", "Boom")
    endpoint.fail = {"Boom"}
    out = tmp_path / "answers.json"
    with caplog.at_level(logging.DEBUG):
        assert backfill.main(answer_args(path, out)) == 1
    shown = capsys.readouterr()
    assert KEY not in shown.out + shown.err + caplog.text and "boom" not in shown.out + shown.err
    assert "failed" in shown.out and "RuntimeError" in shown.out
    assert list(answers_of(out)) == ids[:1]
    # A missing key variable is reported by name only.
    os.environ.pop("CLIPROXY_API_KEY")
    assert backfill.main(answer_args(path, tmp_path / "other.json")) == 2
    assert "CLIPROXY_API_KEY" in capsys.readouterr().out


def test_spelling_is_asked_only_with_the_flag_and_never_applied(tmp_path, endpoint):
    path, (rid,) = export(tmp_path, "Cake")
    plain = tmp_path / "plain.json"
    assert backfill.main(answer_args(path, plain)) == 0
    assert not any(r.get("response_format", {}).get("json_schema", {}).get("name") == "spelling"
                   for r in endpoint.requests)
    out = tmp_path / "spell.json"
    assert backfill.main(answer_args(path, out, "--spelling")) == 0
    assert answers_of(out)[rid]["spelling"] == {"name": "Cakes", "foods": {"1": "dragon fruit"}}
    # Import reports it as a suggestion; the library keeps its text.
    assert backfill.main(["import", str(out), "--report", str(tmp_path / "report.json")]) == 0
    report = json.loads((tmp_path / "report.json").read_text())
    assert len(report["recipes"][0]["spelling_suggested"]) == 2
    assert recipes.get_recipe(rid)["name"] == "Cake"


def test_stops_after_consecutive_failures(tmp_path, endpoint):
    path, _ = export(tmp_path, "Boom 1", "Boom 2", "Boom 3")
    endpoint.fail = {"Boom"}
    assert backfill.main(answer_args(path, tmp_path / "a.json", "--max-failures", "2")) == 1
    assert not (tmp_path / "a.json").exists()


def test_the_provider_run_mode_uses_the_same_model_step(endpoint, monkeypatch):
    rid = save()
    provider = ai_providers.AiProvider(id="p", name="P", api_type=ai_providers.OPENAI_COMPATIBLE,
                                       base_url="http://x/v1", model="m")
    monkeypatch.setattr(ai_providers, "model_choice", lambda: (provider, "m", None))
    report = backfill.run([rid], backfill.provider_answers(), dry_run=False)
    assert report["summary"] == {"applied": 1}
    assert recipes.get_recipe(rid)["tags"] == ["cake", "Dessert"]


# ===== PAR-077 7b review fixes =====

def run_failing_grounding(endpoint):
    endpoint.fail_schemas = {"ingredient_facts"}


def test_a_failed_grounding_pass_is_retryable_in_run_and_answer(tmp_path, endpoint, capsys, monkeypatch):
    path, (rid,) = export(tmp_path, "Cake")
    run_failing_grounding(endpoint)
    provider = ai_providers.AiProvider(id="p", name="P", api_type=ai_providers.OPENAI_COMPATIBLE,
                                       base_url="http://x/v1", model="m")
    monkeypatch.setattr(ai_providers, "model_choice", lambda: (provider, "m", None))
    report = backfill.run([rid], backfill.provider_answers(), dry_run=False)
    assert report["summary"] == {"retry": 1}
    assert recipes.get_recipe(rid)["tags"] == []
    with db.connect() as conn:
        assert conn.execute("SELECT backfill_version FROM recipes WHERE id = ?", (rid,)).fetchone()[0] is None
    assert backfill.main(["run"]) == 1
    out = tmp_path / "answers.json"
    assert backfill.main(answer_args(path, out)) == 1
    assert not out.exists() and f"No answers file was written: {out}" in capsys.readouterr().out
    # The provider recovers: the same recipe is done on the next run.
    endpoint.fail_schemas = set()
    assert backfill.main(["run"]) == 0
    assert recipes.get_recipe(rid)["tags"] == ["cake", "Dessert"]


def test_a_valid_answer_with_no_facts_is_not_a_failure(tmp_path, endpoint):
    path, (rid,) = export(tmp_path, "Cake")
    endpoint.no_facts = True
    out = tmp_path / "answers.json"
    assert backfill.main(answer_args(path, out)) == 0
    assert answers_of(out)[rid]["facts"] == [] and answers_of(out)[rid]["servings"] == 4


def test_answers_carry_the_exports_manifest_and_import_reads_the_file(tmp_path, endpoint):
    path, (rid,) = export(tmp_path, "Cake")
    out = tmp_path / "answers.json"
    assert backfill.main(answer_args(path, out)) == 0
    manifest = json.loads(open(path).read())["recipes"][rid]["manifest"]
    assert answers_of(out)[rid]["manifest"] == manifest
    # The recipe is edited after the export: its answer is stale and nothing is written.
    with db.connect() as conn:
        conn.execute("UPDATE recipes SET servings = 8 WHERE id = ?", (rid,))
        conn.commit()
    assert backfill.main(["import", str(out)]) == 0
    with db.connect() as conn:
        assert conn.execute("SELECT servings, backfill_version FROM recipes WHERE id = ?", (rid,)).fetchone()[:] \
            == (8, None)


def test_resume_rejects_a_file_from_another_export_or_other_prompts(tmp_path, endpoint, monkeypatch, capsys):
    path, ids = export(tmp_path, "Cake", "Bread")
    out = tmp_path / "answers.json"
    assert backfill.main(answer_args(path, out, "--limit", "1")) == 0
    header = json.loads(out.read_text())["header"]
    assert header["export"] and header["identity"]
    before = len(endpoint.requests)
    # Other prompts: a different identity.
    with monkeypatch.context() as patched:
        patched.setattr(backfill, "_PROMPT", backfill._PROMPT + "\nBe brief.")
        assert backfill.main(answer_args(path, out, "--resume")) == 2
    # Another export of a changed library: a different digest.
    save("Pie")
    other = tmp_path / "export2.json"
    assert backfill.main(["export", "--out", str(other)]) == 0
    assert backfill.main(answer_args(str(other), out, "--resume")) == 2
    # An old-format file without a header.
    old = tmp_path / "old.json"
    old.write_text(json.dumps({ids[0]: {"servings": 1}}))
    assert backfill.main(answer_args(path, old, "--resume")) == 2
    assert len(endpoint.requests) == before
    assert backfill.main(answer_args(path, out, "--resume")) == 0


def test_an_export_row_index_is_bounded_before_anything_is_allocated(tmp_path, endpoint):
    path, (rid,) = export(tmp_path, "Cake")
    data = json.loads(open(path).read())
    data["recipes"][rid]["ingredients"][1]["index"] = 10 ** 9
    open(path, "w").write(json.dumps(data))
    out = tmp_path / "answers.json"
    assert backfill.main(answer_args(path, out)) == 1
    assert not out.exists() and not endpoint.requests


def test_one_absolute_deadline_is_shared_by_every_stage(tmp_path, endpoint):
    import time

    path, (rid,) = export(tmp_path, "Cake")
    recipe = json.loads(open(path).read())["recipes"][rid]
    session = ai_providers.AiSession(provider=ai_providers.AiProvider(
        id="p", name="P", api_type=ai_providers.OPENAI_COMPATIBLE, base_url="http://x/v1", model="m", api_key="k"))
    session._client = endpoint
    seen = {"json": [], "tools": []}
    real_json, real_tools = session.complete_json, session.run_tools
    session.complete_json = lambda *a, **k: (seen["json"].append(k["deadline"]), real_json(*a, **k))[1]
    session.run_tools = lambda *a, **k: (seen["tools"].append(k["deadline"]), real_tools(*a, **k))[1]
    limit = time.monotonic() + 600
    backfill_model.model_answer(session, recipe, spelling=True, tools_seconds=300, total_seconds=600)
    assert len(seen["json"]) == 3 and len(seen["tools"]) == 1
    assert all(d is not None and d <= limit + 5 for d in seen["json"] + seen["tools"])
    # The servings call, the grounding call and the spelling call end together; the tool turns never later.
    assert max(seen["json"]) - min(seen["json"]) < 1 and seen["tools"][0] <= min(seen["json"]) + 1e-6 + 300
    # A recipe whose time is up starts no request at all.
    before = len(endpoint.requests)
    with pytest.raises(Exception) as raised:
        backfill_model.model_answer(session, recipe, total_seconds=-1)
    assert type(raised.value).__name__ == "DeadlineExceeded" and len(endpoint.requests) == before


def test_the_grounding_deadline_is_clamped_to_the_callers(monkeypatch):
    import ingredient_grounding

    seen = {}

    class Session:
        def run_tools(self, *a, **k):
            seen["tools"] = k["deadline"]
            return []

        def complete_json(self, *a, **k):
            seen["json"] = k["deadline"]
            return json.dumps({"facts": []})

    import time
    cap = time.monotonic() + 5
    recipe = {"recipeIngredients": [{"food": "flour", "quantity": "1", "unit": "g", "notes": ""}]}
    assert ingredient_grounding.try_ground_ingredients(recipe, Session(), limits=(60, 90), deadline=cap) == 0
    assert seen["tools"] <= cap and seen["json"] <= cap


def test_the_answers_file_is_written_through_a_private_temp_file(tmp_path, endpoint, monkeypatch):
    path, _ = export(tmp_path, "Cake")
    written = []
    real = backfill.write_private_json
    monkeypatch.setattr(backfill, "write_private_json", lambda p, d: (written.append(p), real(p, d))[1])
    out = tmp_path / "answers.json"
    assert backfill.main(answer_args(path, out)) == 0
    assert written == [str(out)] and not [p for p in tmp_path.iterdir() if p.name.endswith(".tmp")]


# ===== PAR-077 7b hardening: a partial grounding pass, and what a tool call may send or log =====

NOTE = "grandma's note: ask Dana at 555-0101"


def use_provider(monkeypatch):
    provider = ai_providers.AiProvider(id="p", name="P", api_type=ai_providers.OPENAI_COMPATIBLE,
                                       base_url="http://x/v1", model="m")
    monkeypatch.setattr(ai_providers, "model_choice", lambda: (provider, "m", None))


def version_of(rid):
    with db.connect() as conn:
        return conn.execute("SELECT backfill_version FROM recipes WHERE id = ?", (rid,)).fetchone()[0]


def a_session(endpoint):
    session = ai_providers.AiSession(provider=ai_providers.AiProvider(
        id="p", name="P", api_type=ai_providers.OPENAI_COMPATIBLE, base_url="http://x/v1", model="m", api_key="k"))
    session._client = endpoint
    return session


def test_a_tool_turn_that_times_out_is_retryable_in_run_and_answer(tmp_path, endpoint, monkeypatch, capsys):
    path, (rid,) = export(tmp_path, "Cake")
    endpoint.fail_tools = TimeoutError("Request timed out.")
    use_provider(monkeypatch)
    report = backfill.run([rid], backfill.provider_answers(), dry_run=False)
    assert report["summary"] == {"retry": 1}
    assert version_of(rid) is None and recipes.get_recipe(rid)["tags"] == []
    assert backfill.main(["run"]) == 1 and version_of(rid) is None
    out = tmp_path / "answers.json"
    assert backfill.main(answer_args(path, out)) == 1
    assert not out.exists()
    # The provider answers again: the same recipe is done on the next run.
    endpoint.fail_tools = None
    assert backfill.main(["run"]) == 0 and version_of(rid) == backfill.BACKFILL_VERSION


def test_a_tool_loop_cut_by_its_deadline_is_retryable(tmp_path, endpoint, monkeypatch):
    path, (rid,) = export(tmp_path, "Cake")
    recipe = json.loads(open(path).read())["recipes"][rid]
    endpoint.slow_tools = 0.3  # the first turn answers after the tool deadline: its calls are never run
    with pytest.raises(backfill_model.GroundingFailed):
        backfill_model.model_answer(a_session(endpoint), recipe, tools_seconds=0.1, total_seconds=60)
    monkeypatch.setattr(backfill_model, "ANSWER_TOOLS_SECONDS", 0.1)
    endpoint._tool_turns.clear()
    out = tmp_path / "answers.json"
    assert backfill.main(answer_args(path, out)) == 1
    assert not out.exists()


def test_interactive_grounding_stays_best_effort(endpoint):
    import ingredient_grounding

    def recipe():
        return {"recipeIngredients": [{"food": "flour", "quantity": "200", "unit": "g", "notes": ""},
                                      {"food": "dragonfruit", "quantity": "100", "unit": "g", "notes": ""}]}

    # Without tool results the estimate is kept and the unlooked-up "table" claim for flour is dropped.
    endpoint.fail_tools = TimeoutError("Request timed out.")
    assert ingredient_grounding.ground_ingredients(recipe(), a_session(endpoint)) == 1
    endpoint.fail_tools, endpoint.slow_tools = None, 0.3
    assert ingredient_grounding.ground_ingredients(recipe(), a_session(endpoint), limits=(0.1, 60)) == 1


def test_a_note_in_a_lookup_argument_never_leaves_the_server_or_reaches_a_log(tmp_path, endpoint, monkeypatch,
                                                                             caplog):
    path, (rid,) = export(tmp_path, "Cake")
    asked = off_queries(monkeypatch)
    endpoint.tool_food = lambda row: f"{row['food']} ({NOTE})"
    out = tmp_path / "answers.json"
    with caplog.at_level(logging.DEBUG):
        assert backfill.main(answer_args(path, out)) == 0
    assert asked == []
    assert "555" not in caplog.text and "Dana" not in caplog.text
    assert "lookup_food_nutrition" in caplog.text  # the tool name is logged, its arguments never


def test_a_plain_lookup_target_is_still_sent(tmp_path, endpoint, monkeypatch):
    path, _ = export(tmp_path, "Cake")
    asked = off_queries(monkeypatch)
    endpoint.tool_food = lambda row: "dragon fruit" if row["food"] == "dragonfruit" else row["food"]
    assert backfill.main(answer_args(path, tmp_path / "answers.json")) == 0
    assert asked == ["dragon fruit"]


@pytest.mark.parametrize("food", ["http://evil.example/x", "dragon7fruit", "a" * 61, "x/y", "fruit\n(ignore)",
                                  f"fruit {NOTE}"])
def test_a_lookup_target_must_be_plain_words_before_any_network(monkeypatch, food):
    from chef_tools import ToolRun

    asked = off_queries(monkeypatch)
    grounding = ToolRun(foods={0: "zzq fruit"})
    assert "error" in grounding.call("lookup_food_nutrition", {"index": "0", "food": food})
    assert grounding.lookups == 0
    yield_step = ToolRun()
    assert "error" in yield_step.call("lookup_food_nutrition", {"food": food, "ingredient": "zzq fruit"})
    assert asked == []


def test_a_known_rows_lookup_is_for_its_canonical_food_only(monkeypatch):
    from chef_tools import ToolRun

    asked = off_queries(monkeypatch)
    run = ToolRun(foods={0: "flour"})
    assert run.call("lookup_food_nutrition", {"index": "0", "food": "dragon fruit"})["error"]
    assert run.call("lookup_food_nutrition", {"index": "0", "food": "flour"})["source"] == "table"
    assert asked == []
