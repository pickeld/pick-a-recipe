"""`backfill answer`: the model step on another machine, through a fake OpenAI-compatible endpoint."""

import json
import logging
import os
import sys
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

    def __init__(self, empty_first=(), fail=()):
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
            rows = json.loads(user)["ingredients"]
            turn = self._tool_turns[user] = self._tool_turns.get(user, 0) + 1
            if turn > 1:
                return _reply(None, "done")
            calls = [SimpleNamespace(id=f"c{r['index']}", function=SimpleNamespace(
                name="lookup_food_nutrition", arguments=json.dumps({"index": r["index"], "food": r["food"]})))
                for r in rows]
            return _reply(calls, "")
        name = kwargs["response_format"]["json_schema"]["name"]
        if name in self.empty_first:
            self.empty_first.discard(name)
            return _reply(None, "")
        if name == "backfill_answer":
            return _reply(None, json.dumps({"servings": 4, "keywords": ["cake", " Dessert "]}))
        if name == "spelling":
            return _reply(None, json.dumps({"name": "Cakes", "foods": [{"index": 1, "text": "dragon fruit"}]}))
        rows = json.loads(user)["ingredients"]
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
    nutrition._off_cache.clear()
    db.migrate()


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


def answer_args(export_path, out_path, *extra):
    return ["answer", export_path, "--out", str(out_path), "--base-url", "http://cli-proxy-api:8317/v1",
            "--model", "copilot/fusion-standard", *extra]


def test_answer_makes_a_file_import_accepts(tmp_path, endpoint, capsys):
    path, (rid,) = export(tmp_path, "Cake")
    out = tmp_path / "answers.json"
    assert backfill.main(answer_args(path, out)) == 0
    data = json.loads(out.read_text())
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
    assert list(json.loads(out.read_text())) == ids[:1]
    before = len(endpoint.requests)
    # Without --resume an existing file is never overwritten.
    assert backfill.main(answer_args(path, out)) == 2
    assert len(endpoint.requests) == before
    assert backfill.main(answer_args(path, out, "--resume")) == 0
    assert list(json.loads(out.read_text())) == ids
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
    assert json.loads(out.read_text())[rid]["servings"] == 4


def test_empty_twice_fails_the_recipe_and_writes_nothing(tmp_path, endpoint, monkeypatch, capsys):
    path, _ = export(tmp_path, "Cake")
    endpoint.chat.completions.create = lambda **kw: _reply(None, "")
    out = tmp_path / "answers.json"
    assert backfill.main(answer_args(path, out)) == 0
    assert not out.exists()
    assert "failed" in capsys.readouterr().out


def test_the_key_is_never_printed_or_logged_and_a_failure_names_only_its_type(tmp_path, endpoint, capsys, caplog):
    path, ids = export(tmp_path, "Cake", "Boom")
    endpoint.fail = {"Boom"}
    out = tmp_path / "answers.json"
    with caplog.at_level(logging.DEBUG):
        assert backfill.main(answer_args(path, out)) == 0
    shown = capsys.readouterr()
    assert KEY not in shown.out + shown.err + caplog.text and "boom" not in shown.out + shown.err
    assert "failed" in shown.out and "RuntimeError" in shown.out
    assert list(json.loads(out.read_text())) == ids[:1]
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
    assert json.loads(out.read_text())[rid]["spelling"] == {"name": "Cakes", "foods": {"1": "dragon fruit"}}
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
