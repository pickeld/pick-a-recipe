"""Written temperatures follow the recipe page's unit choice, on display only."""

import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from kitchen import db, images, recipes  # noqa: E402
from kitchen.convert import convert_recipe_text, convert_temperatures  # noqa: E402


@pytest.mark.parametrize(
    "text, system, expected",
    [
        ("Bake at 350°F.", "metric", "Bake at 175°C."),
        ("Bake at 350–375°F.", "metric", "Bake at 175–190°C."),
        ("Bake at 350-375 °F.", "metric", "Bake at 175-190 °C."),
        ("Bake at 350° to 375°F.", "metric", "Bake at 175° to 190°C."),
        ("between 350 and 375 degrees F", "metric", "between 175 and 190 degrees C"),
        ("Bake at 350 Fahrenheit", "metric", "Bake at 175 Celsius"),
        ("Roast at 425℉", "metric", "Roast at 220℃"),
        ("Heat to 180°C.", "us", "Heat to 355°F."),
        ("Oven 220 celsius", "us", "Oven 430 fahrenheit"),
        ("לאפות ב-180 מעלות צלזיוס, 20 דקות.", "us", "לאפות ב-355 מעלות פרנהייט, 20 דקות."),
        ("לחמם תנור ל180°C.", "us", "לחמם תנור ל355°F."),
        ("180 עד 200 מעלות צלזיוס", "us", "355 עד 390 מעלות פרנהייט"),
        ("בין 180 ל-200 מעלות צלזיוס", "us", "בין 355 ל-390 מעלות פרנהייט"),
        ("Freeze at -18°C.", "us", "Freeze at 0°F."),
        ("Freeze at −10°F", "metric", "Freeze at -25°C"),
        ("Chill to 4.5 °C", "us", "Chill to 40 °F"),
        # Ties round away from zero: 36.5°F is 2.5°C, 27.5°F is -2.5°C.
        ("36.5°F", "metric", "5°C"),
        ("27.5°F", "metric", "-5°C"),
        ("Bake 20-25 minutes at 350°F", "metric", "Bake 20-25 minutes at 175°C"),
    ],
)
def test_temperature_conversions(text, system, expected):
    assert convert_temperatures(text, system) == expected


@pytest.mark.parametrize(
    "text, system",
    [
        # A number needs both a marker and a scale.
        ("Bake at 350 F.", "metric"),
        ("לאפות ב-180 מעלות", "us"),
        ("2 cups flour", "metric"),
        ("Bake at 350°.", "metric"),
        ("200 degrees fan", "us"),
        ("180°Cool", "us"),
        # Already in the target scale.
        ("Bake at 175°C.", "metric"),
        ("Bake at 350°F.", "us"),
        # The writer gave both.
        ("Bake at 350°F (175°C).", "metric"),
        ("Bake at 350°F (175°C).", "us"),
        ("180°C / 350°F", "us"),
        ("180 מעלות צלזיוס או 350 פרנהייט", "metric"),
        # Original keeps everything.
        ("Bake at 350°F.", "original"),
    ],
)
def test_temperature_ranges_and_ambiguous_text(text, system):
    assert convert_temperatures(text, system) == text


def test_mixed_text_converts_only_the_other_scale():
    text = "Heat the oil to 350°F; bake at 180°C, then 20 minutes."
    assert convert_temperatures(text, "metric") == "Heat the oil to 175°C; bake at 180°C, then 20 minutes."
    assert convert_temperatures(text, "us") == "Heat the oil to 350°F; bake at 355°F, then 20 minutes."


def test_convert_recipe_text_leaves_the_input_alone():
    data = {"name": "350°F loaf", "description": "350°F", "steps": [{"text": "350°F", "section": ""}]}
    out = convert_recipe_text(data, "metric")
    assert out["name"] == "350°F loaf" and out["description"] == "175°C" and out["steps"][0]["text"] == "175°C"
    assert data["description"] == "350°F" and data["steps"][0]["text"] == "350°F"
    assert convert_recipe_text(data, "original") is data


@pytest.fixture
def kitchen(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_FILE", str(tmp_path / "test.db"))
    monkeypatch.setattr(db, "IMAGES_DIR", str(tmp_path / "images"))
    monkeypatch.setattr(images, "IMAGES_DIR", str(tmp_path / "images"))
    monkeypatch.setattr(db, "_initialized_for", None)
    db.migrate()
    return tmp_path


def test_recipe_units_changes_only_display_text(kitchen):
    rid = recipes.save_from_schema({
        "name": "Bread at 350°F",
        "description": "A loaf baked at 350°F.",
        "recipeYield": "1",
        "recipeIngredient": ["1 cup water, heated to 110°F", "500 g flour"],
        "recipeInstructions": [
            {"@type": "HowToSection", "name": "Bake at 350°F", "itemListElement": [
                {"@type": "HowToStep", "text": "Preheat the oven to 350–375°F."},
                {"@type": "HowToStep", "text": "Bake the flour loaf for 40 minutes."},
            ]},
        ],
    }, source_kind="manual")
    original = recipes.get_recipe(rid)
    shown = recipes.get_recipe(rid, units="metric")
    assert shown["description"] == "A loaf baked at 175°C."
    assert shown["name"] == original["name"] == "Bread at 350°F"
    assert shown["ingredients"][0]["notes"] == "heated to 45°C"
    assert shown["ingredients"][0]["raw"] == original["ingredients"][0]["raw"] == "1 cup water, heated to 110°F"
    assert shown["steps"][0]["text"] == "Preheat the oven to 175–190°C."
    assert shown["steps"][0]["section"] == "Bake at 175°C"
    for key in ("timers", "ingredient_refs", "start_s", "position"):
        assert [s[key] for s in shown["steps"]] == [s[key] for s in original["steps"]]
    assert shown["ingredients"][1]["display_quantity"] == original["ingredients"][1]["display_quantity"]
    assert set(shown) == set(original)
    # The stored recipe never changes, and US shows Fahrenheit as written.
    assert recipes.get_recipe(rid) == original
    assert original["steps"][0]["text"] == "Preheat the oven to 350–375°F."
    us = recipes.get_recipe(rid, units="us")
    assert us["description"] == original["description"] and us["steps"] == original["steps"]


def test_a_huge_digit_run_is_left_alone_instead_of_raising():
    for text in ("9" * 5000 + "°F", "1." + "9" * 5000 + "°F", "Bake at " + "9" * 5000 + "°F for an hour"):
        for system in ("metric", "us"):
            assert convert_temperatures(text, system) == text


def test_a_stray_number_before_a_dash_is_not_the_low_end_of_a_range():
    assert convert_temperatures("step 2-350°F", "metric") == "step 2-175°C"
    assert convert_temperatures("Variation 1-350°F", "metric") == "Variation 1-175°C"
    assert convert_temperatures("350-375°F", "metric") == "175-190°C"
    assert convert_temperatures("30-40°C", "us") == "85-105°F"
    assert convert_temperatures("0-100°C", "us") == "30-210°F"


def test_dual_labels_with_a_semicolon_or_about_are_left_alone():
    for text in ("350°F; 175°C", "350 °F (about 175 °C)", "350°F (approx. 175°C)", "180°C / about 350°F"):
        assert convert_temperatures(text, "metric") == text or convert_temperatures(text, "us") == text


def test_temperature_conversion_is_idempotent():
    for text in ("Bake at 350°F for 20 min", "180°C", "350–375°F", "ל-180 מעלות צלזיוס"):
        for system in ("metric", "us"):
            once = convert_temperatures(text, system)
            assert convert_temperatures(once, system) == once
