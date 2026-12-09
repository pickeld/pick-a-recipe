"""POST /recipes/<id>/ingredients/<ingredient_id>/swap: a conditional single-row replace, and its undo."""

import json
import os
import sys
import threading

import pytest
from flask import Flask

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import nutrition  # noqa: E402
from ingredient_facts import FACT_COLUMNS  # noqa: E402
from kitchen import db, images, import_api, library, recipes, recipes_api, souschef, web  # noqa: E402

FIELDS = ("food", "quantity", "unit", "notes", "section", "raw", "optional", "scalable")
HEAD = {"X-Test-User": "cook"}


@pytest.fixture
def client(tmp_path, monkeypatch):
    from flask import request

    monkeypatch.setattr(db, "DB_FILE", str(tmp_path / "test.db"))
    monkeypatch.setattr(db, "IMAGES_DIR", str(tmp_path / "images"))
    monkeypatch.setattr(images, "IMAGES_DIR", str(tmp_path / "images"))
    monkeypatch.setattr(db, "_initialized_for", None)
    db.migrate()
    recipes._reset_swap_undo()
    monkeypatch.setattr(web, "_current_user", lambda: request.headers.get("X-Test-User"))
    app = Flask(__name__)
    app.register_blueprint(recipes_api.bp, url_prefix="/api/kitchen")
    app.register_blueprint(import_api.bp, url_prefix="/api/kitchen")
    return app.test_client()


def make():
    return recipes.save_from_schema({
        "name": "Cake", "recipeYield": "4",
        "recipeIngredient": [
            {"food": "butter", "quantity": "50", "unit": "g", "notes": "melted", "section": "Cake"},
            {"food": "butter", "quantity": "20", "unit": "g", "notes": "", "section": "Glaze"},
            {"food": "flour", "quantity": "200", "unit": "g", "notes": "", "section": "Cake"},
        ],
        "recipeInstructions": [
            {"@type": "HowToStep", "text": "Melt the butter."},
            {"@type": "HowToStep", "text": "Mix the flour with the butter."},
            {"@type": "HowToStep", "text": "Bake."},
        ],
    }, source_kind="manual")


def rows(rid):
    return recipes.get_recipe(rid)["ingredients"]


def side(row, **over):
    return {**{k: row[k] for k in FIELDS}, **over}


def swap(client, rid, row, replacement, expected=None, user="cook"):
    return client.post(f"/api/kitchen/recipes/{rid}/ingredients/{row['id']}/swap",
                       json={"expected": expected or side(row), "replacement": replacement},
                       headers={"X-Test-User": user})


def undo(client, rid, row, done, user="cook"):
    return client.post(f"/api/kitchen/recipes/{rid}/ingredients/{row['id']}/swap/undo",
                       json={"token": done["undo_token"]}, headers={"X-Test-User": user})


def oil(**over):
    return {"food": "olive oil", "quantity": "3", "unit": "tbsp", "notes": "", **over}


def raw_row(rid, ingredient_id):
    with db.connect() as conn:
        return dict(conn.execute("SELECT * FROM recipe_ingredients WHERE id = ?", (ingredient_id,)).fetchone())


def nutrition_row(rid):
    with db.connect() as conn:
        row = conn.execute("SELECT * FROM recipe_nutrition WHERE recipe_id = ?", (rid,)).fetchone()
    return dict(row) if row else None


def revision(rid):
    with db.connect() as conn:
        return conn.execute("SELECT revision FROM recipes WHERE id = ?", (rid,)).fetchone()[0]


def set_refs(rid, refs):
    with db.connect() as conn:
        for position, value in enumerate(refs):
            conn.execute("UPDATE recipe_steps SET ingredient_refs = ? WHERE recipe_id = ? AND position = ?",
                         (json.dumps(value), rid, position))
        conn.commit()


def refs(rid):
    with db.connect() as conn:
        return [json.loads(r[0]) for r in conn.execute(
            "SELECT ingredient_refs FROM recipe_steps WHERE recipe_id = ? ORDER BY position", (rid,))]


