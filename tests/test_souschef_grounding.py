"""Recipes Sous Chef invents go through the import pipeline at save time: facts, tags, servings."""

import json
import os
import sys
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from flask import Flask, request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tests"))
sys.path.insert(0, os.path.join(ROOT, "ui"))  # job_intake, as the app runs from ui/

import ai_providers  # noqa: E402
import nutrition  # noqa: E402
from ingredient_facts import facts_from_row  # noqa: E402
from kitchen import db, images, recipes, souschef, souschef_api, web  # noqa: E402
from test_ingredient_grounding import ToolSession, _answer, fact, lookup  # noqa: E402

URL = "/api/kitchen/souschef/save-draft"
H = {"X-Test-User": "dana"}
FLOUR = {"food": "flour", "quantity": "200", "unit": "g", "notes": "", "raw": "200 g flour", "section": ""}


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_FILE", str(tmp_path / "test.db"))
    monkeypatch.setattr(db, "IMAGES_DIR", str(tmp_path / "images"))
    monkeypatch.setattr(images, "IMAGES_DIR", str(tmp_path / "images"))
    monkeypatch.setattr(db, "_initialized_for", None)
    monkeypatch.setattr(nutrition, "_lookup_enabled", lambda: False)
    db.migrate()
    monkeypatch.setattr(web, "_current_user", lambda: request.headers.get("X-Test-User"))
    app = Flask(__name__)
    app.register_blueprint(souschef_api.bp, url_prefix="/api/kitchen")
    return app.test_client()


def _session(monkeypatch, session):
    monkeypatch.setattr(ai_providers, "AiSession", lambda *a, **k: session)
    return session


def _draft(**changes):
    return {"name": "Flatbread", "servings": 4, "recipeYield": "4 servings", "keywords": ["Dinner"],
            "recipeIngredients": [dict(FLOUR)], "recipeInstructions": [{"text": "Mix."}], **changes}


def _save(client, draft):
    res = client.post(URL, json={"draft": draft}, headers=H)
    assert res.status_code == 201, res.get_json()
    stored = recipes.get_recipe(res.get_json()["id"])
    with db.connect() as conn:  # the API hides the facts; read the stored rows
        rows = [dict(r) for r in conn.execute(
            "SELECT * FROM recipe_ingredients WHERE recipe_id = ? ORDER BY position", (stored["id"],))]
    stored["facts"] = [facts_from_row(r) for r in rows]
    return stored


def test_a_saved_draft_is_weighed_and_costed_like_an_import(client, monkeypatch):
    recipes.save_from_schema({"name": "Old", "keywords": ["Dinner"], "recipeIngredient": ["1 egg"]})
    session = _session(monkeypatch, ToolSession(_answer(fact(0))))
    stored = _save(client, _draft(keywords=["dinner", " Quick  meal ", "dinner"]))
    assert session.complete_json.call_count == 1
    assert stored["facts"][0]["grams"] == 200
    assert stored["nutrition"]["breakdown"][0]["source"] == "table"
    assert stored["nutrition"]["per_serving"]["calories"] > 0
    assert sorted(stored["tags"]) == ["Dinner", "Quick meal"]  # the library's spelling, no duplicate
    assert stored["base_servings"] == 4


def test_facts_from_the_browser_are_ignored(client, monkeypatch):
    forged = {**FLOUR, "facts": fact(0, grams=99999)}
    _session(monkeypatch, ToolSession(_answer(), calls=[]))
    stored = _save(client, _draft(recipeIngredients=[forged], nutrition={"calories": "99999 kcal"}))
    assert stored["facts"][0] is None
    assert "99999" not in json.dumps(stored["nutrition"])


