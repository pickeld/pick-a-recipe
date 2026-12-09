"""The library backfill: export, validated import, dry run, idempotence, never overwriting user data."""

import json
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import nutrition  # noqa: E402
from ingredient_grounding import INGREDIENT_FACTS_JSON_SCHEMA  # noqa: E402
from kitchen import backfill, db, images, recipes  # noqa: E402
from chef_tools import _lookup  # noqa: E402

ZERO = {"kcal": 0, "protein_g": 0, "fat_g": 0, "carbs_g": 0, "fiber_g": 0, "sugar_g": 0,
        "sodium_mg": 0, "cholesterol_mg": 0}
FRUIT = (50.0, 1.0, 0.5, 12.0, 2.0, 8.0, 3.0, 0.0)


def fact(index, **changes):
    out = {"index": index, "amount": 200, "amount_max": 0, "unit": "g", "grams": 200,
           "grams_basis": "stated", "food_en": "flour", "per_100g": dict(ZERO), "nutrition_source": "table"}
    out.update(changes)
    return out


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


def save(name="Cake", **schema):
    rid = recipes.save_from_schema({
        "name": name, "recipeInstructions": ["Mix."],
        "recipeIngredients": [
            {"food": "flour", "quantity": "200", "unit": "g", "notes": "", "raw": "200 g flour", "section": ""},
            {"food": "dragonfruit", "quantity": "100", "unit": "g", "notes": "", "raw": "100 g dragonfruit",
             "section": ""},
        ], **schema})
    return rid


def all_ids():
    with db.connect() as conn:
        return backfill.select_ids(conn)


def answers_file(tmp_path, data):
    path = tmp_path / "answers.json"
    path.write_text(json.dumps(data))
    return str(path)


def import_file(tmp_path, data, **options):
    options.setdefault("dry_run", False)
    return backfill.run(all_ids(), backfill.file_answers(answers_file(tmp_path, data)), **options)


def row(rid):
    with db.connect() as conn:
        return dict(conn.execute("SELECT * FROM recipes WHERE id = ?", (rid,)).fetchone())


def stored_facts(rid):
    with db.connect() as conn:
        return [dict(r) for r in conn.execute(
            "SELECT food, grams, per_100g, nutrition_source FROM recipe_ingredients WHERE recipe_id = ?"
            " ORDER BY position", (rid,))]


def nutrition_of(rid):
    with db.connect() as conn:
        r = conn.execute("SELECT * FROM recipe_nutrition WHERE recipe_id = ?", (rid,)).fetchone()
        return dict(r) if r else None


def tags_of(rid):
    return recipes.get_recipe(rid)["tags"]


def test_export_has_every_input_and_the_schemas():
    rid = save()
    with db.connect() as conn:
        data = backfill.build_export(conn, backfill.select_ids(conn))
    assert data["schemas"]["facts"] == INGREDIENT_FACTS_JSON_SCHEMA
    assert data["schemas"]["answer"]["properties"].keys() == {"servings", "keywords"}
    exported = data["recipes"][rid]
    assert exported["name"] == "Cake" and exported["steps"] == ["Mix."]
    assert exported["ingredients"][1] == {"index": 1, "food": "dragonfruit", "quantity": "100", "unit": "g",
                                          "notes": ""}
    assert {"servings", "tags", "existing_tags", "description"} <= exported.keys()
    assert "grams" in data["prompts"]["facts"]