def found(q):
    return [r["name"] for r in recipes.list_recipes(q=q)["items"]]


def test_swaps_the_row_in_place_and_returns_an_undo_token(client):
    rid = make()
    butter = rows(rid)[0]
    before = revision(rid) or 0
    resp = swap(client, rid, butter, oil())
    assert resp.status_code == 200, resp.data
    body = resp.get_json()
    new = body["recipe"]["ingredients"][0]
    assert (new["id"], new["position"], new["section"]) == (butter["id"], 0, "Cake")
    assert (new["food"], new["quantity"], new["unit"]) == ("olive oil", "3", "tbsp")
    assert [r["food"] for r in body["recipe"]["ingredients"]] == ["olive oil", "butter", "flour"]
    assert isinstance(body["undo_token"], str) and len(body["undo_token"]) >= 20
    assert body["revision"] == revision(rid) == before + 1
    assert set(body) == {"recipe", "undo_token", "revision"}


def test_slug_and_id_both_work(client):
    rid = make()
    slug = recipes.get_recipe(rid)["slug"]
    done = swap(client, slug, rows(rid)[2], oil(food="rice flour")).get_json()
    assert rows(rid)[2]["food"] == "rice flour"
    assert undo(client, slug, rows(rid)[2], done).status_code == 200
    assert rows(rid)[2]["food"] == "flour"


def test_auth_and_unknown_recipe(client):
    rid = make()
    row = rows(rid)[0]
    anon = client.post(f"/api/kitchen/recipes/{rid}/ingredients/{row['id']}/swap", json={})
    assert anon.status_code == 401
    assert swap(client, "nope", row, oil()).status_code == 404
    other = recipes.save_from_schema({"name": "Other", "recipeIngredient": ["1 egg"]}, source_kind="manual")
    assert swap(client, other, row, oil()).status_code == 409  # a row of another recipe is no row of this one


def test_every_overwritten_field_is_compared(client):
    rid = make()
    butter = rows(rid)[0]
    for over in ({"raw": "50 g butter"}, {"optional": True}, {"scalable": False}, {"section": "Glaze"}):
        resp = swap(client, rid, butter, oil(), expected=side(butter, **over))
        assert resp.status_code == 409 and resp.get_json()["code"] == "ingredient_changed", over
    assert rows(rid)[0]["food"] == "butter"


def test_wrong_row_after_a_reorder_is_a_conflict(client):
    rid = make()
    first, second = rows(rid)[:2]
    # The ids survive here but the two butters trade places: the id now holds the other row.
    with db.connect() as conn:
        for row, other, position in ((first, second, 1), (second, first, 0)):
            conn.execute("UPDATE recipe_ingredients SET position = ?, section = ?, quantity = ?, notes = ?,"
                         " raw = ? WHERE id = ?",
                         (position, other["section"], other["quantity"], other["notes"], other["raw"], row["id"]))
        conn.commit()
    resp = swap(client, rid, first, oil())
    assert resp.status_code == 409 and resp.get_json()["code"] == "ingredient_changed"
    # An editor save rewrites every id: the old one is gone.
    recipes.update_recipe(rid, {"ingredients": [side(r) for r in reversed(rows(rid))]})
    gone = swap(client, rid, first, oil())
    assert gone.status_code == 409 and gone.get_json()["code"] == "ingredient_gone"


def test_two_rapid_applies_only_one_wins(client):
    rid = make()
    butter = rows(rid)[0]
    assert swap(client, rid, butter, oil()).status_code == 200
    again = swap(client, rid, butter, oil(food="margarine"))
    assert again.status_code == 409
    assert rows(rid)[0]["food"] == "olive oil"


def test_concurrent_applies_exactly_one_wins(client):
    rid = make()
    butter = rows(rid)[0]
    codes = []

    def go(food):
        codes.append(swap(client, rid, butter, oil(food=food)).status_code)

    threads = [threading.Thread(target=go, args=(f,)) for f in ("olive oil", "margarine")]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(codes) == [200, 409]