def test_an_edited_line_is_weighed_again_not_given_old_facts(client, monkeypatch):
    session = _session(monkeypatch, ToolSession(_answer(fact(0, grams=500, amount=500))))
    stored = _save(client, _draft(recipeIngredients=[{**FLOUR, "quantity": "500", "raw": "500 g flour"}]))
    assert json.loads(session.complete_json.call_args.args[1])["ingredients"][0]["quantity"] == "500"
    assert stored["facts"][0]["grams"] == 500


def test_a_failed_grounding_saves_without_facts(client, monkeypatch):
    session = _session(monkeypatch, ToolSession([RuntimeError("down")]))
    stored = _save(client, _draft())
    assert session.complete_json.call_count == 1
    assert stored["facts"][0] is None
    assert stored["nutrition"]["breakdown"][0]["source"] != "open_food_facts"  # local table only


def test_no_provider_saves_without_facts(client, monkeypatch):
    def boom(*a, **k):
        raise ai_providers.ProviderConfigError("none")

    monkeypatch.setattr(ai_providers, "AiSession", boom)
    stored = _save(client, _draft())
    assert stored["facts"][0] is None


@pytest.mark.parametrize("servings", [0, None])
def test_unknown_servings_have_no_per_serving_nutrition(client, monkeypatch, servings):
    _session(monkeypatch, ToolSession(_answer(fact(0))))
    stored = _save(client, _draft(servings=servings, recipeYield=""))
    assert stored["facts"][0]["grams"] == 200  # still weighed
    assert not (stored["nutrition"] or {}).get("per_serving")


def test_invent_asks_for_existing_tags_and_canonicalizes_keywords(client, monkeypatch):
    recipes.save_from_schema({"name": "Old", "keywords": ["Dinner"], "recipeIngredient": ["1 egg"]})
    extraction = {
        "is_recipe": True, "rejection_reason": "", "name": "Egg bowl", "description": "", "servings": 2,
        "recipeYield": "2 servings", "datePublished": "", "keywords": ["dinner", "eggs"],
        "recipeIngredients": [{"food": "egg", "quantity": "2", "unit": "", "notes": "", "raw": "2 eggs", "section": ""}],
        "recipeInstructions": [{"text": "Cook.", "section": ""}],
    }
    session = SimpleNamespace(complete_json=Mock(return_value=json.dumps(extraction)))
    monkeypatch.setattr(ai_providers, "AiSession", lambda *a, **k: session)
    draft = souschef.invent(username="dana", on_hand=["egg"])
    payload = json.loads(session.complete_json.call_args.args[1])
    assert payload["existing_tags"] == ["Dinner"]
    assert draft["keywords"] == ["Dinner", "eggs"]
    assert draft["servings"] == 2


# ===== Review findings: one path for every draft shape, local-only fallback, strict servings =====

SUGAR = {"food": "sugar", "quantity": "1", "unit": "tbsp", "notes": "", "raw": "1 tbsp sugar", "section": ""}
BOTH = _answer(fact(0), fact(1, food_en="sugar", grams=15))


def _import_like(monkeypatch, rows, **recipe):
    """The import's last steps over the model's rows: postprocess, ground, store with the facts."""
    import chef

    session = _session(monkeypatch, ToolSession(BOTH, calls=[]))
    data = chef.postprocess_recipe({"name": "Flatbread", "servings": 4, "recipeYield": "4 servings",
                                    "recipeIngredients": rows, "recipeInstructions": [{"text": "Mix."}],
                                    **recipe}, "")
    chef.ground_recipe(data, session)
    recipe_id = recipes.save_from_schema(data, trusted_facts=True)
    return recipe_id, json.loads(session.complete_json.call_args.args[1])["ingredients"]


def _outcome(recipe_id):
    stored = recipes.get_recipe(recipe_id)
    with db.connect() as conn:
        facts = [facts_from_row(dict(r)) for r in conn.execute(
            "SELECT * FROM recipe_ingredients WHERE recipe_id = ? ORDER BY position", (recipe_id,))]
    n = stored["nutrition"]
    return facts, n["per_serving"], n["coverage"]


