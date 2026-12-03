"""Kosher tagging: the classifier's rules, storage, override, filter and planner field."""

import os
import sqlite3
import sys
import textwrap
import unittest

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, 'ui'))

from kitchen import db, images, kosher  # noqa: E402

from app_harness import result as _result, run as _run  # noqa: E402


@pytest.mark.parametrize("text,expected", [
    ("chicken breast", "meat"), ("ground beef", "meat"), ("chicken stock", "meat"), ("pepperoni", "meat"),
    ("חזה עוף", "meat"), ("ציר עוף", "meat"), ("minced beef", "meat"),
    ("butter", "dairy"), ("heavy cream", "dairy"), ("parmesan", "dairy"), ("buttermilk", "dairy"),
    ("חמאה", "dairy"), ("גבינה צהובה", "dairy"), ("שמנת", "dairy"), ("חמאת שום", "dairy"),
    # Fish and eggs are parve; so are plant foods with animal-sounding names.
    ("salmon fillet", "parve"), ("2 large eggs", "parve"), ("ביצים", "parve"), ("חלבונים", "parve"),
    ("coconut milk", "parve"), ("peanut butter", "parve"), ("eggplant", "parve"), ("חמאת בוטנים", "parve"),
    ("olive oil", "parve"), ("flour", "parve"), ("minced garlic", "parve"), ("טחינה", "parve"),
    # Unsure is unknown, never parve.
    ("margarine", "unknown"), ("מרגרינה", "unknown"), ("vegan butter", "unknown"),
    ("whipping cream", "unknown"), ("שמנת מתוקה", "unknown"), ("non-dairy creamer", "unknown"),
    ("vegetable broth", "unknown"), ("bread", "unknown"), ("dark chocolate", "unknown"),
    ("pesto", "unknown"), ("hamburger buns", "unknown"), ("vegan chicken", "unknown"),
    ("parve margarine", "unknown"), ("", "unknown"),
])
def test_classify_ingredient(text, expected):
    assert kosher.classify_ingredient(text) == expected


def _ings(*foods):
    return [{"food": f, "notes": ""} for f in foods]


def test_recipe_rules():
    assert kosher.classify([]) == "unknown"
    assert kosher.classify(_ings("chicken", "butter")) == "mixed"
    assert kosher.classify(_ings("chicken", "salt", "bread")) == "meat"
    assert kosher.classify(_ings("cheese", "margarine")) == "dairy"
    assert kosher.classify(_ings("salt", "eggs", "salmon")) == "parve"
    assert kosher.classify(_ings("salt", "bread")) == "unknown"
    # Notes count: "cream, non-dairy" is not dairy cream.
    assert kosher.classify([{"food": "cream", "notes": "non-dairy"}]) == "unknown"


def test_payload_marks_source():
    assert kosher.payload("meat", None) == {"value": "meat", "source": "suggested", "suggested": "meat"}
    assert kosher.payload("meat", "parve")["source"] == "user"
    assert kosher.payload(None, None)["value"] == "unknown"