def test_import_stores_facts_servings_tags_and_recomputes_nutrition(tmp_path):
    rid = save()
    before = nutrition_of(rid)
    report = import_file(tmp_path, {rid: {
        "servings": 4, "keywords": ["Cake", " dessert "],
        "facts": [fact(0), fact(1, food_en="dragonfruit", nutrition_source="estimate", unit="g", amount=100,
                         grams=100, grams_basis="stated",
                         per_100g={**ZERO, "kcal": 60, "carbs_g": 13, "sugar_g": 8})]}})
    assert report["summary"] == {"applied": 1}
    assert row(rid)["servings"] == 4 and row(rid)["backfill_version"] == backfill.BACKFILL_VERSION
    assert tags_of(rid) == ["Cake", "dessert"]
    flour, fruit = stored_facts(rid)
    # The table's own figures, not the file's zeros.
    table = _lookup("flour")[0]["per_100g"]
    assert json.loads(flour["per_100g"])["kcal"] == table[nutrition.NUTRIENT_KEYS[0]] > 0
    assert json.loads(fruit["per_100g"])["kcal"] == 60
    after = nutrition_of(rid)
    assert after["per_serving"] != (before or {}).get("per_serving") and after["coverage"] == 1.0
    item = report["recipes"][0]
    assert item["changed"] == ["servings", "tags", "facts"]
    assert item["kcal_per_serving"]["after"] == json.loads(after["per_serving"])[nutrition.NUTRIENT_KEYS[0]]


def test_looked_up_sources_take_the_servers_figures_and_drop_when_it_finds_none(tmp_path, monkeypatch):
    rid = save()
    monkeypatch.setattr(nutrition, "_lookup_enabled", lambda: True)
    monkeypatch.setattr(nutrition, "_search_open_food_facts", lambda food, deadline=None: FRUIT)
    claim = fact(1, food_en="dragonfruit", nutrition_source="open_food_facts", amount=100, grams=100,
                 per_100g={**ZERO, "kcal": 999})
    report = import_file(tmp_path, {rid: {"facts": [claim]}})
    assert json.loads(stored_facts(rid)[1]["per_100g"])["kcal"] == 50
    assert report["recipes"][0]["dropped"] == []

    other = save("Other")
    monkeypatch.setattr(nutrition, "_search_open_food_facts", lambda food, deadline=None: None)
    report = import_file(tmp_path, {other: {"facts": [claim, fact(0, nutrition_source="open_food_facts")]}})
    assert stored_facts(other)[1]["per_100g"] is None
    reasons = {d["index"]: d["reason"] for d in report["recipes"][0]["dropped"]}
    assert set(reasons) == {0, 1} and "server lookup" in reasons[1]


def test_bad_entries_are_dropped_and_reported_without_blocking_the_good_ones(tmp_path):
    rid = save()
    report = import_file(tmp_path, {rid: {"servings": 400, "keywords": "not a list", "facts": [
        fact(0), fact(7), fact(1, grams=-5, nutrition_source="estimate"), "junk"]}})
    item = report["recipes"][0]
    assert item["status"] == "applied" and item["facts_stored"] == 1
    assert {d.get("index") for d in item["dropped"] if "index" in d} == {7, 1, None}
    assert any(d.get("field") == "servings" for d in item["dropped"])
    assert row(rid)["servings"] is None and tags_of(rid) == []


def test_servings_tags_manual_nutrition_and_text_are_never_overwritten(tmp_path):
    rid = save("Cake", servings=6, keywords=["mine"], description="Mine.")
    recipes.set_manual_nutrition(rid, {nutrition.NUTRIENT_KEYS[0]: 123})
    with db.connect() as conn:
        conn.execute("UPDATE recipes SET updated_at = '2000-01-01T00:00:00Z' WHERE id = ?", (rid,))
        conn.commit()
    report = import_file(tmp_path, {rid: {
        "servings": 2, "keywords": ["x"], "facts": [fact(0)],
        "spelling": {"name": "Cakee", "foods": {"1": "dragonfruits"}}}}, apply_spelling=True)
    item = report["recipes"][0]
    assert row(rid)["servings"] == 6 and tags_of(rid) == ["mine"] and row(rid)["name"] == "Cake"
    assert nutrition_of(rid)["source"] == "manual"
    assert json.loads(nutrition_of(rid)["per_serving"]) == {nutrition.NUTRIENT_KEYS[0]: 123.0}
    assert item["kcal_per_serving"]["before"] == item["kcal_per_serving"]["after"] == 123.0
    # Edited by the user: the spelling stays a suggestion.
    assert len(item["spelling_suggested"]) == 2 and item["spelling_applied"] == []
    assert row(rid)["updated_at"] == "2000-01-01T00:00:00Z"