@pytest.mark.parametrize("shape", ["raw-only rows", "recipeIngredient strings"])
def test_editor_and_plain_list_drafts_end_like_the_import(client, monkeypatch, shape):
    expected_id, expected_rows = _import_like(monkeypatch, [dict(FLOUR), dict(SUGAR)])
    expected = _outcome(expected_id)
    assert expected[2] == 1 and expected[1]["calories"] > 0
    if shape == "raw-only rows":
        draft = _draft(recipeIngredients=[{"food": "", "raw": "200 g flour", "section": ""},
                                          {"food": "", "raw": "1 tbsp sugar", "section": ""}])
    else:
        draft = _draft(recipeIngredients=[], recipeIngredient=["200 g flour", "1 tbsp sugar"])
    session = _session(monkeypatch, ToolSession(BOTH, calls=[]))
    res = client.post(URL, json={"draft": draft}, headers=H)
    assert res.status_code == 201, res.get_json()
    assert json.loads(session.complete_json.call_args.args[1])["ingredients"] == expected_rows
    assert _outcome(res.get_json()["id"]) == expected


@pytest.fixture
def off_searches(monkeypatch):
    searched = []
    monkeypatch.setattr(nutrition, "_lookup_enabled", lambda: True)
    monkeypatch.setattr(nutrition, "_off_budget", SimpleNamespace(take=lambda: searched.append(1) and False))
    nutrition._off_cache[nutrition._fold_food("unobtainium paste")] = (300, 0, 0, 0, 0, 0, 0, 0)
    yield searched
    nutrition._off_cache.clear()


@pytest.mark.parametrize("outcome", ["no provider", "failure", "timeout"])
def test_the_fallback_never_reaches_open_food_facts_or_its_cache(client, monkeypatch, off_searches, outcome):
    from ai_providers import DeadlineExceeded

    if outcome == "no provider":
        def boom(*a, **k):
            raise ai_providers.ProviderConfigError("none")
        monkeypatch.setattr(ai_providers, "AiSession", boom)
    else:
        error = RuntimeError("down") if outcome == "failure" else DeadlineExceeded("late")
        _session(monkeypatch, ToolSession(error, calls=[]))
    paste = {"food": "unobtainium paste", "quantity": "100", "unit": "g", "notes": "",
             "raw": "100 g unobtainium paste", "section": ""}
    stored = _save(client, _draft(recipeIngredients=[dict(FLOUR), paste]))
    assert off_searches == []
    assert stored["nutrition"]["breakdown"][1].get("source") != "open_food_facts"
    assert stored["nutrition"]["per_serving"]["calories"] == 182  # the flour alone: no cached 300 kcal / 100 g


@pytest.mark.parametrize("given", [2.5, "7", 51, 0, True, None, [4], 4.0])
def test_servings_the_model_could_not_have_given_are_unknown(client, monkeypatch, given):
    _session(monkeypatch, ToolSession(_answer(fact(0))))
    stored = _save(client, _draft(servings=given, recipeYield="9 servings"))
    assert stored["base_servings"] in (None, 0)
    assert not (stored["nutrition"] or {}).get("per_serving")


def test_a_valid_servings_count_is_kept_and_a_retyped_yield_is_read_as_the_user_wrote_it(client, monkeypatch):
    _session(monkeypatch, ToolSession(_answer(fact(0))))
    assert _save(client, _draft(servings=6))["base_servings"] == 6
    retyped = _draft(recipeYield="Serves 3")
    del retyped["servings"]  # the editor drops it when the user retypes the yield
    assert _save(client, retyped)["base_servings"] == 3


