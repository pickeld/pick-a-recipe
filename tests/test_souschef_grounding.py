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