def test_spelling_applies_only_with_the_flag_and_to_unedited_recipes(tmp_path):
    first, second = save("Cake"), save("Cake two")
    data = {first: {"spelling": {"name": "Cakes", "foods": {"1": "dragon fruit", "0": "something else"}}},
            second: {"spelling": {"name": "Cakes two"}}}
    report = import_file(tmp_path, data, dry_run=True)
    assert all(r["spelling_applied"] == [] and r["spelling_suggested"] for r in report["recipes"])
    # "something else" is no spelling fix of "flour".
    assert len(report["recipes"][0]["spelling_suggested"]) == 2
    import_file(tmp_path, data, apply_spelling=True, force=True)
    assert row(first)["name"] == "Cakes" and row(second)["name"] == "Cakes two"
    assert stored_facts(first)[1]["food"] == "dragon fruit" and stored_facts(first)[0]["food"] == "flour"
    assert row(first)["updated_at"] == row(first)["created_at"]


def test_a_dry_run_stores_nothing_and_a_second_import_skips(tmp_path):
    rid = save()
    data = {rid: {"servings": 4, "keywords": ["a"], "facts": [fact(0)]}}
    before = (row(rid), stored_facts(rid), nutrition_of(rid), tags_of(rid))
    report = import_file(tmp_path, data, dry_run=True)
    assert report["recipes"][0]["status"] == "dry_run" and report["recipes"][0]["changed"]
    assert (row(rid), stored_facts(rid), nutrition_of(rid), tags_of(rid)) == before
    assert import_file(tmp_path, data)["summary"] == {"applied": 1}
    stored = (row(rid), stored_facts(rid), nutrition_of(rid))
    assert import_file(tmp_path, data)["recipes"] == []  # nothing left to select
    again = backfill.run([rid], backfill.file_answers(answers_file(tmp_path, data)), dry_run=False)
    assert again["summary"] == {"already_done": 1}
    assert (row(rid), stored_facts(rid), nutrition_of(rid)) == stored


def test_a_recipe_without_an_answer_is_left_for_later(tmp_path):
    rid = save()
    report = import_file(tmp_path, {})
    assert report["recipes"][0]["status"] == "no_answer" and row(rid)["backfill_version"] is None


def test_the_run_stops_after_consecutive_failures(tmp_path):
    ids = [save(f"Cake {n}") for n in range(5)]
    report = import_file(tmp_path, {rid: "broken" for rid in ids}, max_failures=2)
    assert report["stopped"] and report["summary"] == {"failed": 2}
    assert all(row(rid)["backfill_version"] is None for rid in ids)


def test_a_success_resets_the_failure_count(tmp_path):
    ids = [save(f"Cake {n}") for n in range(4)]
    data = {ids[0]: "broken", ids[1]: {"facts": []}, ids[2]: "broken", ids[3]: "broken"}
    report = import_file(tmp_path, data, max_failures=2)
    assert report["stopped"] and report["summary"] == {"failed": 3, "applied": 1}


def test_the_cli_exports_and_imports_a_file(tmp_path, capsys, monkeypatch):
    rid = save()
    out = tmp_path / "export.json"
    assert backfill.main(["export", "--out", str(out), "--limit", "1"]) == 0
    assert list(json.loads(out.read_text())["recipes"]) == [rid]
    assert oct(os.stat(out).st_mode & 0o777) == "0o600"
    path = answers_file(tmp_path, {rid: {"servings": 3, "facts": [fact(0)]}})
    assert backfill.main(["import", path, "--dry-run", "--ids", rid]) == 0
    assert row(rid)["servings"] is None
    assert "dry_run" in capsys.readouterr().out
