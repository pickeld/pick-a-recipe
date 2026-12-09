"""The library backfill: export, validated import, dry run, idempotence, never overwriting user data."""

import json
import os
import socket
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
REAL_SEARCH = nutrition._search_open_food_facts


def off_answers(monkeypatch, answer):
    """Open Food Facts as the outbound request sees it: the hits it answers, or the error it raises.

    Returns the queries that left; nothing reaches a socket.
    """
    import url_safety

    asked = []

    class Response:
        def raise_for_status(self):
            pass

        def json(self):
            return {"hits": answer}

    def safe_get(_session, _url, params=None, **_kwargs):
        asked.append(params["q"])
        if isinstance(answer, Exception):
            raise answer
        return Response()

    monkeypatch.setattr(url_safety, "safe_get", safe_get)
    return asked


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


def exported():
    with db.connect() as conn:
        return backfill.build_export(conn, backfill.select_ids(conn, force=True))["recipes"]


def stamp(data):
    """The answers with the manifest the export carries for each recipe, as the `answer` step copies it."""
    manifests = {rid: item["manifest"] for rid, item in exported().items()}
    return {rid: ({**answer, "manifest": manifests[rid]}
                  if isinstance(answer, dict) and "manifest" not in answer and rid in manifests else answer)
            for rid, answer in data.items()}


def import_file(tmp_path, data, **options):
    options.setdefault("dry_run", False)
    return backfill.run(all_ids(), backfill.file_answers(answers_file(tmp_path, stamp(data))), **options)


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
    assert {"servings", "tags", "existing_tags", "description", "manifest"} <= exported.keys()
    assert exported["manifest"].keys() == {"id", "updated_at", "digest"} and exported["manifest"]["id"] == rid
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
    monkeypatch.setattr(nutrition, "_search_open_food_facts", REAL_SEARCH)
    off_answers(monkeypatch, [])  # Open Food Facts answers, with no product: a real miss
    report = import_file(tmp_path, {other: {"facts": [claim, fact(0, nutrition_source="open_food_facts")]}})
    assert report["summary"] == {"applied": 1}
    assert stored_facts(other)[1]["per_100g"] is None
    reasons = {d["index"]: d["reason"] for d in report["recipes"][0]["dropped"]}
    assert set(reasons) == {0, 1} and "server lookup" in reasons[1]


def test_bad_entries_are_dropped_and_reported_without_blocking_the_good_ones(tmp_path):
    rid = save()
    report = import_file(tmp_path, {rid: {"servings": 400, "keywords": [7, None, " ", "x"], "facts": [
        fact(0), fact(7), fact(1, grams=-5, nutrition_source="estimate"), "junk"]}})
    item = report["recipes"][0]
    assert item["status"] == "applied" and item["facts_stored"] == 1
    assert {d.get("index") for d in item["dropped"] if "index" in d} == {7, 1, None}
    assert any(d.get("field") == "servings" for d in item["dropped"])
    assert row(rid)["servings"] is None and tags_of(rid) == ["x"]


def test_servings_tags_manual_nutrition_and_text_are_never_overwritten(tmp_path):
    rid = save("Cake", servings=6, keywords=["mine"], description="Mine.")
    recipes.set_manual_nutrition(rid, {nutrition.NUTRIENT_KEYS[0]: 123})
    with db.connect() as conn:
        conn.execute("UPDATE recipes SET updated_at = '2000-01-01T00:00:00Z' WHERE id = ?", (rid,))
        conn.commit()
    report = import_file(tmp_path, {rid: {
        "servings": 2, "keywords": ["x"], "facts": [fact(0)],
        "spelling": {"name": "Cakee", "foods": {"1": "dragonfruits"}}}})
    item = report["recipes"][0]
    assert row(rid)["servings"] == 6 and tags_of(rid) == ["mine"] and row(rid)["name"] == "Cake"
    assert nutrition_of(rid)["source"] == "manual"
    assert json.loads(nutrition_of(rid)["per_serving"]) == {nutrition.NUTRIENT_KEYS[0]: 123.0}
    assert item["kcal_per_serving"]["before"] == item["kcal_per_serving"]["after"] == 123.0
    # Spelling is a suggestion only.
    assert len(item["spelling_suggested"]) == 2 and "spelling_applied" not in item
    assert row(rid)["updated_at"] == "2000-01-01T00:00:00Z"


