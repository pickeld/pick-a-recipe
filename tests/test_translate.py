"""On-demand recipe translation: words only, stored per language, stale after edits."""

import os
import sys
import textwrap
import unittest

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, 'ui'))

from kitchen import db, images, recipes, souschef, translate  # noqa: E402

from app_harness import result as _result, run as _run  # noqa: E402


@pytest.fixture
def kitchen(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_FILE", str(tmp_path / "test.db"))
    monkeypatch.setattr(db, "IMAGES_DIR", str(tmp_path / "images"))
    monkeypatch.setattr(images, "IMAGES_DIR", str(tmp_path / "images"))
    monkeypatch.setattr(db, "_initialized_for", None)
    db.migrate()
    return tmp_path


def _recipe():
    return recipes.save_from_schema({
        "name": "Shakshuka", "description": "Eggs in tomato sauce",
        "recipeYield": "2",
        "recipeIngredient": ["4 eggs", "400 g tomatoes, crushed"],
        "recipeInstructions": [
            {"@type": "HowToStep", "text": "Simmer the tomatoes 10 minutes."},
            {"@type": "HowToStep", "text": "Crack in the eggs and cover."},
        ],
    }, source_kind="manual")


HEBREW = {
    "name": "שקשוקה", "description": "ביצים ברוטב עגבניות",
    "ingredients": [
        {"food": "ביצים", "notes": "", "section": ""},
        {"food": "עגבניות", "notes": "מרוסקות", "section": ""},
    ],
    "steps": [
        {"text": "לבשל את העגבניות 10 דקות.", "section": ""},
        {"text": "לשבור פנימה את הביצים ולכסות.", "section": ""},
    ],
}


def _fake(answer, seen=None):
    def ask(system, payload, model):
        if seen is not None:
            seen.append((system, payload))
        return model.model_validate(answer)
    return ask


def test_translates_words_only_and_keeps_the_original(kitchen, monkeypatch):
    rid = _recipe()
    seen = []
    monkeypatch.setattr(souschef, "_ask", _fake(HEBREW, seen))
    out = translate.translate(rid, "he")
    system, payload = seen[0]
    assert "Hebrew" in system
    # Quantities and units are never sent.
    assert payload["ingredients"] == [
        {"food": "eggs", "notes": "", "section": ""},
        {"food": "tomatoes", "notes": "crushed", "section": ""},
    ]
    assert "400" not in str(payload["ingredients"])
    assert out["lang"] == "he" and out["dir"] == "rtl" and out["stale"] is False
    assert out["ingredients"][1] == {"food": "עגבניות", "notes": "מרוסקות", "section": ""}
    assert out["steps"][0]["text"] == "לבשל את העגבניות 10 דקות."
    original = recipes.get_recipe(rid, servings=4)
    assert original["name"] == "Shakshuka"
    assert original["ingredients"][1]["amount"] == 800
    assert translate.get_translation(rid, "he")["name"] == "שקשוקה"
    assert translate.list_translations(rid) == [
        {"lang": "he", "stale": False, "updated_at": out["updated_at"]},
    ]


def test_edit_makes_it_stale_and_redo_replaces_it(kitchen, monkeypatch):
    rid = _recipe()
    monkeypatch.setattr(souschef, "_ask", _fake(HEBREW))
    translate.translate(rid, "he")
    recipes.update_recipe(rid, {"name": "Green shakshuka"})
    assert translate.get_translation(rid, "he")["stale"] is True
    # Quantity-only edits don't change the words, so the translation stays fresh.
    recipes.update_recipe(rid, {"name": "Shakshuka"})
    recipes.update_recipe(rid, {"servings": 6})
    assert translate.get_translation(rid, "he")["stale"] is False
    translate.translate(rid, "he")
    with db.connect() as conn:
        assert conn.execute("SELECT COUNT(*) FROM recipe_translations").fetchone()[0] == 1
    translate.delete_translation(rid, "he")
    assert translate.list_translations(rid) == []
    recipes.delete_recipe(rid)


def test_rejects_a_changed_shape_and_unknown_languages(kitchen, monkeypatch):
    rid = _recipe()
    short = {**HEBREW, "steps": HEBREW["steps"][:1]}
    monkeypatch.setattr(souschef, "_ask", _fake(short))
    with pytest.raises(souschef.SousChefUnavailable):
        translate.translate(rid, "he")
    with pytest.raises(recipes.RecipeNotFound):
        translate.get_translation(rid, "he")
    with pytest.raises(recipes.RecipeInvalid):
        translate.translate(rid, "xx")
    with pytest.raises(recipes.RecipeNotFound):
        translate.translate("missing", "he")


def test_deleting_the_recipe_drops_its_translations(kitchen, monkeypatch):
    rid = _recipe()
    monkeypatch.setattr(souschef, "_ask", _fake(HEBREW))
    translate.translate(rid, "he")
    recipes.delete_recipe(rid)
    with db.connect() as conn:
        assert conn.execute("SELECT COUNT(*) FROM recipe_translations").fetchone()[0] == 0


_SCRIPT = """
    import database, passwords
    from app import app
    from kitchen import souschef
    app.config['TESTING'] = True
    database.claim_first_local_admin('boss', passwords.hash_password('a properly long passphrase'))
    client = app.test_client()
    assert client.post('/auth/local/login', json={'username': 'boss',
                       'password': 'a properly long passphrase'}).status_code == 200
    rid = client.post('/api/kitchen/recipes', json={
        'name': 'Toast', 'ingredients': ['1 slice bread'], 'steps': ['Toast it.'],
    }).get_json()['id']
    out = {}

    def unavailable(*a, **k):
        raise souschef.SousChefUnavailable('No AI provider is configured')
    souschef._ask = unavailable
    out['no_ai'] = client.post(f'/api/kitchen/recipes/{rid}/translations', json={'lang': 'he'}).status_code
    out['bad_lang'] = client.post(f'/api/kitchen/recipes/{rid}/translations', json={'lang': 'xx'}).status_code

    def ask(system, payload, model):
        return model.model_validate({'name': 'טוסט', 'description': '',
            'ingredients': [{'food': 'לחם', 'notes': '', 'section': ''}],
            'steps': [{'text': 'לקלות ב-200 מעלות צלזיוס.', 'section': ''}]})
    souschef._ask = ask
    made = client.post(f'/api/kitchen/recipes/{rid}/translations', json={'lang': 'he'})
    out['made'] = made.status_code
    out['made_name'] = made.get_json()['name']
    out['got'] = client.get(f'/api/kitchen/recipes/{rid}/translations/he').get_json()['dir']
    out['us_step'] = client.get(f'/api/kitchen/recipes/{rid}/translations/he?units=us').get_json()['steps'][0]['text']
    out['metric_step'] = client.get(f'/api/kitchen/recipes/{rid}/translations/he?units=metric').get_json()['steps'][0]['text']
    out['bad_units'] = client.get(f'/api/kitchen/recipes/{rid}/translations/he?units=kelvin').status_code
    out['stored_step'] = client.get(f'/api/kitchen/recipes/{rid}/translations/he').get_json()['steps'][0]['text']
    out['us_stale'] = client.get(f'/api/kitchen/recipes/{rid}/translations/he?units=us').get_json()['stale']
    out['listed'] = client.get(f'/api/kitchen/recipes/{rid}').get_json()['translations'][0]['lang']
    out['missing'] = client.get(f'/api/kitchen/recipes/{rid}/translations/en').status_code
    out['deleted'] = client.delete(f'/api/kitchen/recipes/{rid}/translations/he').status_code
    out['anon'] = app.test_client().get(f'/api/kitchen/recipes/{rid}/translations/he').status_code
    emit(**out)
"""


class TestTranslateHttp(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.res = _result(_run(textwrap.dedent(_SCRIPT), AUTH_MODE='local', KITCHEN_BACKFILL='false'))

    def test_endpoints(self):
        r = self.res
        self.assertEqual(r['no_ai'], 503)
        self.assertEqual(r['bad_lang'], 400)
        self.assertEqual(r['made'], 200)
        self.assertEqual(r['made_name'], 'טוסט')
        self.assertEqual(r['got'], 'rtl')
        self.assertEqual(r['listed'], 'he')
        self.assertEqual(r['missing'], 404)
        self.assertEqual(r['deleted'], 200)
        self.assertEqual(r['anon'], 401)

    def test_translation_units_preserve_stored_words(self):
        r = self.res
        self.assertEqual(r['us_step'], 'לקלות ב-390 מעלות פרנהייט.')
        self.assertEqual(r['metric_step'], 'לקלות ב-200 מעלות צלזיוס.')
        self.assertEqual(r['bad_units'], 400)
        # Reading a projection never rewrites the stored translation or makes it stale.
        self.assertEqual(r['stored_step'], 'לקלות ב-200 מעלות צלזיוס.')
        self.assertIs(r['us_stale'], False)
