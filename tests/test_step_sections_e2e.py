"""One recipe through every hop: Chef postprocess, preview confirm, Tandoor and
Mealie payloads, the kitchen library, its JSON export and a re-import of that
export. Step and ingredient sections, and step order, must survive each hop,
and a recipe without sections must come out exactly as it did before step
sections existed (issue #75).
"""

import copy
import json
import os
import sys
from unittest import mock

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import nutrition  # noqa: E402
from chef import apply_confirmed_recipe, postprocess_recipe  # noqa: E402
from kitchen import db, images  # noqa: E402
from mealie import Mealie  # noqa: E402
from tandoor import Tandoor  # noqa: E402

URL = "https://example.com/recipes/chicken-tahini"


@pytest.fixture
def kitchen(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_FILE", str(tmp_path / "test.db"))
    monkeypatch.setattr(db, "IMAGES_DIR", str(tmp_path / "images"))
    monkeypatch.setattr(images, "IMAGES_DIR", str(tmp_path / "images"))
    monkeypatch.setattr(db, "_initialized_for", None)
    db.migrate()
    with mock.patch.object(nutrition, "_lookup_enabled", return_value=False):
        yield tmp_path


def _ing(food, quantity, unit, section=None):
    raw = " ".join(p for p in (quantity, unit, food) if p)
    item = {"food": food, "quantity": quantity, "unit": unit, "notes": "", "raw": raw}
    if section is not None:
        item["section"] = section
    return item


def _chain(source: dict, patch: dict) -> dict:
    """Every hop's output, keyed by hop name."""
    from kitchen.importers import clean_schema, find_schema_recipes, mealie_to_schema, tandoor_to_schema
    from kitchen.library import save_pipeline_recipe
    from kitchen.recipes import get_recipe, recipe_to_schema, save_from_schema

    out = {}
    out["postprocess"] = postprocess_recipe(copy.deepcopy(source), URL)
    out["confirmed"] = apply_confirmed_recipe(copy.deepcopy(out["postprocess"]), copy.deepcopy(patch))
    confirmed = out["confirmed"]

    out["tandoor"] = Tandoor.__new__(Tandoor)._to_tandoor_payload(copy.deepcopy(confirmed))
    out["tandoor_import"] = tandoor_to_schema(copy.deepcopy(out["tandoor"]))

    units = {i["unit"].lower(): {"id": f"u-{i['unit']}", "name": i["unit"]}
             for i in confirmed["recipeIngredients"] if i["unit"]}
    foods = {i["food"].lower(): {"id": f"f-{i['food']}", "name": i["food"]}
             for i in confirmed["recipeIngredients"]}
    mealie = Mealie.__new__(Mealie)
    mealie._name = "Mealie"
    out["mealie"] = mealie._build_update_payload(copy.deepcopy(confirmed), {}, units, foods)
    out["mealie_import"] = mealie_to_schema(copy.deepcopy(out["mealie"]))

    rid = save_pipeline_recipe(copy.deepcopy(confirmed), None)
    out["stored"] = get_recipe(rid)
    out["export"] = recipe_to_schema(rid)
    # The kitchen's Schema.org JSON import: parse the downloaded file, clean, save.
    [reimport] = [clean_schema(r) for r in find_schema_recipes(json.loads(json.dumps(out["export"])))]
    reimport["name"] = f"{reimport['name']} (copy)"
    reimport["url"] = ""
    out["reimported"] = get_recipe(save_from_schema(reimport, source_kind="import"))
    return out


def _runs(steps):
    return [(s.get("section", ""), s["text"]) for s in steps]


def _stored_runs(recipe):
    return [(s["section"], s["text"]) for s in recipe["steps"]]


def _ing_runs(recipe):
    return [(i["section"], i["food"]) for i in recipe["ingredients"]]


# ===== A recipe with step and ingredient sections =====

SECTIONED_SOURCE = {
    "name": "Chicken with tahini",
    "description": "Grilled marinated chicken with tahini sauce.",
    "recipeYield": "4 servings",
    "recipeIngredients": [
        _ing("chicken thighs", "500", "g", ""),
        _ing("olive oil", "2", "tbsp", "Marinade"),
        _ing("paprika", "1", "tsp", "marinade"),
        _ing("tahini", "4", "tbsp", "Sauce"),
        _ing("lemon", "1", "", "Sauce"),
    ],
    # As the model returns it, with one legacy HowToSection group mixed in.
    "recipeInstructions": [
        {"text": " Pat the chicken dry. ", "section": ""},
        {"text": "Mix oil and paprika.", "section": "Marinade"},
        {"text": "Marinate the chicken for an hour.", "section": "marinade"},
        {"@type": "HowToSection", "name": "Sauce", "itemListElement": [
            "Whisk tahini with lemon and water.",
        ]},
        {"text": "Grill the chicken.", "section": "Grill"},
        {"text": "Serve with the sauce.", "section": ""},
    ],
}

# What the preview edit form sends: raw rows, one step edited, an empty row
# left behind after "Add step".
SECTIONED_PATCH = {
    "recipeInstructions": [
        {"@type": "HowToStep", "text": "Pat the chicken dry."},
        {"@type": "HowToStep", "text": "Mix oil and paprika.", "section": "Marinade"},
        {"@type": "HowToStep", "text": "Marinate the chicken for 2 hours. ", "section": "Marinade"},
        {"@type": "HowToStep", "text": "Whisk tahini with lemon and water.", "section": "Sauce"},
        {"@type": "HowToStep", "text": "", "section": "Sauce"},
        {"@type": "HowToStep", "text": "Grill the chicken.", "section": "Grill"},
        {"@type": "HowToStep", "text": "Serve with the sauce."},
    ],
}

EXPECTED_STEPS = [
    ("", "Pat the chicken dry."),
    ("Marinade", "Mix oil and paprika."),
    ("Marinade", "Marinate the chicken for 2 hours."),
    ("Sauce", "Whisk tahini with lemon and water."),
    ("Grill", "Grill the chicken."),
    ("", "Serve with the sauce."),
]

EXPECTED_INGREDIENTS = [
    ("", "chicken thighs"),
    ("Marinade", "olive oil"), ("Marinade", "paprika"),
    ("Sauce", "tahini"), ("Sauce", "lemon"),
]


def test_sections_survive_every_hop(kitchen):
    out = _chain(SECTIONED_SOURCE, SECTIONED_PATCH)

    assert _runs(out["postprocess"]["recipeInstructions"]) == [
        ("", "Pat the chicken dry."),
        ("Marinade", "Mix oil and paprika."),
        ("Marinade", "Marinate the chicken for an hour."),
        ("Sauce", "Whisk tahini with lemon and water."),
        ("Grill", "Grill the chicken."),
        ("", "Serve with the sauce."),
    ]
    assert [(i["section"], i["food"]) for i in out["postprocess"]["recipeIngredients"]] == EXPECTED_INGREDIENTS
    assert _runs(out["confirmed"]["recipeInstructions"]) == EXPECTED_STEPS
    assert "section" not in out["confirmed"]["recipeInstructions"][0]

    tandoor_steps = out["tandoor"]["steps"]
    assert [(s["show_as_header"], s["name"] if s["show_as_header"] else s["instruction"]) for s in tandoor_steps] == [
        (False, "Pat the chicken dry."),
        (True, "Marinade"), (False, "Mix oil and paprika."), (False, "Marinate the chicken for 2 hours."),
        (True, "Sauce"), (False, "Whisk tahini with lemon and water."),
        (True, "Grill"), (False, "Grill the chicken."),
        (False, "Serve with the sauce."),
    ]
    assert [s["order"] for s in tandoor_steps] == list(range(len(tandoor_steps)))
    rows = tandoor_steps[0]["ingredients"]
    assert [(r["is_header"], r["note"] if r["is_header"] else r["food"]["name"]) for r in rows] == [
        (False, "chicken thighs"),
        (True, "Marinade"), (False, "olive oil"), (False, "paprika"),
        (True, "Sauce"), (False, "tahini"), (False, "lemon"),
    ]
    # Headings show only where a section starts, so the final unsectioned step
    # reads as part of "Grill" after a Tandoor round trip (accepted limitation).
    assert _runs(out["tandoor_import"]["recipeInstructions"]) == EXPECTED_STEPS[:-1] + [("Grill", "Serve with the sauce.")]
    assert [(i["section"], i["food"]) for i in out["tandoor_import"]["recipeIngredients"]] == EXPECTED_INGREDIENTS

    mealie_steps = out["mealie"]["recipeInstructions"]
    assert [(s["title"], s["text"]) for s in mealie_steps] == [
        ("", "Pat the chicken dry."),
        ("Marinade", "Mix oil and paprika."), ("", "Marinate the chicken for 2 hours."),
        ("Sauce", "Whisk tahini with lemon and water."),
        ("Grill", "Grill the chicken."),
        ("", "Serve with the sauce."),
    ]
    assert [r["title"] for r in out["mealie"]["recipeIngredient"]] == [None, "Marinade", None, "Sauce", None]
    assert _runs(out["mealie_import"]["recipeInstructions"]) == EXPECTED_STEPS[:-1] + [("Grill", "Serve with the sauce.")]
    assert [(i["section"], i["food"]) for i in out["mealie_import"]["recipeIngredients"]] == EXPECTED_INGREDIENTS

    assert _stored_runs(out["stored"]) == EXPECTED_STEPS
    assert _ing_runs(out["stored"]) == EXPECTED_INGREDIENTS

    assert out["export"]["recipeInstructions"] == [
        {"@type": "HowToStep", "text": "Pat the chicken dry."},
        {"@type": "HowToSection", "name": "Marinade", "itemListElement": [
            {"@type": "HowToStep", "text": "Mix oil and paprika."},
            {"@type": "HowToStep", "text": "Marinate the chicken for 2 hours."},
        ]},
        {"@type": "HowToSection", "name": "Sauce", "itemListElement": [
            {"@type": "HowToStep", "text": "Whisk tahini with lemon and water."},
        ]},
        {"@type": "HowToSection", "name": "Grill", "itemListElement": [
            {"@type": "HowToStep", "text": "Grill the chicken."},
        ]},
        {"@type": "HowToStep", "text": "Serve with the sauce."},
    ]
    assert _stored_runs(out["reimported"]) == EXPECTED_STEPS
    assert _ing_runs(out["reimported"]) == EXPECTED_INGREDIENTS

    # The export, sent back through Chef (e.g. as a web page's structured data), flattens the same way.
    again = postprocess_recipe(json.loads(json.dumps(out["export"])), URL)
    assert _runs(again["recipeInstructions"]) == EXPECTED_STEPS


# ===== A recipe without sections: every hop as before step sections =====

PLAIN_SOURCE = {
    "name": "Tomato pasta",
    "description": "A weeknight pasta.",
    "recipeYield": "2 servings",
    "recipeIngredients": [
        _ing("pasta", "200", "g"),
        _ing("tomatoes", "400", "g", ""),
        _ing("olive oil", "2", "tbsp"),
    ],
    "recipeInstructions": [
        {"text": " Boil the pasta. "},
        {"text": "Simmer the tomatoes in olive oil.", "section": ""},
        "Toss and serve.",
    ],
}

PLAIN_PATCH = {
    "recipeInstructions": [
        {"@type": "HowToStep", "text": "Boil the pasta for 10 minutes. "},
        {"@type": "HowToStep", "text": "Simmer the tomatoes in olive oil."},
        {"@type": "HowToStep", "text": ""},
        {"@type": "HowToStep", "text": "Toss and serve."},
    ],
}

PLAIN_STEPS = [
    {"@type": "HowToStep", "text": "Boil the pasta for 10 minutes."},
    {"@type": "HowToStep", "text": "Simmer the tomatoes in olive oil."},
    {"@type": "HowToStep", "text": "Toss and serve."},
]


def _tandoor_step(text, order, ingredients=None):
    return {
        "instruction": text, "ingredients": ingredients or [], "order": order, "time": 0,
        "name": "", "show_as_header": False, "show_ingredients_table": False,
    }


def _tandoor_row(food, amount, unit, raw, order):
    return {
        "amount": amount, "unit": {"name": unit} if unit else None, "food": {"name": food}, "note": "",
        "order": order, "is_header": False, "no_amount": False, "original_text": raw,
    }


def _mealie_step(text):
    return {"title": "", "summary": "", "text": text, "ingredientReferences": []}


def test_recipe_without_sections_is_unchanged_at_every_hop(kitchen):
    out = _chain(PLAIN_SOURCE, PLAIN_PATCH)

    assert out["postprocess"]["recipeInstructions"] == [
        {"@type": "HowToStep", "text": "Boil the pasta."},
        {"@type": "HowToStep", "text": "Simmer the tomatoes in olive oil."},
        {"@type": "HowToStep", "text": "Toss and serve."},
    ]
    assert out["confirmed"]["recipeInstructions"] == PLAIN_STEPS
    assert out["confirmed"]["recipeIngredients"] == [
        {"food": "pasta", "quantity": "200", "unit": "g", "notes": "", "raw": "200 g pasta", "section": ""},
        {"food": "tomatoes", "quantity": "400", "unit": "g", "notes": "", "raw": "400 g tomatoes", "section": ""},
        {"food": "olive oil", "quantity": "2", "unit": "tbsp", "notes": "", "raw": "2 tbsp olive oil", "section": ""},
    ]

    assert out["tandoor"]["steps"] == [
        _tandoor_step("Boil the pasta for 10 minutes.", 0, [
            _tandoor_row("pasta", 200.0, "g", "200 g pasta", 0),
            _tandoor_row("tomatoes", 400.0, "g", "400 g tomatoes", 1),
            _tandoor_row("olive oil", 2.0, "tbsp", "2 tbsp olive oil", 2),
        ]),
        _tandoor_step("Simmer the tomatoes in olive oil.", 1),
        _tandoor_step("Toss and serve.", 2),
    ]
    assert out["tandoor_import"]["recipeInstructions"] == PLAIN_STEPS

    assert out["mealie"]["recipeInstructions"] == [_mealie_step(s["text"]) for s in PLAIN_STEPS]
    assert [r["title"] for r in out["mealie"]["recipeIngredient"]] == [None, None, None]
    assert out["mealie_import"]["recipeInstructions"] == PLAIN_STEPS

    assert _stored_runs(out["stored"]) == [("", s["text"]) for s in PLAIN_STEPS]
    assert _ing_runs(out["stored"]) == [("", "pasta"), ("", "tomatoes"), ("", "olive oil")]
    assert out["export"]["recipeInstructions"] == PLAIN_STEPS
    assert [i["section"] for i in out["export"]["recipeIngredients"]] == ["", "", ""]
    assert _stored_runs(out["reimported"]) == _stored_runs(out["stored"])
    assert _ing_runs(out["reimported"]) == _ing_runs(out["stored"])
