"""Per-ingredient facts in the library: storage, the API, exports, edits and staged imports."""

import json
import os
import sqlite3
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import nutrition  # noqa: E402
from kitchen import db, images, import_api, importers, recipes  # noqa: E402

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


# ===== Library edits and staged imports =====

def _editor_payload(recipe_id, **changes):
    """What the browser editor sends on save: every field, the ingredients as the lines it displayed."""
    r = recipes.get_recipe(recipe_id)
    return {
        "name": r["name"], "description": r["description"], "servings": r["base_servings"],
        "prep_time": "", "cook_time": "", "total_time": "", "source_url": "", "tags": r["tags"],
        "ingredients": [i["raw"] for i in r["ingredients"]],
        "steps": [s["text"] for s in r["steps"]], **changes,
    }


def test_a_staged_override_cannot_bring_facts_and_keeps_unchanged_rows_facts(kitchen):
    # What the server staged: cleaned of any source's facts, then grounded (the facts are its own).
    staged = {**importers.clean_schema(_schema()), "recipeIngredients": _schema()["recipeIngredients"]}
    assert all("facts" not in r for r in importers.clean_schema(_schema())["recipeIngredients"])
    browser_rows = [
        {"food": "קמח", "quantity": "200", "unit": "g", "notes": "", "raw": "200 g קמח", "facts": fact(grams=1, amount=1)},
        {"food": "כבינה", "quantity": "300", "unit": "", "notes": "", "raw": "300 כבינה", "facts": CHEESE},
    ]
    merged = import_api.apply_override(staged, {"recipeIngredients": browser_rows, "name": "Mine"})
    flour, cheese = merged["recipeIngredients"]
    assert flour["facts"]["grams"] == 200          # the staged row's fact, not the browser's
    assert "facts" not in cheese                   # edited: no fact, the browser's claim ignored
    untouched = import_api.apply_override(staged, {"name": "Renamed"})
    assert [r["facts"]["grams"] for r in untouched["recipeIngredients"] if r.get("facts")] == [200, 200, 250]


def test_a_rename_only_save_from_the_browser_keeps_every_line_and_its_facts(kitchen):
    recipe_id = _save()
    recipes.update_recipe(recipe_id, _editor_payload(recipe_id, name="עוגה חדשה"))
    with db.connect() as conn:
        sugar = conn.execute("SELECT * FROM recipe_ingredients WHERE recipe_id = ? AND position = 2",
                             (recipe_id,)).fetchone()
    # The words "1 package sugar" would parse as food "package sugar" and no unit.
    assert (sugar["food"], sugar["unit"], sugar["grams"]) == ("sugar", "package", 250)
    assert _grams(recipe_id)[:3] == [200, 200, 250]
    assert recipes.get_recipe(recipe_id)["nutrition"]["breakdown"][2]["source"] == "table"


def test_the_browser_payload_with_sections_matches_by_text_and_section(kitchen):
    schema = _schema()
    schema["recipeIngredients"][0]["section"] = "Dough"
    recipe_id = _save(schema)
    lines = [{"raw": i["raw"], "section": i["section"]} for i in recipes.get_recipe(recipe_id)["ingredients"]]
    recipes.update_recipe(recipe_id, _editor_payload(recipe_id, ingredients=lines))
    assert _grams(recipe_id)[:3] == [200, 200, 250]
    # Moved under another heading, the line is still its stored row.
    lines[0] = {"raw": lines[0]["raw"], "section": "Other"}
    recipes.update_recipe(recipe_id, _editor_payload(recipe_id, ingredients=lines))
    assert recipes.get_recipe(recipe_id)["ingredients"][0]["section"] == "Other"
    assert _grams(recipe_id)[:3] == [200, 200, 250]


def test_editing_a_line_clears_only_that_lines_facts(kitchen):
    recipe_id = _save()
    lines = [i["raw"] for i in recipes.get_recipe(recipe_id)["ingredients"]]
    lines[1] = "300 כבינה"
    recipes.update_recipe(recipe_id, _editor_payload(recipe_id, ingredients=lines))
    assert _grams(recipe_id)[:3] == [200, None, 250]
    got = recipes.get_recipe(recipe_id)["nutrition"]
    assert got["breakdown"][0]["source"] == "table" and got["breakdown"][1]["matched"] is False


def test_a_structured_patch_row_keeps_facts_only_from_an_unchanged_stored_row(kitchen):
    recipe_id = _save()
    rows = [{"food": i["food"], "quantity": i["quantity"], "unit": i["unit"], "notes": i["notes"],
             "facts": fact(grams=1, amount=1)} for i in recipes.get_recipe(recipe_id)["ingredients"]]
    rows[3]["quantity"] = "2"
    recipes.update_recipe(recipe_id, {"ingredients": rows})
    assert _grams(recipe_id) == [200, 200, 250, None]