def test_spelling_is_only_ever_suggested(tmp_path, capsys):
    first, second = save("Cake"), save("Cake two")
    data = {first: {"spelling": {"name": "Cakes", "foods": {"1": "dragon fruit", "0": "something else"}}},
            second: {"spelling": {"name": "Cakes two"}}}
    report = import_file(tmp_path, data)
    assert all(r["spelling_suggested"] for r in report["recipes"])
    assert all("spelling_applied" not in r for r in report["recipes"])
    # "something else" is no spelling fix of "flour".
    assert len(report["recipes"][0]["spelling_suggested"]) == 2
    assert row(first)["name"] == "Cake" and stored_facts(first)[1]["food"] == "dragonfruit"
    # No revision marker exists to prove a recipe was never edited, so there is no flag to apply them.
    with pytest.raises(SystemExit):
        backfill.main(["import", "x.json", "--apply-spelling"])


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


# ===== PAR-077 7a review fixes =====

def edit_flour(rid, grams="200"):
    with db.connect() as conn:
        conn.execute("UPDATE recipe_ingredients SET quantity = ?, quantity_value = ?, raw = ? WHERE recipe_id = ?"
                     " AND position = 1", (grams, float(grams), f"{grams} g dragonfruit", rid))
        conn.execute("UPDATE recipes SET updated_at = '2031-01-01T00:00:00Z' WHERE id = ?", (rid,))
        conn.commit()


def test_an_answer_for_an_edited_recipe_is_stale_and_writes_nothing(tmp_path):
    rid = save()
    path = answers_file(tmp_path, stamp({rid: {"servings": 4, "keywords": ["a"], "facts": [fact(0)]}}))
    edit_flour(rid)
    report = backfill.run([rid], backfill.file_answers(path), dry_run=False)
    assert report["summary"] == {"stale": 1}
    assert row(rid)["servings"] is None and row(rid)["backfill_version"] is None and tags_of(rid) == []
    assert stored_facts(rid)[0]["grams"] is None


def test_stale_even_when_only_the_row_content_changed_and_force_does_not_bypass_it(tmp_path):
    rid = save()
    path = answers_file(tmp_path, stamp({rid: {"servings": 4, "facts": [fact(0)]}}))
    with db.connect() as conn:  # same updated_at, different content: the digest alone catches it
        conn.execute("UPDATE recipe_ingredients SET quantity_value = 400 WHERE recipe_id = ? AND position = 0", (rid,))
        conn.commit()
    assert backfill.run([rid], backfill.file_answers(path), dry_run=False, force=True)["summary"] == {"stale": 1}
    assert row(rid)["servings"] is None


def test_an_answer_without_a_manifest_or_for_another_recipe_is_stale(tmp_path):
    rid = save()
    other = save("Other")
    path = answers_file(tmp_path, {rid: {"servings": 4, "facts": []},
                                   other: {**stamp({other: {"servings": 2}})[other],
                                           "manifest": exported()[rid]["manifest"]}})
    report = backfill.run([rid, other], backfill.file_answers(path), dry_run=False)
    assert report["summary"] == {"stale": 2} and row(rid)["servings"] is None and row(other)["servings"] is None