def test_only_known_draft_fields_are_stored(client, monkeypatch):
    _session(monkeypatch, ToolSession(_answer(fact(0))))
    row = {**FLOUR, "facts": fact(0, grams=99999), "evil": "x", "optional": True, "position": 9}
    stored = _save(client, _draft(
        recipeIngredients=[row], facts=[1], nutrition={"calories": "99999 kcal"}, tags=["sneaky"],
        recipeCategory="Hacked", recipeCuisine="Hacked", keywords=["Dinner", None, 7, "Quick"],
        recipeInstructions=[{"text": "Mix.", "section": "", "facts": 1, "start_s": 5}, 5, None], extra="x"))
    assert sorted(stored["tags"]) == ["Dinner", "Quick"]
    assert stored["steps"][0]["text"] == "Mix."
    with db.connect() as conn:
        schema = conn.execute("SELECT schema_json, category, cuisine FROM recipes WHERE id = ?",
                              (stored["id"],)).fetchone()
    text = schema["schema_json"]
    for banned in ("99999", "sneaky", "Hacked", "facts", "evil", "extra", "tags"):
        assert banned not in text
    assert (schema["category"], schema["cuisine"]) == ("", "")
    assert [bool(i["optional"]) for i in stored["ingredients"]] == [True]


def test_the_save_has_a_60_second_grounding_deadline(client, monkeypatch):
    session = _session(monkeypatch, ToolSession(_answer(fact(0)), calls=[]))
    _save(client, _draft())
    assert session.run_kwargs["deadline"] - session.complete_json.call_args.kwargs["deadline"] < 0
    assert session.complete_json.call_args.kwargs["deadline"] - session.run_kwargs["deadline"] == pytest.approx(20)


def test_a_replayed_save_returns_the_first_recipe_without_a_duplicate(client, monkeypatch):
    session = _session(monkeypatch, ToolSession(_answer(fact(0))))
    headers = {**H, "Idempotency-Key": "draft-save-0001"}
    first = client.post(URL, json={"draft": _draft()}, headers=headers)
    again = client.post(URL, json={"draft": _draft()}, headers=headers)
    assert first.status_code == again.status_code == 201
    assert again.get_json() == first.get_json()
    assert again.headers["Idempotent-Replayed"] == "true"
    assert session.complete_json.call_count == 1
    assert recipes.list_recipes()["total"] == 1
    other = client.post(URL, json={"draft": _draft()}, headers={**H, "Idempotency-Key": "draft-save-0002"})
    assert other.get_json() != first.get_json()
    bad = client.post(URL, json={"draft": _draft()}, headers={**H, "Idempotency-Key": "x"})
    assert bad.status_code == 400


def test_a_failed_save_frees_its_key_and_a_busy_one_answers_429_with_retry_after(client, monkeypatch):
    _session(monkeypatch, ToolSession(_answer(fact(0))))
    headers = {**H, "Idempotency-Key": "draft-save-0003"}
    bad = client.post(URL, json={"draft": {"name": "No rows"}}, headers=headers)
    assert bad.status_code == 400  # nothing to store
    souschef_api._busy.add("dana")
    try:
        busy = client.post(URL, json={"draft": _draft()}, headers=headers)
    finally:
        souschef_api._busy.discard("dana")
    assert busy.status_code == 429 and busy.headers["Retry-After"] == "5"
    ok = client.post(URL, json={"draft": _draft()}, headers=headers)  # the key was released
    assert ok.status_code == 201


def test_a_save_key_belongs_to_the_account_not_the_username(client, monkeypatch):
    """A freed username taken by a new account must not replay the old account's save."""
    session = _session(monkeypatch, ToolSession(_answer(fact(0))))
    account = {"id": "account-1"}
    monkeypatch.setattr(web, "_current_account", lambda: account["id"])
    headers = {**H, "Idempotency-Key": "draft-save-0009"}
    first = client.post(URL, json={"draft": _draft()}, headers=headers)
    account["id"] = "account-2"
    second = client.post(URL, json={"draft": _draft()}, headers=headers)
    assert first.status_code == second.status_code == 201
    assert "Idempotent-Replayed" not in second.headers
    assert second.get_json() != first.get_json()
    assert session.complete_json.call_count == 2