def test_renaming_a_heading_keeps_its_lines_and_their_facts(kitchen):
    """Only the section changed: each line is still the stored row, structure and facts included."""
    schema = _schema()
    for row_ in schema["recipeIngredients"][:3]:
        row_["section"] = "Dough"
    recipe_id = _save(schema)
    lines = [{"raw": i["raw"], "section": "Pastry" if i["section"] == "Dough" else i["section"]}
             for i in recipes.get_recipe(recipe_id)["ingredients"]]
    recipes.update_recipe(recipe_id, _editor_payload(recipe_id, ingredients=lines))
    got = recipes.get_recipe(recipe_id)["ingredients"]
    assert [i["section"] for i in got] == ["Pastry", "Pastry", "Pastry", ""]
    assert (got[2]["food"], got[2]["unit"]) == ("sugar", "package")
    assert _grams(recipe_id) == [200, 200, 250, None]


def test_a_heading_rename_with_the_same_line_in_two_sections_matches_each_once(kitchen):
    schema = _schema()
    rows = schema["recipeIngredients"]
    rows[:] = [{**rows[2], "section": "Filling"}, {**rows[2], "section": "Frosting",
                                                   "facts": {**SUGAR, "grams": 500}}]
    recipe_id = _save(schema)
    # Filling is renamed to Cream; Frosting stays: Frosting's line matches exactly, Cream gets the other.
    lines = [{"raw": "1 package sugar", "section": "Cream"}, {"raw": "1 package sugar", "section": "Frosting"}]
    recipes.update_recipe(recipe_id, _editor_payload(recipe_id, ingredients=lines))
    assert _grams(recipe_id) == [250, 500]
    assert [i["section"] for i in recipes.get_recipe(recipe_id)["ingredients"]] == ["Cream", "Frosting"]


def _two_sections():
    """The same line under two headings, with different weights: Filling 250 g, Frosting 500 g."""
    sugar = _schema()["recipeIngredients"][2]
    return [{**sugar, "section": "Filling"}, {**sugar, "section": "Frosting", "facts": {**SUGAR, "grams": 500}}]


def test_a_staged_override_that_drops_one_of_two_identical_lines_keeps_the_others_facts(kitchen):
    staged = {**importers.clean_schema(_schema()), "recipeIngredients": _two_sections()}
    frosting = {k: v for k, v in _two_sections()[1].items() if k != "facts"}
    merged = import_api.apply_override(staged, {"recipeIngredients": [frosting]})
    assert merged["recipeIngredients"][0]["facts"]["grams"] == 500


def test_a_structured_edit_that_drops_one_of_two_identical_lines_keeps_the_others_facts(kitchen):
    schema = _schema()
    schema["recipeIngredients"] = _two_sections()
    recipe_id = _save(schema)
    frosting = {k: v for k, v in _two_sections()[1].items() if k != "facts"}
    recipes.update_recipe(recipe_id, {"ingredients": [{**frosting, "food": "sugar"}]})
    assert _grams(recipe_id) == [500]


def _frosting_without_facts():
    """Filling 250 g, and the same line under Frosting with no facts."""
    filling, frosting = _two_sections()
    return [filling, {k: v for k, v in frosting.items() if k != "facts"}]


def test_a_staged_override_that_drops_the_weighed_line_gives_its_twin_without_facts_nothing(kitchen):
    staged = {**importers.clean_schema(_schema()), "recipeIngredients": _frosting_without_facts()}
    merged = import_api.apply_override(staged, {"recipeIngredients": [_frosting_without_facts()[1]]})
    assert "facts" not in merged["recipeIngredients"][0]


def test_a_structured_edit_that_drops_the_weighed_line_gives_its_twin_without_facts_nothing(kitchen):
    schema = _schema()
    schema["recipeIngredients"] = _frosting_without_facts()
    recipe_id = _save(schema)
    assert _grams(recipe_id) == [250, None]
    recipes.update_recipe(recipe_id, {"ingredients": [_frosting_without_facts()[1]]})
    assert _grams(recipe_id) == [None]


def test_a_line_moved_under_another_heading_still_carries_its_facts(kitchen):
    staged = {**importers.clean_schema(_schema()), "recipeIngredients": _two_sections()[:1]}
    moved = {k: v for k, v in _two_sections()[0].items() if k != "facts"}
    merged = import_api.apply_override(staged, {"recipeIngredients": [{**moved, "section": "Cream"}]})
    assert merged["recipeIngredients"][0]["facts"]["grams"] == 250
