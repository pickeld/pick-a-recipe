"""Per-ingredient facts in the library: storage, the API, exports and nutrition."""

import json
import os
import sqlite3
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import nutrition  # noqa: E402
from kitchen import db, images, recipes  # noqa: E402

FLOUR = {"kcal": 364, "protein_g": 10.3, "fat_g": 1, "carbs_g": 76.3, "fiber_g": 2.7,
         "sugar_g": 0.3, "sodium_mg": 2, "cholesterol_mg": 0}
EMPTY = {k: 0 for k in FLOUR}


def fact(**changes):
    out = {"amount": 200, "amount_max": 0, "unit": "g", "grams": 200, "grams_basis": "stated",
           "food_en": "wheat flour", "per_100g": dict(FLOUR), "nutrition_source": "table"}
    out.update(changes)
    return out


# ===== Library =====

@pytest.fixture
def kitchen(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_FILE", str(tmp_path / "test.db"))
    monkeypatch.setattr(db, "IMAGES_DIR", str(tmp_path / "images"))
    monkeypatch.setattr(images, "IMAGES_DIR", str(tmp_path / "images"))
    monkeypatch.setattr(db, "_initialized_for", None)
    monkeypatch.setattr(nutrition, "_lookup_enabled", lambda: False)
    nutrition._off_cache.clear()
    db.migrate()
    return tmp_path


CHEESE = fact(amount=200, unit="none", grams=200, grams_basis="estimated", food_en="cheese",
              nutrition_source="estimate", per_100g={**FLOUR, "kcal": 300, "protein_g": 20, "fat_g": 25, "carbs_g": 2})
SUGAR = fact(amount=1, unit="piece", grams=250, grams_basis="package", food_en="sugar",
             nutrition_source="table", per_100g={**EMPTY, "kcal": 387, "carbs_g": 100, "sugar_g": 100})


def _schema(servings=4):
    rows = [
        {"food": "קמח", "quantity": "200", "unit": "g", "notes": "", "raw": "200 g קמח", "facts": fact()},
        {"food": "כבינה", "quantity": "200", "unit": "", "notes": "", "raw": "200 כבינה", "facts": CHEESE},
        {"food": "sugar", "quantity": "1", "unit": "package", "notes": "", "raw": "1 package sugar", "facts": SUGAR},
        {"food": "וניל", "quantity": "1", "unit": "tsp", "notes": "", "raw": "1 tsp וניל"},
    ]
    return {"name": "עוגה", "servings": servings, "recipeIngredients": rows,
            "recipeInstructions": [{"text": "מערבבים."}]}


def _save(schema=None, **kw):
    return recipes.save_from_schema(schema or _schema(), trusted_facts=True, **kw)


def _grams(recipe_id):
    with db.connect() as conn:
        return [r[0] for r in conn.execute(
            "SELECT grams FROM recipe_ingredients WHERE recipe_id = ? ORDER BY position", (recipe_id,))]


def test_saved_facts_drive_the_nutrition_and_the_payload(kitchen):
    got = recipes.get_recipe(_save())["nutrition"]
    # 200 g flour (728) + 200 g cheese (600) + a 250 g package of sugar (967.5) + vanilla.
    assert got["total"]["calories"] > 2295 and got["servings"] == 4
    assert got["per_serving"]["calories"] == pytest.approx(got["total"]["calories"] / 4, abs=0.2)
    assert got["coverage"] > 0.99 and got["estimated"] == 1 and got["looked_up"] >= 2
    line = got["breakdown"][1]
    assert (line["grams"], line["kcal"], line["source"], line["grams_basis"]) == (200, 600, "estimate", "estimated")


def test_facts_are_stored_in_columns_and_not_in_the_document(kitchen):
    recipe_id = _save()
    with db.connect() as conn:
        stored = conn.execute("SELECT * FROM recipe_ingredients WHERE recipe_id = ? ORDER BY position",
                              (recipe_id,)).fetchall()
        document = json.loads(conn.execute("SELECT schema_json FROM recipes WHERE id = ?",
                                           (recipe_id,)).fetchone()[0])
    assert stored[1]["food_en"] == "cheese" and stored[1]["unit_code"] == "none"
    assert json.loads(stored[0]["per_100g"])["kcal"] == 364
    assert all("facts" not in r for r in document["recipeIngredients"])


def test_the_api_total_is_the_stored_sum_not_rebuilt_from_rounded_servings(kitchen):
    # 4.9 kcal for the whole recipe over 100 servings: 0.049 per serving rounds to 0.0.
    schema = {"name": "Crumb", "servings": 100, "recipeInstructions": ["x"], "recipeIngredients": [
        {"food": "salt", "quantity": "100", "unit": "g", "raw": "100 g salt", "facts": fact(
            amount=100, grams=100, per_100g={**EMPTY, "kcal": 4.9}, food_en="salt")}]}
    recipe_id = _save(schema)
    got = recipes.get_recipe(recipe_id)["nutrition"]
    assert got["total"]["calories"] == 4.9 and got["per_serving"]["calories"] == 0
    scaled = recipes.get_recipe(recipe_id, servings=50)["nutrition"]
    assert scaled["total"]["calories"] == pytest.approx(2.5, abs=0.06)
    assert scaled["per_serving"]["calories"] == 0


def test_unknown_servings_keep_the_total_and_report_no_per_serving(kitchen):
    recipe_id = _save(_schema(servings=0))
    got = recipes.get_recipe(recipe_id)["nutrition"]
    assert got["servings"] is None and got["per_serving"] == {}
    assert got["total"]["calories"] > 2295


def test_json_export_has_no_nutrition_without_servings_and_real_figures_with_them(kitchen):
    unknown = recipes.recipe_to_schema(_save(_schema(servings=0)))
    assert "nutrition" not in unknown
    known = recipes.recipe_to_schema(_save(_schema(servings=4)))
    assert known["nutrition"]["calories"] != "0 kcal" and int(known["nutrition"]["calories"].split()[0]) > 500


def test_facts_from_a_client_are_never_kept(kitchen):
    row_ = {"food": "flour", "quantity": "200", "unit": "g", "facts": fact()}
    assert recipes.normalize_ingredient(row_, 0)["facts"] is None
    assert recipes.normalize_ingredient(row_, 0, trusted_facts=True)["facts"]["grams"] == 200
    # Even a valid fact on a schema from the browser is dropped; a bad one never gets in.
    recipe_id = recipes.save_from_schema(_schema())
    assert _grams(recipe_id) == [None] * 4
    bad = _schema()
    bad["recipeIngredients"][0]["facts"] = fact(grams=10**9)
    assert _grams(_save(bad))[0] is None


def test_a_servings_edit_keeps_the_facts_and_rescales_per_serving(kitchen):
    recipe_id = _save()
    before = recipes.get_recipe(recipe_id)["nutrition"]
    recipes.update_recipe(recipe_id, {"servings": 8})
    after = recipes.get_recipe(recipe_id)["nutrition"]
    assert after["total"]["calories"] == pytest.approx(before["total"]["calories"], abs=0.5)
    assert after["per_serving"]["calories"] == pytest.approx(before["per_serving"]["calories"] / 2, abs=0.5)
    assert after["breakdown"][1]["source"] == "estimate"


def test_the_new_columns_are_added_to_an_old_database(tmp_path, monkeypatch):
    """A database from before the facts has the old tables: migrate() adds the columns and old rows still read."""
    old = str(tmp_path / "old.db")
    monkeypatch.setattr(db, "DB_FILE", old)
    monkeypatch.setattr(db, "IMAGES_DIR", str(tmp_path / "images"))
    monkeypatch.setattr(db, "_initialized_for", None)
    monkeypatch.setattr(nutrition, "_lookup_enabled", lambda: False)
    db.migrate()
    with sqlite3.connect(old) as conn:
        for table, added in (("recipe_ingredients", ("grams", "grams_basis", "food_en", "per_100g",
                                                     "nutrition_source", "unit_code", "fact_amount", "fact_amount_max")),
                             ("recipe_nutrition", ("coverage", "looked_up", "estimated"))):
            for column in added:
                conn.execute(f"ALTER TABLE {table} DROP COLUMN {column}")
    monkeypatch.setattr(db, "_initialized_for", None)
    db.migrate()
    with sqlite3.connect(old) as conn:
        assert {"grams", "per_100g", "fact_amount_max"} <= {r[1] for r in conn.execute("PRAGMA table_info(recipe_ingredients)")}
        assert {"coverage", "looked_up", "estimated"} <= {r[1] for r in conn.execute("PRAGMA table_info(recipe_nutrition)")}
    recipe_id = _save()
    assert recipes.get_recipe(recipe_id)["nutrition"]["servings"] == 4


def test_manual_nutrition_follows_the_current_serving_count(kitchen):
    """Pinned at 100 kcal a serving for 4, then edited to 8 servings: the total is 800, not 400."""
    recipe_id = _save()
    recipes.set_manual_nutrition(recipe_id, {"calories": 100})
    assert recipes.get_recipe(recipe_id)["nutrition"]["total"]["calories"] == 400
    recipes.update_recipe(recipe_id, {"servings": 8})
    got = recipes.get_recipe(recipe_id)["nutrition"]
    assert (got["per_serving"]["calories"], got["total"]["calories"], got["servings"]) == (100, 800, 8)
    twelve = recipes.get_recipe(recipe_id, servings=12)["nutrition"]
    assert (twelve["per_serving"]["calories"], twelve["total"]["calories"]) == (100, 1200)
    recipes.update_recipe(recipe_id, {"servings": 0})
    unknown = recipes.get_recipe(recipe_id)["nutrition"]
    assert unknown["per_serving"]["calories"] == 100 and unknown["total"] == {}


def test_computed_nutrition_keeps_its_stored_total_on_a_servings_edit(kitchen):
    recipe_id = _save()
    total = recipes.get_recipe(recipe_id)["nutrition"]["total"]["calories"]
    recipes.update_recipe(recipe_id, {"servings": 8})
    assert recipes.get_recipe(recipe_id)["nutrition"]["total"]["calories"] == total
    assert recipes.get_recipe(recipe_id, servings=16)["nutrition"]["total"]["calories"] == pytest.approx(total * 2, abs=0.1)


def _legacy_nutrition(recipe_id):
    """An automatic row from before 4a1 for a recipe without servings: the whole recipe as one serving."""
    whole = {"calories": 2300.0, "protein": 40.0}
    with db.connect() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO recipe_nutrition(recipe_id, per_serving, total, matched, usable, servings,"
            " source, breakdown) VALUES (?, ?, ?, 3, 4, 1, 'auto', '[]')",
            (recipe_id, json.dumps(whole), json.dumps(whole)))
        conn.commit()


def test_a_legacy_automatic_row_without_servings_has_no_per_serving_figures(kitchen):
    recipe_id = _save(_schema(servings=0))
    _legacy_nutrition(recipe_id)
    got = recipes.get_recipe(recipe_id)["nutrition"]
    assert got["per_serving"] == {} and got["servings"] is None
    assert got["total"]["calories"] == 2300
    assert "nutrition" not in recipes.recipe_to_schema(recipe_id)
    listed = recipes.list_recipes()["items"]
    assert [i["calories"] for i in listed if i["id"] == recipe_id] == [None]
    from kitchen import mealplan
    mealplan.add_entry(plan_date="2026-12-09", slot="dinner", recipe_id=recipe_id)
    assert [e["per_serving"] for e in mealplan.list_entries("2026-12-09", "2026-12-09")] == [None]


def test_manual_nutrition_without_servings_is_still_exported_per_serving(kitchen):
    recipe_id = _save(_schema(servings=0))
    recipes.set_manual_nutrition(recipe_id, {"calories": 350})
    assert recipes.recipe_to_schema(recipe_id)["nutrition"]["calories"] == "350 kcal"
    assert [i["calories"] for i in recipes.list_recipes()["items"] if i["id"] == recipe_id] == [350]
