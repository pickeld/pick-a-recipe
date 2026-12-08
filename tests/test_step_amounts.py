"""Amounts written in step text follow the serving count; steps name the ingredients they use."""

import json
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from kitchen import db, images  # noqa: E402
from kitchen.step_amounts import scale_step_text  # noqa: E402


@pytest.fixture
def kitchen(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_FILE", str(tmp_path / "test.db"))
    monkeypatch.setattr(db, "IMAGES_DIR", str(tmp_path / "images"))
    monkeypatch.setattr(images, "IMAGES_DIR", str(tmp_path / "images"))
    monkeypatch.setattr(db, "_initialized_for", None)
    db.migrate()
    return tmp_path


ONIONS = {"food": "onions", "quantity_value": 3.0, "unit": "", "scalable": 1}


@pytest.mark.parametrize("text, factor, expected", [
    ("Add 2 tbsp olive oil.", 2, "Add 4 tbsp olive oil."),
    ("Add 1 cup of water.", 1.5, "Add 1½ cups of water."),
    ("Add 2 Cups of water.", 0.5, "Add 1 Cup of water."),
    ("Add 3/4 cup sugar.", 2, "Add 1½ cups sugar."),
    ("Stir in 200g flour and 1/2 tsp salt.", 2, "Stir in 400g flour and 1 tsp salt."),
    ("Pour 2-3 cups of stock.", 2, "Pour 4–6 cups of stock."),
    ("Add 1½ cups milk.", 2, "Add 3 cups milk."),
    ("מוסיפים 2 כפות שמן זית.", 2, "מוסיפים 4 כפות שמן זית."),
    ("מוסיפים ב-2 כוסות מים.", 0.5, "מוסיפים ב-1 כוס מים."),
    ("מחממים 2 כפות שמן.", 0.5, "מחממים 1 כף שמן."),
    ("מוסיפים 1 כפית פפריקה.", 3, "מוסיפים 3 כפיות פפריקה."),
    ("Add 2 tsp salt.", 0.5, "Add 1 tsp salt."),
])
def test_amounts_with_a_unit_scale(text, factor, expected):
    assert scale_step_text(text, factor) == expected


@pytest.mark.parametrize("text", [
    "Bake at 180°C for 20 minutes.",
    "Simmer for 2 hours.",
    "Do step 2 first.",
    "Add 2 lemons.",
    "Add 2 liters of water later in 1,000 g batches.",
    "Mix 2.5.5 g",
])
def test_other_numbers_stay(text):
    scaled = scale_step_text(text, 2)
    for kept in ("180°C", "20 minutes", "2 hours", "step 2", "2 lemons", "2.5.5 g"):
        if kept in text:
            assert kept in scaled
    assert "1,000 g" not in text or "1,000 g" in scaled


def test_no_change_at_the_stored_count():
    text = "Add 2 tbsp olive oil and 3 onions."
    assert scale_step_text(text, 1, [ONIONS]) == text
    assert scale_step_text(text, 1.0000000001, [ONIONS]) == text


def test_a_count_scales_when_it_is_the_ingredients_own_quantity():
    assert scale_step_text("Fry the 3 chopped onions.", 2, [ONIONS]) == "Fry the 6 chopped onions."
    # Another number before the same word is not the ingredient's amount.
    assert scale_step_text("Fry the 2 onions.", 2, [ONIONS]) == "Fry the 2 onions."
    # An ingredient that does not scale keeps its count.
    assert scale_step_text("Fry the 3 onions.", 2, [{**ONIONS, "scalable": 0}]) == "Fry the 3 onions."


def test_hebrew_count_and_unit_in_one_step():
    onions = {"food": "בצלים", "quantity_value": 3.0, "unit": "", "scalable": 1}
    text = "מטגנים 3 בצלים קצוצים ב-2 כפות שמן."
    assert scale_step_text(text, 2, [onions]) == "מטגנים 6 בצלים קצוצים ב-4 כפות שמן."


def _goulash():
    return {
        "name": "מרק גולאש עם קבנוס",
        "recipeYield": "4 מנות",
        "inLanguage": "he",
        "recipeIngredient": ["2 כפות שמן זית", "3 בצלים קצוצים", "500 גרם בשר בקר"],
        "recipeInstructions": [
            {"@type": "HowToStep", "text": "מחממים שמן זית בסיר גדול ומטגנים את הבצל עד להזהבה קלה."},
            {"@type": "HowToStep", "text": "מוסיפים 500 גרם בשר ומבשלים."},
        ],
    }


def test_get_recipe_scales_step_text_and_links_ingredients(kitchen):
    from kitchen.recipes import get_recipe, save_from_schema

    rid = save_from_schema(_goulash())
    base = get_recipe(rid)
    by_food = {i["food"]: i["position"] for i in base["ingredients"]}
    # "הבצל" in the step names the ingredient "בצלים קצוצים": the step lists both.
    first = base["steps"][0]["ingredient_refs"]
    assert by_food["שמן זית"] in first and by_food["בצלים קצוצים"] in first
    assert by_food["בשר בקר"] not in first
    assert base["steps"][1]["text"] == "מוסיפים 500 גרם בשר ומבשלים."

    double = get_recipe(rid, servings=8)
    assert double["steps"][1]["text"] == "מוסיפים 1000 גרם בשר ומבשלים."
    assert double["steps"][1]["timers"] == base["steps"][1]["timers"]
    onions = next(i for i in double["ingredients"] if i["food"] == "בצלים קצוצים")
    assert onions["display_quantity"] == "6"
    # The stored step is untouched.
    assert get_recipe(rid)["steps"][1]["text"] == "מוסיפים 500 גרם בשר ומבשלים."


def test_stored_links_win_over_name_matching(kitchen):
    from kitchen.db import connect
    from kitchen.recipes import get_recipe, save_from_schema

    rid = save_from_schema(_goulash())
    beef = next(i["position"] for i in get_recipe(rid)["ingredients"] if i["food"] == "בשר בקר")
    with connect() as conn:
        conn.execute(
            "UPDATE recipe_steps SET ingredient_refs = ? WHERE recipe_id = ? AND position = 0",
            (json.dumps([beef]), rid),
        )
        conn.commit()
    assert get_recipe(rid)["steps"][0]["ingredient_refs"] == [beef]


def test_translation_steps_scale_too(kitchen):
    from kitchen import translate
    from kitchen.db import connect
    from kitchen.recipes import get_recipe, save_from_schema

    rid = save_from_schema(_goulash())
    words = {
        "name": "Goulash soup", "description": "",
        "ingredients": [
            {"food": "olive oil", "notes": "", "section": ""},
            {"food": "onions", "notes": "chopped", "section": ""},
            {"food": "beef", "notes": "", "section": ""},
        ],
        "steps": [
            {"text": "Heat the oil and fry the 3 onions.", "section": ""},
            {"text": "Add 500 g beef and cook.", "section": ""},
        ],
    }
    with connect() as conn:
        conn.execute(
            "INSERT INTO recipe_translations(recipe_id, lang, payload, source_hash) VALUES (?, 'en', ?, 'x')",
            (rid, json.dumps(words)),
        )
        conn.commit()
    assert get_recipe(rid)["servings"] == 4
    same = translate.get_translation(rid, "en")
    assert same["steps"][1]["text"] == "Add 500 g beef and cook."
    double = translate.get_translation(rid, "en", servings=8)
    assert double["steps"][0]["text"] == "Heat the oil and fry the 6 onions."
    assert double["steps"][1]["text"] == "Add 1000 g beef and cook."


def test_a_shared_word_does_not_link_both_ingredients():
    from kitchen.recipes import _link_ingredients

    foods = [{"position": 0, "food": "מרק בקר"}, {"position": 1, "food": "בשר בקר חתוך לקוביות"}]
    # "בקר" names both; the step that says "בשר בקר" is about the meat, the broth step about the broth.
    assert _link_ingredients("מטגנים בשר בקר", foods) == [1]
    assert _link_ingredients("יוצקים מרק בקר", foods) == [0]
    beef = [{"position": 0, "food": "beef broth"}, {"position": 1, "food": "beef"}]
    assert _link_ingredients("Brown the beef.", beef) == [1]
    assert _link_ingredients("Add the beef broth.", beef) == [0, 1]