def test_undo_restores_the_exact_row_links_and_nutrition(client):
    rid = make()
    set_refs(rid, [[0], [0, 1, 2], []])
    with db.connect() as conn:
        conn.execute("UPDATE recipe_ingredients SET scalable = 0, quantity_value = 49.5 WHERE id = ?",
                     (rows(rid)[0]["id"],))
        conn.commit()
    butter = rows(rid)[0]
    row, nutrition = raw_row(rid, butter["id"]), nutrition_row(rid)
    done = swap(client, rid, butter, oil()).get_json()
    # Saved links stay on the row: the replacement takes its place.
    assert refs(rid) == [[0], [0, 1, 2], []]
    assert raw_row(rid, butter["id"])["scalable"] == 1 and nutrition_row(rid) != nutrition
    resp = undo(client, rid, butter, done)
    assert resp.status_code == 200, resp.data
    assert raw_row(rid, butter["id"]) == row
    assert refs(rid) == [[0], [0, 1, 2], []]
    assert {k: v for k, v in nutrition_row(rid).items() if k != "updated_at"} == \
        {k: v for k, v in nutrition.items() if k != "updated_at"}
    assert resp.get_json()["revision"] == revision(rid) == done["revision"] + 1
    assert resp.get_json()["recipe"]["ingredients"][0]["food"] == "butter"
    # A token works once.
    again = undo(client, rid, butter, done)
    assert again.status_code == 409 and again.get_json()["code"] == "undo_expired"


@pytest.mark.parametrize("change", ["steps reorder", "raw-only edit", "tags", "name", "manual nutrition",
                                    "image", "step links"])
def test_any_change_after_apply_makes_undo_a_conflict(client, monkeypatch, change):
    rid = make()
    butter = rows(rid)[0]
    done = swap(client, rid, butter, oil()).get_json()
    if change == "steps reorder":
        steps = recipes.get_recipe(rid)["steps"]
        recipes.update_recipe(rid, {"steps": [{"text": s["text"]} for s in reversed(steps)]})
    elif change == "raw-only edit":
        with db.connect() as conn:
            conn.execute("UPDATE recipe_ingredients SET raw = 'x' WHERE id = ?", (butter["id"],))
            recipes._touch(conn, rid)
            conn.commit()
    elif change == "tags":
        recipes.update_recipe(rid, {"tags": ["vegan"]})
    elif change == "name":
        recipes.update_recipe(rid, {"name": "Tart"})
    elif change == "manual nutrition":
        recipes.set_manual_nutrition(rid, {"calories": 100})
    elif change == "image":
        with db.connect() as conn:
            recipes.add_image(conn, rid, "x.jpg")
            conn.commit()
    else:
        monkeypatch.setattr(souschef, "_ask", lambda *a, **k: souschef.StepLinks(
            steps=[souschef.StepLink(step=2, ingredients=[2])]))
        souschef.link_steps(rid)
    resp = undo(client, rid, butter, done)
    assert resp.status_code == 409 and resp.get_json()["code"] == "recipe_changed"
    assert rows(rid)[0]["food"] == "olive oil"


def test_every_recipe_write_moves_the_revision(client, monkeypatch):
    rid = make()
    with db.connect() as conn:
        conn.execute("UPDATE recipes SET revision = NULL WHERE id = ?", (rid,))
        conn.commit()
    seen = [0]

    def moved():
        now = revision(rid)
        assert now is not None and now > seen[-1]
        seen.append(now)

    for patch in ({"ingredients": [side(r) for r in rows(rid)]}, {"steps": ["Bake."]}, {"tags": ["x"]},
                  {"servings": 2}, {"description": "d"}):
        recipes.update_recipe(rid, patch)
        moved()
    recipes.set_manual_nutrition(rid, {"calories": 1})
    moved()
    recipes.set_manual_nutrition(rid, None)
    moved()
    with db.connect() as conn:
        image = recipes.add_image(conn, rid, "a.jpg")
        recipes.add_image(conn, rid, "b.jpg")
        conn.commit()
    moved()
    recipes.set_cover_image(rid, image)
    moved()
    recipes.remove_image(rid, image)
    moved()
    monkeypatch.setattr(souschef, "_ask", lambda *a, **k: souschef.StepLinks(
        steps=[souschef.StepLink(step=0, ingredients=[0])]))
    souschef.link_steps(rid)
    moved()
    recipes.save_from_schema({"name": "Cake", "recipeIngredient": ["1 egg"]}, source_kind="manual",
                             replace_recipe_id=rid)
    moved()