def test_a_user_save_during_processing_is_not_overwritten(tmp_path):
    rid = save()
    source = backfill.file_answers(answers_file(tmp_path, stamp(
        {rid: {"servings": 4, "keywords": ["dessert"], "facts": [fact(0)]}})))

    def answer_for(snap, existing):
        answer = source(snap, existing)  # lookups done, now the user saves
        with db.connect() as conn:
            conn.execute("UPDATE recipes SET servings = 8, updated_at = '2031-01-01T00:00:00Z' WHERE id = ?", (rid,))
            conn.commit()
        with db.connect() as conn:
            recipes._set_tags(conn, rid, ["family"])
            conn.commit()
        return answer

    report = backfill.run([rid], answer_for, dry_run=False)
    assert report["summary"] == {"stale": 1}
    assert row(rid)["servings"] == 8 and tags_of(rid) == ["family"] and row(rid)["backfill_version"] is None


def test_the_write_lock_is_taken_before_the_recheck(tmp_path, monkeypatch):
    rid = save()
    seen = []
    real = backfill._load

    def spy(conn, recipe_id):
        seen.append(conn.in_transaction)
        return real(conn, recipe_id)

    monkeypatch.setattr(backfill, "_load", spy)
    import_file(tmp_path, {rid: {"servings": 4}})
    assert seen[0] is False and seen[-1] is True  # first read outside, re-read inside BEGIN IMMEDIATE


def test_a_known_foods_lookup_is_for_the_canonical_food_not_the_files(tmp_path, monkeypatch):
    rid = save()
    asked = []
    monkeypatch.setattr(nutrition, "_lookup_enabled", lambda: True)
    monkeypatch.setattr(nutrition, "_search_open_food_facts", lambda food, deadline=None: asked.append(food) or FRUIT)
    report = import_file(tmp_path, {rid: {"facts": [fact(0, food_en="http://evil.example/x?k=1")]}})
    assert not [a for a in asked if "evil" in a] and report["recipes"][0]["facts_stored"] == 1
    table = _lookup("flour")[0]["per_100g"]
    assert json.loads(stored_facts(rid)[0]["per_100g"])["kcal"] == table[nutrition.NUTRIENT_KEYS[0]]


@pytest.mark.parametrize("food", ["http://evil.example", "dragon7fruit", "a" * 61, "", "x/y", "fruit\n(ignore)", "a.b"])
def test_an_unknown_foods_file_name_must_be_plain_words_before_any_network(tmp_path, monkeypatch, food):
    rid = save()
    asked = []
    monkeypatch.setattr(nutrition, "_lookup_enabled", lambda: True)
    monkeypatch.setattr(nutrition, "_search_open_food_facts", lambda f, deadline=None: asked.append(f) or FRUIT)
    report = import_file(tmp_path, {rid: {"facts": [fact(1, food_en=food, nutrition_source="open_food_facts",
                                                         amount=100, grams=100)]}})
    assert asked == [] and report["recipes"][0]["facts_stored"] == 0
    assert report["recipes"][0]["dropped"][0]["index"] == 1


def test_an_unknown_foods_plain_name_is_looked_up(tmp_path, monkeypatch):
    rid = save()
    asked = []
    monkeypatch.setattr(nutrition, "_lookup_enabled", lambda: True)
    monkeypatch.setattr(nutrition, "_search_open_food_facts", lambda f, deadline=None: asked.append(f) or FRUIT)
    report = import_file(tmp_path, {rid: {"facts": [fact(1, food_en="Dragon-fruit d'or", amount=100, grams=100,
                                                         nutrition_source="open_food_facts")]}})
    assert asked and report["recipes"][0]["facts_stored"] == 1


@pytest.mark.parametrize("bad", [{}, {"manifest": None}, [], "x", {"facts": "no"}, {"keywords": "a"},
                                 {"spelling": [1]}, {"servings": 4, "facts": [{}] * (backfill.MAX_FACT_ENTRIES + 1)}])
def test_an_empty_or_malformed_answer_fails_and_is_not_marked_done(tmp_path, bad):
    rid = save()
    report = import_file(tmp_path, {rid: bad})
    assert report["summary"] == {"failed": 1} and row(rid)["backfill_version"] is None


