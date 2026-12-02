"""A unit written into the quantity ("300g g") reaches Tandoor and Mealie as amount + unit (issue #81)."""

import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from chef import postprocess_recipe  # noqa: E402
from mealie import Mealie  # noqa: E402
from tandoor import Tandoor  # noqa: E402


def _ing(food, quantity, unit="", notes="", section=None):
    item = {"food": food, "quantity": quantity, "unit": unit, "notes": notes, "raw": ""}
    if section is not None:
        item["section"] = section
    return item


SALT_NOTE = "je nach Gehalt der Gemüsebrühe"

# The rows a small extraction model produced for the issue's recipe.
ISSUE_ROWS = [
    _ing("Nudeln", "300g", "g"),
    _ing("weiße Bohnen", "150g", "g"),
    _ing("Gemüsebrühe", "250ml", "ml"),
    _ing("Muskat", "1/3 TL", "TL"),
    _ing("Salz", "1/2 TL", "TL"),
    _ing("Hefeflocken", "2", "EL"),
    _ing("Knoblauch", "2 Zehen"),
    _ing("Salz", "", notes=SALT_NOTE),
    _ing("Kartoffeln", "2 große", notes="mehligkochend"),
]

# (food, amount, unit, amount hidden, note)
EXPECTED = [
    ("Nudeln", 300, "g", False, ""),
    ("weiße Bohnen", 150, "g", False, ""),
    ("Gemüsebrühe", 250, "ml", False, ""),
    ("Muskat", 1 / 3, "TL", False, ""),
    ("Salz", 0.5, "TL", False, ""),
    ("Hefeflocken", 2, "EL", False, ""),
    ("Knoblauch", 2, "Zehen", False, ""),
    ("Salz", 0, None, True, SALT_NOTE),
    ("Kartoffeln", 0, None, True, "2 große, mehligkochend"),
]


def _recipe(items):
    return {"name": "Pasta", "recipeIngredients": [dict(i) for i in items], "recipeInstructions": [{"text": "Kochen."}]}


def _processed(items):
    return postprocess_recipe(_recipe(items), "https://example.com")


def _tandoor_rows(recipe):
    return Tandoor.__new__(Tandoor)._to_tandoor_payload(recipe)["steps"][0]["ingredients"]


def _tandoor_shape(rows):
    return [
        (r["food"]["name"], pytest.approx(r["amount"]), r["unit"]["name"] if r["unit"] else None, r["no_amount"], r["note"])
        for r in rows if not r["is_header"]
    ]


@pytest.mark.parametrize("prepare", [_recipe, _processed], ids=["stored", "postprocessed"])
def test_tandoor_sends_amount_and_unit_for_the_issue_rows(prepare):
    assert _tandoor_shape(_tandoor_rows(prepare(ISSUE_ROWS))) == EXPECTED


def test_tandoor_long_note_is_capped():
    rows = _tandoor_rows(_recipe([_ing("Kartoffeln", "2 große", notes="x" * 300)]))
    assert rows[0]["note"] == ("2 große, " + "x" * 300)[:256]


def test_tandoor_range_sends_the_low_end_without_a_note():
    rows = _tandoor_rows(_recipe([_ing("Hefe", "3-4 g")]))
    assert _tandoor_shape(rows) == [("Hefe", 3, "g", False, "")]


def test_tandoor_conflicting_unit_is_left_for_the_note():
    rows = _tandoor_rows(_recipe([_ing("Milch", "300g", "ml")]))
    assert _tandoor_shape(rows) == [("Milch", 0, "ml", True, "300g")]


def test_tandoor_section_headers_are_unchanged():
    items = [
        _ing("Knoblauch", "2 Zehen", section="Bohnen-Kürbis-Sauce"),
        _ing("weiße Bohnen", "150g", "g", section="Bohnen-Kürbis-Sauce"),
        _ing("Tofu", "200g", section="Chili-Tofu"),
    ]
    for recipe in (_recipe(items), _processed(items)):
        rows = _tandoor_rows(recipe)
        headers = [r for r in rows if r["is_header"]]
        assert headers == [
            {"amount": 0, "unit": None, "food": None, "note": "Bohnen-Kürbis-Sauce", "order": 0,
             "is_header": True, "no_amount": True, "original_text": "Bohnen-Kürbis-Sauce"},
            {"amount": 0, "unit": None, "food": None, "note": "Chili-Tofu", "order": 3,
             "is_header": True, "no_amount": True, "original_text": "Chili-Tofu"},
        ]
        assert _tandoor_shape(rows) == [
            ("Knoblauch", 2, "Zehen", False, ""),
            ("weiße Bohnen", 150, "g", False, ""),
            ("Tofu", 200, "g", False, ""),
        ]


def _mealie_rows(recipe):
    client = Mealie.__new__(Mealie)
    units = {name.lower(): {"id": f"u-{name}", "name": name} for name in ("g", "ml", "TL", "EL", "Zehen")}
    foods = {i["food"].lower(): {"id": f"f-{i['food']}", "name": i["food"]} for i in ISSUE_ROWS + [_ing("Milch", "")]}
    return client._build_update_payload(recipe, {}, units, foods)["recipeIngredient"]


def _mealie_shape(rows):
    return [
        (r["food"]["name"], pytest.approx(r["quantity"] or 0), r["unit"]["name"] if r["unit"] else None,
         r["disableAmount"], r["note"] or "")
        for r in rows
    ]


@pytest.mark.parametrize("prepare", [_recipe, _processed], ids=["stored", "postprocessed"])
def test_mealie_sends_quantity_and_unit_for_the_issue_rows(prepare):
    expected = [
        (food, amount, unit, hidden, note.replace("2 große, ", "2 große | "))
        for food, amount, unit, hidden, note in EXPECTED
    ]
    assert _mealie_shape(_mealie_rows(prepare(ISSUE_ROWS))) == expected


def test_mealie_empty_quantity_payload_is_unchanged():
    row = _mealie_rows(_recipe([_ing("Salz", "", notes=SALT_NOTE)]))[0]
    assert (row["quantity"], row["disableAmount"], row["unit"], row["note"]) == (None, True, None, SALT_NOTE)


def test_mealie_unparsed_quantity_goes_before_notes_and_modifiers():
    item = dict(_ing("Kartoffeln", "2 große", notes="mehligkochend"), modifiers=["geschält"])
    row = _mealie_rows(_recipe([item]))[0]
    assert (row["quantity"], row["disableAmount"], row["note"]) == (0, True, "2 große | mehligkochend | geschält")


def test_mealie_range_sends_the_low_end_without_a_note():
    row = _mealie_rows(_recipe([_ing("Milch", "1-2", "ml")]))[0]
    assert (row["quantity"], row["disableAmount"], row["note"]) == (1.0, False, None)