def test_apply_a_apply_b_undo_a_is_a_conflict_and_keeps_b(client):
    rid = make()
    a, b = rows(rid)[0], rows(rid)[2]
    done_a = swap(client, rid, a, oil()).get_json()
    done_b = swap(client, rid, b, oil(food="rice flour")).get_json()
    resp = undo(client, rid, a, done_a)
    assert resp.status_code == 409 and resp.get_json()["code"] == "recipe_changed"
    assert [r["food"] for r in rows(rid)] == ["olive oil", "butter", "rice flour"]
    assert undo(client, rid, b, done_b).status_code == 200
    assert [r["food"] for r in rows(rid)] == ["olive oil", "butter", "flour"]


def test_a_token_is_bound_to_its_user_row_and_recipe_and_expires(client, monkeypatch):
    rid = make()
    butter, flour = rows(rid)[0], rows(rid)[2]
    done = swap(client, rid, butter, oil()).get_json()
    other = recipes.save_from_schema({"name": "Other", "recipeIngredient": ["1 egg"]}, source_kind="manual")
    for resp in (undo(client, rid, butter, done, user="guest"), undo(client, rid, flour, done),
                 undo(client, other, butter, done),
                 undo(client, rid, butter, {"undo_token": "nope"})):
        assert resp.status_code == 409 and resp.get_json()["code"] == "undo_expired"
    clock = recipes.time.monotonic() + recipes.SWAP_UNDO_TTL_S + 1
    monkeypatch.setattr(recipes.time, "monotonic", lambda: clock)
    late = undo(client, rid, butter, done)
    assert late.status_code == 409 and late.get_json()["code"] == "undo_expired"
    assert rows(rid)[0]["food"] == "olive oil"


def test_saved_links_stay_on_the_swapped_row(client):
    """A step linked to the old ingredient now uses its replacement; no step is re-linked from its words."""
    rid = make()
    set_refs(rid, [[0, 1], [0, 1, 2], [2]])
    swap(client, rid, rows(rid)[0], oil())
    assert refs(rid) == [[0, 1], [0, 1, 2], [2]]
    from kitchen.recipes import get_recipe

    assert [s["ingredient_refs"] for s in get_recipe(rid)["steps"]] == [[0, 1], [0, 1, 2], [2]]


def test_auto_nutrition_recomputes_and_manual_stays_pinned(client):
    rid = make()
    before = recipes.get_recipe(rid)["nutrition"]
    assert before["source"] == "auto"
    swap(client, rid, rows(rid)[0], oil(food="butter", quantity="500"))
    after = recipes.get_recipe(rid)["nutrition"]
    assert after["source"] == "auto" and after["per_serving"]["fatContent"] > before["per_serving"]["fatContent"]
    recipes.set_manual_nutrition(rid, {"calories": 321})
    pinned = nutrition_row(rid)
    done = swap(client, rid, rows(rid)[1], oil(food="margarine")).get_json()
    assert nutrition_row(rid) == pinned
    assert undo(client, rid, rows(rid)[1], done).status_code == 200
    assert nutrition_row(rid) == pinned