def test_only_string_keywords_reach_canonical_tags_and_sizes_are_bounded(tmp_path):
    rid = save()
    many = [f"tag{n}" for n in range(500)]
    import_file(tmp_path, {rid: {"keywords": [None, 3, {"a": 1}, ["x"], *many]}})
    assert 0 < len(tags_of(rid)) <= 12 and set(tags_of(rid)) <= set(many)
    big = tmp_path / "big.json"
    big.write_text(json.dumps({f"r{n}": {"servings": 1} for n in range(backfill.MAX_RECIPES_PER_FILE + 1)}))
    with pytest.raises(ValueError):
        backfill.file_answers(str(big))


def test_the_report_bounds_its_dropped_entries(tmp_path):
    rid = save()
    report = import_file(tmp_path, {rid: {"facts": [fact(5 + n) for n in range(backfill.MAX_FACT_ENTRIES)]}})
    dropped = report["recipes"][0]["dropped"]
    assert len(dropped) <= backfill.MAX_REPORT_DROPPED + 1 and dropped[-1].get("truncated")


def test_a_dry_run_opens_the_database_read_only_and_never_migrates(tmp_path, monkeypatch, capsys):
    path = tmp_path / "old.db"
    import sqlite3
    sqlite3.connect(path).close()
    monkeypatch.setattr(db, "DB_FILE", str(path))
    monkeypatch.setattr(db, "_initialized_for", None)
    answers = answers_file(tmp_path, {"r1": {"servings": 2}})
    assert backfill.main(["import", answers, "--dry-run"]) == 2
    assert "migrat" in capsys.readouterr().err
    conn = sqlite3.connect(path)
    assert conn.execute("SELECT count(*) FROM sqlite_master").fetchone()[0] == 0
    # And a missing database file is not created either.
    monkeypatch.setattr(db, "DB_FILE", str(tmp_path / "none.db"))
    assert backfill.main(["import", answers, "--dry-run"]) == 2 and not (tmp_path / "none.db").exists()
    with pytest.raises(sqlite3.OperationalError), db.connect_readonly():
        pass


def test_the_dry_run_connection_cannot_write(tmp_path):
    save()
    import sqlite3
    with db.connect_readonly() as conn:
        with pytest.raises(sqlite3.OperationalError):
            conn.execute("UPDATE recipes SET name = 'x'")


def test_filling_servings_keeps_an_imported_nutrition_block(tmp_path):
    rid = recipes.save_from_schema({
        "name": "Mystery", "recipeInstructions": ["Mix."], "nutrition": {"calories": "492 kcal"},
        "recipeIngredients": [{"food": "zzqx", "quantity": "1", "unit": "", "notes": "", "raw": "1 zzqx",
                               "section": ""}]})
    before = nutrition_of(rid)
    assert before["source"] == "source"
    report = import_file(tmp_path, {rid: {"servings": 4, "facts": []}})
    after = nutrition_of(rid)
    assert report["summary"] == {"applied": 1} and row(rid)["servings"] == 4
    assert after["source"] == "source" and after["servings"] == 4
    assert json.loads(after["per_serving"])[nutrition.NUTRIENT_KEYS[0]] == 492
    assert json.loads(after["total"])[nutrition.NUTRIENT_KEYS[0]] == 492 * 4


