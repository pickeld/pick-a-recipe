"""Ingredient sections ("Sauce", "Marinade") survive the Tandoor and Mealie exports (issue #75)."""

import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from mealie import Mealie  # noqa: E402
from tandoor import Tandoor  # noqa: E402


def _ing(food, section=None, quantity="1", unit="", raw=None):
    item = {"food": food, "quantity": quantity, "unit": unit, "notes": "", "raw": raw if raw is not None else f"{quantity} {food}"}
    if section is not None:
        item["section"] = section
    return item


def _recipe(items):
    return {"name": "Skewers", "recipeIngredients": items, "recipeInstructions": [{"text": "Grill."}]}


def _tandoor_rows(items):
    payload = Tandoor.__new__(Tandoor)._to_tandoor_payload(_recipe(items))
    assert len(payload["steps"]) == 1
    return payload["steps"][0]["ingredients"]


def test_tandoor_emits_a_header_row_before_each_section():
    rows = _tandoor_rows([
        _ing("onion", "Sauce"), _ing("tomato", "Sauce"),
        _ing("onion", "Marinade"),
    ])
    shape = [(r["is_header"], r["note"] if r["is_header"] else r["food"]["name"]) for r in rows]
    assert shape == [
        (True, "Sauce"), (False, "onion"), (False, "tomato"),
        (True, "Marinade"), (False, "onion"),
    ]
    orders = [r["order"] for r in rows]
    assert orders == sorted(set(orders))
    header = rows[0]
    assert header == {
        "amount": 0, "unit": None, "food": None, "note": "Sauce", "order": 0,
        "is_header": True, "no_amount": True, "original_text": "Sauce",
    }


def test_tandoor_payload_without_sections_is_unchanged():
    items = [_ing("pasta", quantity="200", unit="g"), "not a dict", _ing("", raw=""), _ing("salt", quantity="")]
    rows = _tandoor_rows(items)
    assert [r["is_header"] for r in rows] == [False, False]
    assert [r["order"] for r in rows] == [0, 3]
    assert rows[0] == {
        "amount": 200.0, "unit": {"name": "g"}, "food": {"name": "pasta"}, "note": "",
        "order": 0, "is_header": False, "no_amount": False, "original_text": "200 pasta",
    }
    with_empty = _tandoor_rows([dict(i, section="") if isinstance(i, dict) else i for i in items])
    assert with_empty == rows


def test_tandoor_unsectioned_rows_before_a_section_get_no_header():
    rows = _tandoor_rows([_ing("salt"), _ing("onion", "Sauce")])
    assert [r["is_header"] for r in rows] == [False, True, False]


def test_tandoor_section_whose_items_are_all_skipped_gets_no_header():
    rows = _tandoor_rows([_ing("", "Garnish", raw=""), _ing("onion", "Sauce")])
    assert [(r["is_header"], r["note"]) for r in rows] == [(True, "Sauce"), (False, "")]


def test_tandoor_never_creates_a_food_named_after_a_section():
    rows = _tandoor_rows([_ing("onion", "Sauce"), _ing("onion", "Marinade")])
    foods = [r["food"]["name"] for r in rows if r["food"]]
    assert foods == ["onion", "onion"]


def _mealie_ingredients(items):
    client = Mealie.__new__(Mealie)
    units = {"g": {"id": "u1", "name": "g"}}
    foods = {name: {"id": f"f-{name}", "name": name} for name in ("onion", "tomato", "salt")}
    payload = client._build_update_payload(_recipe(items), {}, units, foods)
    return payload["recipeIngredient"]


def test_mealie_sets_title_on_first_row_of_each_section():
    rows = _mealie_ingredients([
        _ing("salt"),
        _ing("onion", "Sauce"), _ing("tomato", "Sauce"),
        _ing("onion", "Marinade"),
    ])
    assert [r["title"] for r in rows] == [None, "Sauce", None, "Marinade"]
    assert [r["food"]["name"] for r in rows] == ["salt", "onion", "tomato", "onion"]


def test_mealie_without_sections_has_no_titles():
    rows = _mealie_ingredients([_ing("onion"), _ing("tomato")])
    assert [r["title"] for r in rows] == [None, None]