def test_imported_nutrition_survives_apply_and_undo(client):
    rid = recipes.save_from_schema({
        "name": "Mystery", "recipeYield": "2", "nutrition": {"calories": "321 kcal"},
        "recipeIngredient": [{"food": "zorblax paste", "quantity": "2", "unit": "tbsp"}],
    }, source_kind="import")
    assert recipes.get_recipe(rid)["nutrition"]["per_serving"]["calories"] == 321
    row = rows(rid)[0]
    done = swap(client, rid, row, oil(food="quuxberry")).get_json()
    nutrition = recipes.get_recipe(rid)["nutrition"]
    assert nutrition["source"] == "source" and nutrition["per_serving"]["calories"] == 321
    assert undo(client, rid, row, done).status_code == 200
    assert recipes.get_recipe(rid)["nutrition"]["per_serving"]["calories"] == 321


def test_search_follows_apply_and_undo(client):
    rid = make()
    first, second = rows(rid)[:2]
    swap(client, rid, first, oil(food="margarine", quantity="50", unit="g"))
    done = swap(client, rid, second, oil(food="margarine", quantity="20", unit="g")).get_json()
    assert found("margarine") == ["Cake"] and found("butter") == []
    assert undo(client, rid, second, done).status_code == 200
    assert found("butter") == ["Cake"]


def test_bad_bodies(client):
    rid = make()
    row = rows(rid)[0]
    url = f"/api/kitchen/recipes/{rid}/ingredients/{row['id']}/swap"
    for payload in (
        {}, {"expected": side(row)}, {"expected": {"food": "butter"}, "replacement": oil()},
        {"expected": side(row, optional="no"), "replacement": oil()},
        {"expected": side(row), "replacement": oil(food="  ")},
    ):
        assert client.post(url, json=payload, headers=HEAD).status_code == 400, payload
    for payload in ({}, {"token": 5}, {"token": ""}):
        assert client.post(f"{url}/undo", json=payload, headers=HEAD).status_code == 400, payload
    assert rows(rid)[0]["food"] == "butter"


def test_link_steps_gives_way_to_an_undo_that_landed_while_the_model_answered(client, monkeypatch):
    """Link Steps read the swapped recipe; an Undo restored the links before it wrote: Undo wins."""
    from kitchen import souschef
    from kitchen.recipes import RecipeConflict

    rid = make()
    set_refs(rid, [[0], [0, 1, 2], []])
    butter = rows(rid)[0]
    done = swap(client, rid, butter, oil()).get_json()

    def answer_after_undo(*a, **k):
        assert undo(client, rid, butter, done).status_code == 200
        return souschef.StepLinks(steps=[souschef.StepLink(step=0, ingredients=[1])])

    monkeypatch.setattr(souschef, "_ask", answer_after_undo)
    with pytest.raises(RecipeConflict):
        souschef.link_steps(rid)
    assert refs(rid) == [[0], [0, 1, 2], []]


def fact(food_en, kcal, grams):
    per_100g = {"kcal": kcal, "protein_g": 0, "fat_g": 0, "carbs_g": 0, "fiber_g": 0,
                "sugar_g": 0, "sodium_mg": 0, "cholesterol_mg": 0}
    return {"amount": grams, "amount_max": 0, "unit": "g", "grams": grams, "grams_basis": "stated",
            "food_en": food_en, "per_100g": per_100g, "nutrition_source": "table"}


def grounded():
    """A recipe the grounding tools weighed: its rows carry the server's facts, not the table's numbers."""
    return recipes.save_from_schema({
        "name": "Bread", "servings": 2, "url": "https://example.com/bread",
        "recipeIngredients": [
            {"food": "flour", "quantity": "200", "unit": "g", "notes": "", "raw": "200 g flour",
             "facts": fact("wheat flour", 300, 200)},
            {"food": "butter", "quantity": "50", "unit": "g", "notes": "", "raw": "50 g butter",
             "facts": fact("butter", 100, 50)},
        ],
        "recipeInstructions": [{"text": "Mix the flour and the butter."}],
    }, source_kind="web", trusted_facts=True)


def facts_of(rid, ingredient_id):
    row = raw_row(rid, ingredient_id)
    return {k: row[k] for k in FACT_COLUMNS}