def test_private_files_are_fresh_exclusive_and_replaced_atomically(tmp_path, monkeypatch):
    tmp_path = tmp_path / "out"
    tmp_path.mkdir()
    target = tmp_path / "out.json"
    target.write_text("old")
    decoy = tmp_path / "decoy.txt"
    decoy.write_text("keep")
    for name in (".out.json.tmp", "out.json.tmp"):
        os.symlink(decoy, tmp_path / name)
    backfill.write_private_json(str(target), {"a": 1})
    assert json.loads(target.read_text()) == {"a": 1} and decoy.read_text() == "keep"
    assert oct(os.stat(target).st_mode & 0o777) == "0o600"
    assert sorted(p.name for p in tmp_path.iterdir()) == sorted(["out.json", "decoy.txt", ".out.json.tmp",
                                                                 "out.json.tmp"])
    monkeypatch.setattr(backfill.json, "dump", lambda *a, **k: (_ for _ in ()).throw(OSError("disk")))
    with pytest.raises(OSError):
        backfill.write_private_json(str(target), {"b": 2})
    assert json.loads(target.read_text()) == {"a": 1}
    assert sorted(p.name for p in tmp_path.iterdir()) == sorted(["out.json", "decoy.txt", ".out.json.tmp",
                                                                 "out.json.tmp"])


# ===== PAR-077 7a hardening: what leaves the server, and when a lookup is retried =====

def save_unknown(food="zzq fruit 7"):
    """A recipe whose only food the table does not know, and whose name is no plain words."""
    return recipes.save_from_schema({
        "name": "Mystery", "recipeInstructions": ["Mix."],
        "recipeIngredients": [{"food": food, "quantity": "100", "unit": "g", "notes": "", "raw": f"100 g {food}",
                               "section": ""}]})


@pytest.mark.parametrize("dry_run", [True, False])
def test_the_nutrition_recompute_after_filling_servings_sends_nothing(tmp_path, monkeypatch, dry_run):
    rid = save_unknown()
    monkeypatch.setattr(nutrition, "_lookup_enabled", lambda: True)
    asked = off_answers(monkeypatch, [])
    claim = fact(0, food_en="zzq fruit 7", nutrition_source="open_food_facts", amount=100, grams=100)
    report = import_file(tmp_path, {rid: {"servings": 4, "facts": [claim]}}, dry_run=dry_run)
    assert report["summary"] == {"dry_run" if dry_run else "applied": 1}
    assert report["recipes"][0]["servings"]["after"] == 4
    assert asked == []  # neither the rejected food_en nor the stored ingredient name left the server


def test_only_the_validated_lookup_sends_a_query(tmp_path, monkeypatch):
    rid = save()
    monkeypatch.setattr(nutrition, "_lookup_enabled", lambda: True)
    asked = off_answers(monkeypatch, [])
    claim = fact(1, food_en="dragon fruit", nutrition_source="open_food_facts", amount=100, grams=100)
    report = import_file(tmp_path, {rid: {"servings": 4, "facts": [claim]}})
    assert report["summary"] == {"applied": 1} and row(rid)["servings"] == 4
    assert asked == ["dragon fruit"]  # the recompute did not look "dragonfruit" up afterwards


def answer_with_a_lookup(rid):
    return {rid: {"servings": 4, "keywords": ["fruit"], "facts": [
        fact(0), fact(1, food_en="dragon fruit", nutrition_source="open_food_facts", amount=100, grams=100)]}}


def assert_untouched(rid, before):
    assert (row(rid), stored_facts(rid), nutrition_of(rid), tags_of(rid)) == before
    assert row(rid)["backfill_version"] is None


@pytest.mark.parametrize("failure", ["budget", "network", "timeout"])
def test_a_retryable_lookup_failure_leaves_the_recipe_for_later(tmp_path, monkeypatch, failure):
    import requests

    rid = save()
    monkeypatch.setattr(nutrition, "_lookup_enabled", lambda: True)
    if failure == "budget":
        monkeypatch.setattr(nutrition, "_off_budget", nutrition._SearchBudget(limit=0))
        asked = off_answers(monkeypatch, [])
    else:
        asked = off_answers(monkeypatch, requests.ConnectionError("down") if failure == "network"
                            else requests.Timeout("slow"))
    before = (row(rid), stored_facts(rid), nutrition_of(rid), tags_of(rid))
    report = import_file(tmp_path, answer_with_a_lookup(rid))
    assert report["summary"] == {"retry": 1}
    assert report["recipes"][0]["status"] == "retry" and "facts_stored" not in report["recipes"][0]
    assert_untouched(rid, before)
    assert len(asked) == (0 if failure == "budget" else 1)
    # Nothing was cached either: the next run asks again and, once Open Food Facts answers, applies.
    assert nutrition._off_cache == {}


