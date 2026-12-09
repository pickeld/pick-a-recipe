"""POST /recipes/<id>/ingredients/<ingredient_id>/swap: a conditional single-row replace with undo."""

import json
import os
import sys
import threading

import pytest
from flask import Flask

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from kitchen import db, images, recipes, recipes_api, web  # noqa: E402

FIELDS = ("food", "quantity", "unit", "notes", "section")


@pytest.fixture
def client(tmp_path, monkeypatch):
    from flask import request

    monkeypatch.setattr(db, "DB_FILE", str(tmp_path / "test.db"))
    monkeypatch.setattr(db, "IMAGES_DIR", str(tmp_path / "images"))
    monkeypatch.setattr(images, "IMAGES_DIR", str(tmp_path / "images"))
    monkeypatch.setattr(db, "_initialized_for", None)
    db.migrate()
    monkeypatch.setattr(web, "_current_user", lambda: request.headers.get("X-Test-User"))
    app = Flask(__name__)
    app.register_blueprint(recipes_api.bp, url_prefix="/api/kitchen")
    return app.test_client()


def make():
    rid = recipes.save_from_schema({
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
    return rid


def rows(rid):
    return recipes.get_recipe(rid)["ingredients"]


def side(row):
    return {k: row[k] for k in FIELDS}


def swap(client, rid, row, replacement, expected=None, **extra):
    return client.post(f"/api/kitchen/recipes/{rid}/ingredients/{row['id']}/swap",
                       json={"expected": expected or side(row), "replacement": replacement, **extra},
                       headers={"X-Test-User": "cook"})


def oil(**over):
    return {"food": "olive oil", "quantity": "3", "unit": "tbsp", "notes": "", **over}


def set_refs(rid, refs):
    with db.connect() as conn:
        for position, value in enumerate(refs):
            conn.execute("UPDATE recipe_steps SET ingredient_refs = ? WHERE recipe_id = ? AND position = ?",
                         (json.dumps(value), rid, position))
        conn.commit()


def refs(rid):
    return [s["ingredient_refs"] for s in recipes.get_recipe(rid)["steps"]]


def test_swaps_the_row_in_place_and_returns_the_previous_one(client):
    rid = make()
    butter = rows(rid)[0]
    resp = swap(client, rid, butter, oil())
    assert resp.status_code == 200, resp.data
    body = resp.get_json()
    new = body["recipe"]["ingredients"][0]
    assert (new["id"], new["position"], new["section"]) == (butter["id"], 0, "Cake")
    assert (new["food"], new["quantity"], new["unit"]) == ("olive oil", "3", "tbsp")
    assert body["previous"]["food"] == "butter" and body["previous"]["raw"] == butter["raw"]
    assert body["applied"]["food"] == "olive oil"
    assert [r["food"] for r in body["recipe"]["ingredients"]] == ["olive oil", "butter", "flour"]


def test_slug_and_id_both_work(client):
    rid = make()
    slug = recipes.get_recipe(rid)["slug"]
    assert swap(client, slug, rows(rid)[2], oil(food="rice flour")).status_code == 200
    assert rows(rid)[2]["food"] == "rice flour"


def test_auth_and_unknown_recipe(client):
    rid = make()
    row = rows(rid)[0]
    anon = client.post(f"/api/kitchen/recipes/{rid}/ingredients/{row['id']}/swap", json={})
    assert anon.status_code == 401
    assert swap(client, "nope", row, oil()).status_code == 404
    other = recipes.save_from_schema({"name": "Other", "recipeIngredient": ["1 egg"]}, source_kind="manual")
    assert swap(client, other, row, oil()).status_code == 409  # a row of another recipe is no row of this one


def test_wrong_row_after_a_reorder_is_a_conflict(client):
    rid = make()
    first, second = rows(rid)[:2]
    # The ids survive here but the two butters trade places: the id now holds the other row.
    with db.connect() as conn:
        for row, position, section in ((first, 1, "Glaze"), (second, 0, "Cake")):
            conn.execute("UPDATE recipe_ingredients SET position = ?, section = ?, quantity = ?, notes = ?"
                         " WHERE id = ?", (position, section, second["quantity"] if row is first else first["quantity"],
                                           second["notes"] if row is first else first["notes"], row["id"]))
        conn.commit()
    resp = swap(client, rid, first, oil())
    assert resp.status_code == 409 and resp.get_json()["code"] == "ingredient_changed"
    assert [r["food"] for r in rows(rid)] == ["butter", "butter", "flour"]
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


def undo(client, rid, applied_row, body):
    prev = body["previous"]
    return swap(client, rid, applied_row, {k: prev[k] for k in (*FIELDS, "raw")}, expected=body["applied"],
                links=prev["links"])


def test_apply_a_apply_b_undo_a_keeps_b(client):
    rid = make()
    a, b = rows(rid)[0], rows(rid)[2]
    done_a = swap(client, rid, a, oil()).get_json()
    swap(client, rid, b, oil(food="rice flour"))
    resp = undo(client, rid, a, done_a)
    assert resp.status_code == 200, resp.data
    assert [(r["food"], r["quantity"], r["unit"], r["notes"]) for r in rows(rid)] == [
        ("butter", "50", "g", "melted"), ("butter", "20", "g", ""), ("rice flour", "3", "tbsp", "")]
    assert rows(rid)[0]["raw"] == a["raw"]


def test_a_second_change_to_the_same_row_makes_undo_a_conflict(client):
    rid = make()
    a = rows(rid)[0]
    done_a = swap(client, rid, a, oil()).get_json()
    swap(client, rid, a, oil(food="margarine"), expected=done_a["applied"])
    resp = undo(client, rid, a, done_a)
    assert resp.status_code == 409
    assert rows(rid)[0]["food"] == "margarine"


def test_only_this_ingredients_links_change_and_undo_restores_them(client):
    rid = make()
    set_refs(rid, [[0, 1], [0, 1, 2], [2]])  # ids by position: butter, butter, flour
    butter = rows(rid)[0]
    done = swap(client, rid, butter, oil()).get_json()
    # Step 1 names no olive oil: its link to row 0 goes, the others (an AI link to 2 too) stay.
    assert refs(rid) == [[1], [1, 2], [2]]
    assert done["previous"]["links"] == [0, 1]
    swap(client, rid, rows(rid)[2], oil(food="rice flour"))
    assert undo(client, rid, butter, done).status_code == 200
    # Step 2 lost its link to the flour when that row was swapped; the undo gave back the butter's.
    assert refs(rid) == [[0, 1], [0, 1, 2], []]


def test_a_new_food_is_linked_where_a_step_names_it(client):
    rid = make()
    set_refs(rid, [[0], [2], [2]])
    swap(client, rid, rows(rid)[1], oil(food="bake"))
    assert refs(rid) == [[0], [2], [1, 2]]


def test_auto_nutrition_recomputes_and_manual_stays_pinned(client):
    rid = make()
    before = recipes.get_recipe(rid)["nutrition"]
    assert before["source"] == "auto"
    swap(client, rid, rows(rid)[0], oil(food="butter", quantity="500"))
    after = recipes.get_recipe(rid)["nutrition"]
    assert after["source"] == "auto" and after["per_serving"]["fatContent"] > before["per_serving"]["fatContent"]
    recipes.set_manual_nutrition(rid, {"calories": 321})
    pinned = recipes.get_recipe(rid)["nutrition"]
    swap(client, rid, rows(rid)[1], oil(food="margarine"))
    kept = recipes.get_recipe(rid)["nutrition"]
    assert kept["source"] == "manual" and kept["per_serving"] == pinned["per_serving"]


def test_bad_bodies(client):
    rid = make()
    row = rows(rid)[0]
    url = f"/api/kitchen/recipes/{rid}/ingredients/{row['id']}/swap"
    head = {"X-Test-User": "cook"}
    for payload in (
        {}, {"expected": side(row)}, {"expected": {"food": "butter"}, "replacement": oil()},
        {"expected": side(row), "replacement": oil(food="  ")},
        {"expected": side(row), "replacement": oil(), "links": [99]},
        {"expected": side(row), "replacement": oil(), "links": "all"},
    ):
        assert client.post(url, json=payload, headers=head).status_code == 400, payload
    assert rows(rid)[0]["food"] == "butter"