@pytest.fixture
def kitchen(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_FILE", str(tmp_path / "test.db"))
    monkeypatch.setattr(db, "IMAGES_DIR", str(tmp_path / "images"))
    monkeypatch.setattr(images, "IMAGES_DIR", str(tmp_path / "images"))
    monkeypatch.setattr(db, "_initialized_for", None)
    db.migrate()
    return tmp_path


def _save(name, ingredients):
    from kitchen import recipes
    return recipes.save_from_schema({
        "name": name, "recipeIngredient": ingredients,
        "recipeInstructions": [{"@type": "HowToStep", "text": "Cook."}],
    }, source_kind="manual")


def test_columns_are_nullable_and_added_idempotently(kitchen, monkeypatch):
    monkeypatch.setattr(db, "_initialized_for", None)
    db.migrate()
    with db.connect() as conn:
        cols = {r["name"]: r for r in conn.execute("PRAGMA table_info(recipes)")}
    assert cols["kosher_auto"]["notnull"] == 0 and cols["kosher_override"]["notnull"] == 0


def test_save_edit_override_and_filter(kitchen):
    from kitchen import recipes
    steak = _save("Steak", ["1 beef steak", "salt"])
    pasta = _save("Cheese pasta", ["200 g pasta", "100 g parmesan"])
    salad = _save("Salad", ["1 cucumber", "2 tomatoes", "1 tbsp olive oil"])
    assert recipes.get_recipe(steak)["kosher"] == {
        "value": "meat", "source": "suggested", "suggested": "meat",
        "because": {"meat": ["beef steak"], "dairy": [], "unknown": []},
    }
    assert recipes.get_recipe(salad)["kosher"]["value"] == "parve"

    recipes.update_recipe(salad, {"ingredients": ["1 cucumber", "50 g feta"]})
    assert recipes.get_recipe(salad)["kosher"]["value"] == "dairy"

    recipes.set_kosher(pasta, "parve")
    got = recipes.get_recipe(pasta)["kosher"]
    assert (got["value"], got["source"], got["suggested"]) == ("parve", "user", "dairy")
    # An ingredient edit keeps the user's value and refreshes the suggestion.
    recipes.update_recipe(pasta, {"ingredients": ["200 g pasta", "1 chicken breast"]})
    got = recipes.get_recipe(pasta)["kosher"]
    assert (got["value"], got["suggested"]) == ("parve", "meat")

    ids = lambda value: {i["id"] for i in recipes.list_recipes(kosher_value=value)["items"]}  # noqa: E731
    assert ids("meat") == {steak}
    assert ids("parve") == {pasta}
    assert ids("dairy") == {salad}
    listed = {i["id"]: i["kosher"] for i in recipes.list_recipes()["items"]}
    assert listed[pasta]["source"] == "user"

    recipes.set_kosher(pasta, None)
    assert recipes.get_recipe(pasta)["kosher"]["source"] == "suggested"
    with pytest.raises(recipes.RecipeInvalid):
        recipes.set_kosher(pasta, "mixed")
    with pytest.raises(recipes.RecipeNotFound):
        recipes.set_kosher("nope", "meat")


def test_backfill_is_lazy_and_rerunnable(kitchen):
    from kitchen import recipes
    steak = _save("Steak", ["1 beef steak"])
    recipes.set_kosher(steak, "parve")
    with db.connect() as conn:
        conn.execute("UPDATE recipes SET kosher_auto = NULL")
        conn.commit()
    assert kosher.backfill() == 1
    assert kosher.backfill() == 0
    # New rules recompute every suggestion but keep the override.
    with db.connect() as conn:
        conn.execute("UPDATE kitchen_meta SET value = 'old' WHERE key = 'kosher_rules'")
        conn.execute("UPDATE recipes SET kosher_auto = 'dairy'")
        conn.commit()
    got = recipes.list_recipes()["items"][0]["kosher"]
    assert (got["value"], got["suggested"]) == ("parve", "meat")


def test_plan_entries_carry_kosher(kitchen):
    from kitchen import mealplan
    steak = _save("Steak", ["1 beef steak"])
    mealplan.add_entry(plan_date="2026-11-03", slot="dinner", recipe_id=steak)
    mealplan.add_entry(plan_date="2026-11-03", slot="dinner", title="Leftovers")
    kinds = [e["kosher"] for e in mealplan.list_entries("2026-11-03", "2026-11-03")]
    assert kinds == ["meat", None]


def test_existing_v1_database_upgrades(tmp_path, monkeypatch):
    path = str(tmp_path / "old.db")
    monkeypatch.setattr(db, "DB_FILE", path)
    monkeypatch.setattr(db, "IMAGES_DIR", str(tmp_path / "images"))
    monkeypatch.setattr(db, "_initialized_for", None)
    monkeypatch.setattr(db, "ADDED_COLUMNS", [c for c in db.ADDED_COLUMNS if not c[1].startswith("kosher_")])
    db.migrate()
    with sqlite3.connect(path) as conn:
        conn.execute("INSERT INTO recipes(id, slug, name) VALUES ('r1', 'r1', 'Old')")
        conn.execute("INSERT INTO recipe_ingredients(recipe_id, position, food) VALUES ('r1', 0, 'butter')")
    monkeypatch.undo()
    monkeypatch.setattr(db, "DB_FILE", path)
    monkeypatch.setattr(db, "IMAGES_DIR", str(tmp_path / "images"))
    monkeypatch.setattr(db, "_initialized_for", None)
    db.migrate()
    from kitchen import recipes
    assert recipes.get_recipe("r1")["kosher"]["value"] == "dairy"


_SCRIPT = """
    import database, passwords
    from app import app
    app.config['TESTING'] = True
    database.claim_first_local_admin('boss', passwords.hash_password('a properly long passphrase'))
    client = app.test_client()
    assert client.post('/auth/local/login', json={'username': 'boss',
                       'password': 'a properly long passphrase'}).status_code == 200
    rid = client.post('/api/kitchen/recipes', json={
        'name': 'Steak', 'ingredients': ['1 beef steak'], 'steps': ['Grill.'],
    }).get_json()['id']
    out = {}
    out['set'] = client.put(f'/api/kitchen/recipes/{rid}/kosher', json={'value': 'parve'}).get_json()['kosher']
    out['bad'] = client.put(f'/api/kitchen/recipes/{rid}/kosher', json={'value': 'mixed'}).status_code
    out['filtered'] = client.get('/api/kitchen/recipes?kosher=parve').get_json()['total']
    out['cleared'] = client.put(f'/api/kitchen/recipes/{rid}/kosher', json={'value': None}).get_json()['kosher']['source']
    out['anon'] = app.test_client().put(f'/api/kitchen/recipes/{rid}/kosher', json={'value': 'meat'}).status_code
    emit(**out)
"""


class TestKosherHttp(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.res = _result(_run(textwrap.dedent(_SCRIPT), AUTH_MODE='local', KITCHEN_BACKFILL='false'))

    def test_override_endpoint(self):
        self.assertEqual(self.res['set']['value'], 'parve')
        self.assertEqual(self.res['set']['source'], 'user')
        self.assertEqual(self.res['set']['suggested'], 'meat')
        self.assertEqual(self.res['bad'], 400)
        self.assertEqual(self.res['filtered'], 1)
        self.assertEqual(self.res['cleared'], 'suggested')
        self.assertEqual(self.res['anon'], 401)