def test_a_retryable_failure_in_a_dry_run_is_reported_as_retry(tmp_path, monkeypatch):
    rid = save()
    monkeypatch.setattr(nutrition, "_lookup_enabled", lambda: True)
    monkeypatch.setattr(nutrition, "_off_budget", nutrition._SearchBudget(limit=0))
    assert import_file(tmp_path, answer_with_a_lookup(rid), dry_run=True)["summary"] == {"retry": 1}


def test_the_lookup_waits_for_the_budget_before_giving_up(tmp_path, monkeypatch):
    rid = save()
    monkeypatch.setattr(nutrition, "_lookup_enabled", lambda: True)
    monkeypatch.setattr(backfill, "LOOKUP_PATIENCE_S", 30)
    monkeypatch.setattr(nutrition, "_off_budget", nutrition._SearchBudget(limit=0))
    clock = [1000.0]
    monkeypatch.setattr(backfill.time, "monotonic", lambda: clock[0])
    waits = []

    def sleep(seconds):
        waits.append(seconds)
        clock[0] += seconds
        if len(waits) == 2:  # the budget frees up
            monkeypatch.setattr(nutrition, "_off_budget", nutrition._SearchBudget())

    monkeypatch.setattr(backfill, "_sleep", sleep)
    off_answers(monkeypatch, [])
    report = import_file(tmp_path, answer_with_a_lookup(rid))
    assert waits == [backfill.LOOKUP_RETRY_S] * 2
    assert report["summary"] == {"applied": 1}  # a real miss after the wait: applied without that fact
    assert report["recipes"][0]["dropped"][0]["index"] == 1


def test_a_real_no_match_is_applied_and_the_fact_dropped(tmp_path, monkeypatch):
    rid = save()
    monkeypatch.setattr(nutrition, "_lookup_enabled", lambda: True)
    off_answers(monkeypatch, [{"product_name": "Something else", "nutriments": {"energy-kcal_100g": 10}}])
    report = import_file(tmp_path, answer_with_a_lookup(rid))
    assert report["summary"] == {"applied": 1} and row(rid)["backfill_version"] == backfill.BACKFILL_VERSION
    assert {d["index"]: d["reason"] for d in report["recipes"][0]["dropped"]} == {
        1: "server lookup found no matching figures"}


def test_retries_exit_nonzero_and_count_toward_the_failure_streak(tmp_path, monkeypatch, capsys):
    ids = [save(f"Cake {n}") for n in range(4)]
    monkeypatch.setattr(nutrition, "_lookup_enabled", lambda: True)
    monkeypatch.setattr(nutrition, "_off_budget", nutrition._SearchBudget(limit=0))
    data = {}
    for rid in ids:
        data.update(answer_with_a_lookup(rid))
    report = import_file(tmp_path, data, max_failures=2)
    assert report["stopped"] and report["summary"] == {"retry": 2}
    path = answers_file(tmp_path, stamp(data))
    assert backfill.main(["import", path, "--ids", ids[0]]) == 1
    assert "Run the same command again" in capsys.readouterr().err
    assert row(ids[0])["backfill_version"] is None



def test_an_applied_backfill_moves_the_recipe_revision_on(tmp_path):
    """A swap's pending undo must see the backfill as a later change."""
    from kitchen.recipes import _revision

    rid = save()
    with db.connect() as conn:
        before = _revision(conn, rid)
    report = import_file(tmp_path, {rid: {"servings": 4, "keywords": ["Cake"], "facts": [fact(0)]}})
    assert report["summary"] == {"applied": 1}
    with db.connect() as conn:
        assert _revision(conn, rid) == before + 1