def test_a_swap_drops_the_old_foods_facts_costs_locally_and_undo_restores_them(client, monkeypatch):
    import url_safety

    monkeypatch.setattr(nutrition, "_lookup_enabled", lambda: True)
    nutrition._off_cache.clear()
    lookups = []
    monkeypatch.setattr(url_safety, "safe_get", lambda *a, **k: lookups.append(a) or 1 / 0)
    rid = grounded()
    flour, butter = rows(rid)
    row, nutrition_before = raw_row(rid, butter["id"]), nutrition_row(rid)
    flour_facts = facts_of(rid, flour["id"])
    assert row["grams"] == 50 and row["food_en"] == "butter"
    assert recipes.get_recipe(rid)["nutrition"]["breakdown"][1]["kcal"] == 50

    done = swap(client, rid, butter, oil(food="quuxberry jam", quantity="40", unit="g")).get_json()
    # A new food: none of the old row's facts survive on it; the other row keeps its own.
    assert all(v is None for v in facts_of(rid, butter["id"]).values())
    assert facts_of(rid, flour["id"]) == flour_facts
    after = recipes.get_recipe(rid)["nutrition"]
    assert after["breakdown"][0]["kcal"] == 600
    assert after["breakdown"][1]["kcal"] != 50
    # A grounded recipe costs its unweighed rows from the local table only.
    assert lookups == []

    assert undo(client, rid, butter, done).status_code == 200
    assert raw_row(rid, butter["id"]) == row
    assert {k: v for k, v in nutrition_row(rid).items() if k != "updated_at"} == \
        {k: v for k, v in nutrition_before.items() if k != "updated_at"}
    assert recipes.get_recipe(rid)["nutrition"]["breakdown"][1]["kcal"] == 50


def _stage_and_commit(client, doc, override=None):
    staged = client.post("/api/kitchen/import/schema", json={"json": doc}, headers=HEAD).get_json()
    payload = {"token": staged["token"], "on_duplicate": "replace"}
    if override is not None:
        payload["overrides"] = {"0": override}
    resp = client.post("/api/kitchen/import/commit", json=payload, headers=HEAD)
    assert resp.status_code == 200, resp.data
    return resp.get_json()["ids"]


@pytest.mark.parametrize("path", ["staged import", "staged import with an override", "approved extraction"])
def test_replacing_writes_move_the_revision_and_refuse_an_older_undo(client, path):
    rid = grounded()
    butter = rows(rid)[1]
    done = swap(client, rid, butter, oil()).get_json()
    doc = {"@type": "Recipe", "name": "Bread", "url": "https://example.com/bread", "servings": 2,
           "recipeIngredient": ["200 g flour", "50 g butter"], "recipeInstructions": ["Mix."]}
    if path == "approved extraction":
        assert library.save_pipeline_recipe(doc, None) == rid
    else:
        override = {"name": "Bread", "recipeIngredient": ["200 g flour", "60 g butter"]} \
            if path.endswith("override") else None
        assert _stage_and_commit(client, doc, override) == [rid]
    assert revision(rid) > done["revision"]
    resp = undo(client, rid, butter, done)
    assert resp.status_code == 409 and resp.get_json()["code"] == "recipe_changed"
    assert rows(rid)[1]["food"] == "butter" and rows(rid)[1]["quantity"] in ("50", "60")


def test_a_sous_chef_save_is_a_new_recipe_a_swap_and_undo_work_on(client, monkeypatch):
    import ai_providers

    def no_provider():
        raise ai_providers.ProviderConfigError("none")

    monkeypatch.setattr(ai_providers, "AiSession", no_provider)
    rid = souschef.save_draft({"name": "Stew", "recipeYield": "2", "keywords": [],
                               "recipeIngredient": ["50 g butter", "1 onion"],
                               "recipeInstructions": ["Cook."]}, created_by="cook")
    assert (revision(rid) or 0) == 0
    butter = rows(rid)[0]
    row = raw_row(rid, butter["id"])
    done = swap(client, rid, butter, oil()).get_json()
    assert done["revision"] == 1
    assert undo(client, rid, butter, done).status_code == 200
    assert raw_row(rid, butter["id"]) == row
