"""Imported recipes get tags and a real yield; the prompts ask for cleaner Hebrew (PAR-077)."""

import json
import os
import sys
from unittest.mock import patch

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from chef import (  # noqa: E402
    Chef,
    apply_confirmed_recipe,
    build_recipe_user_payload,
    canonical_tags,
    existing_tag_names,
    postprocess_recipe,
)
from helpers import get_recipe_system_prompt, get_web_recipe_system_prompt  # noqa: E402
from recipe_schema import (  # noqa: E402
    RECIPE_JSON_SCHEMA,
    RecipeExtraction,
    parse_recipe_extraction,
    recipe_dict_from_extraction,
    to_gemini_json_schema,
)


def _extraction(**overrides):
    data = {
        "is_recipe": True,
        "rejection_reason": "",
        "name": "עוגת גבינה יפנית",
        "description": "עוגת גבינה אוורירית ועדינה.",
        "datePublished": "2026-09-09",
        "recipeYield": "4 מנות",
        "servings": 4,
        "recipeInstructions": [{"text": "מערבבים את הגבינה עם הביצים ואופים."}],
        "recipeIngredients": [{
            "food": "גבינה", "quantity": "200", "unit": "גרם", "notes": "9%", "raw": "200 גרם גבינה 9%",
        }],
        "keywords": ["קינוח", "גבינה"],
    }
    data.update(overrides)
    return data


def _nutrition(**overrides):
    data = {
        "servings": 6, "recipeYield": "6 מנות", "prepTime": "PT15M", "cookTime": "PT30M", "totalTime": "PT45M",
        "nutrition": {k: "" for k in (
            "calories", "proteinContent", "fatContent", "carbohydrateContent",
            "fiberContent", "sugarContent", "sodiumContent", "cholesterolContent",
        )},
    }
    data.update(overrides)
    return data


# ===== Tags =====

def test_schema_requires_servings_and_keywords():
    for key, kind in (("keywords", "array"), ("servings", "integer")):
        assert key in RECIPE_JSON_SCHEMA["required"]
        assert RECIPE_JSON_SCHEMA["properties"][key]["type"] == kind
        assert key in to_gemini_json_schema(RecipeExtraction)["required"]


def test_keywords_and_servings_reach_the_schema_org_dict():
    data = recipe_dict_from_extraction(parse_recipe_extraction(json.dumps(_extraction())))
    assert data["keywords"] == ["קינוח", "גבינה"]
    assert data["servings"] == 4


def test_canonical_tags_validate_only():
    out = canonical_tags(
        ["  dessert ", "CHEESE", "cheese", "", "x" * 60, "a", "b", "c", "d"],
        ["Dessert", "Cheese"],
    )
    assert out[:2] == ["Dessert", "Cheese"]
    assert out[2] == "x" * 40
    assert len(out) == 6


def test_canonical_tags_keep_a_new_tag_and_do_not_guess():
    assert canonical_tags(["Cheesecakes"], ["Cheesecake"]) == ["Cheesecakes"]
    assert canonical_tags("not a list", []) == []


def test_canonical_tags_match_after_nfc_and_whitespace():
    stored = "caf\u00e9 au  lait"
    decomposed = "cafe\u0301   AU lait"
    assert canonical_tags([decomposed], [stored, "other"]) == [stored]
    assert canonical_tags(["קינוח  "], ["  קינוח"]) == ["  קינוח"]


def test_existing_tags_missing_db_or_table_gives_empty():
    import sqlite3
    with patch("kitchen.recipes.list_tags", side_effect=sqlite3.OperationalError("no such table")):
        assert existing_tag_names() == []


def test_existing_tags_are_limited_in_sql_and_most_used_first(tmp_path, monkeypatch):
    from kitchen import db, images
    from kitchen.recipes import save_from_schema

    monkeypatch.setattr(db, "DB_FILE", str(tmp_path / "test.db"))
    monkeypatch.setattr(db, "IMAGES_DIR", str(tmp_path / "images"))
    monkeypatch.setattr(images, "IMAGES_DIR", str(tmp_path / "images"))
    monkeypatch.setattr(db, "_initialized_for", None)
    db.migrate()
    assert existing_tag_names() == []
    for i in range(3):
        save_from_schema({
            "name": f"r{i}", "keywords": ["common"] + ([f"t{i}"] if i else []),
            "recipeIngredient": ["1 egg"], "recipeInstructions": [{"@type": "HowToStep", "text": "x"}],
        })
    assert existing_tag_names()[0] == "common"
    with patch("chef.MAX_EXISTING_TAGS", 2):
        assert len(existing_tag_names()) == 2


def test_video_payload_carries_existing_tags():
    payload = build_recipe_user_payload(
        source_url="u", description="", audio_transcript="t", existing_tags=["קינוח"],
    )
    assert payload["existing_tags"] == ["קינוח"]
    assert "existing_tags" not in build_recipe_user_payload(source_url="u", description="", audio_transcript="t")


def _chef_with(responses, existing):
    chef = Chef(source_url="https://example.com/v", description="", transcription="")
    sent = []

    def _call_llm(system_prompt, user_content, **kwargs):
        sent.append(json.loads(user_content))
        return json.dumps(responses[kwargs["schema_name"]])

    chef._call_llm = _call_llm
    chef.session.run_tools = lambda *a, **k: []
    return chef, sent


def test_create_recipe_sends_and_canonicalizes_tags():
    chef, sent = _chef_with({"recipe": _extraction(keywords=["קינוח ", "גבינה", "לוטוס"])}, [])
    chef._enrich_yield_and_nutrition = lambda recipe: recipe
    with patch("chef.existing_tag_names", return_value=["גבינה", "קינוח"]):
        recipe = chef.create_recipe()
    assert sent[0]["existing_tags"] == ["גבינה", "קינוח"]
    assert recipe["keywords"] == ["קינוח", "גבינה", "לוטוס"]


def test_web_recipe_sends_and_canonicalizes_tags():
    chef, sent = _chef_with({"recipe": _extraction(keywords=["DESSERT"])}, [])
    chef._enrich_yield_and_nutrition = lambda recipe: recipe
    with patch("chef.existing_tag_names", return_value=["Dessert"]):
        recipe = chef.create_recipe_from_web_content(page_text="page")
    assert sent[0]["existing_tags"] == ["Dessert"]
    assert recipe["keywords"] == ["Dessert"]


# ===== Servings =====

@pytest.mark.parametrize("given, kept", [(4, 4), (0, None), (99, None), (-1, None), (True, None), ("4", None)])
def test_servings_are_validated(given, kept):
    recipe = postprocess_recipe({"servings": given, "recipeYield": "x"}, "u")
    assert recipe.get("servings") == kept
    assert recipe["recipeYield"] == "x"


@pytest.mark.parametrize("servings", [0, 99])
def test_unknown_servings_trigger_the_estimate(servings):
    chef, sent = _chef_with({
        "recipe": _extraction(servings=servings, recipeYield="12 עוגיות"), "yield_nutrition": _nutrition(),
    }, [])
    with patch("chef.existing_tag_names", return_value=[]):
        recipe = chef.create_recipe()
    assert [p for p in sent if "ingredients" in p and "tool_results" in p]
    assert recipe["servings"] == 6
    assert recipe["recipeYield"] == "12 עוגיות"  # the model's text is kept as written


def test_known_servings_skip_the_estimate_for_servings():
    chef, sent = _chef_with({"recipe": _extraction(), "yield_nutrition": _nutrition()}, [])
    chef._enrich_yield_and_nutrition = Chef._enrich_yield_and_nutrition.__get__(chef)
    with patch("chef.existing_tag_names", return_value=[]):
        recipe = chef.create_recipe()
    assert recipe["servings"] == 4
    assert recipe["recipeYield"] == "4 מנות"


def test_estimate_text_only_fills_an_empty_yield():
    chef, _ = _chef_with({
        "recipe": _extraction(servings=0, recipeYield=""), "yield_nutrition": _nutrition(),
    }, [])
    with patch("chef.existing_tag_names", return_value=[]):
        recipe = chef.create_recipe()
    assert recipe["servings"] == 6 and recipe["recipeYield"] == "6 מנות"


def test_the_integer_wins_over_the_yield_text(tmp_path, monkeypatch):
    from kitchen import db, images
    from kitchen.recipes import get_recipe, save_from_schema
    from nutrition import estimate_recipe_nutrition

    monkeypatch.setattr(db, "DB_FILE", str(tmp_path / "test.db"))
    monkeypatch.setattr(db, "IMAGES_DIR", str(tmp_path / "images"))
    monkeypatch.setattr(images, "IMAGES_DIR", str(tmp_path / "images"))
    monkeypatch.setattr(db, "_initialized_for", None)
    db.migrate()
    data = recipe_dict_from_extraction(parse_recipe_extraction(json.dumps(
        _extraction(recipeYield="חמש מנות", keywords=["קינוח", "גבינה"]),
    )))
    data = postprocess_recipe(data, "u")
    data["recipeIngredient"] = ["200 גרם גבינה"]
    recipe = get_recipe(save_from_schema(data))
    assert recipe["base_servings"] == 4
    assert recipe["yield_text"] == "חמש מנות"
    assert sorted(recipe["tags"]) == ["גבינה", "קינוח"]

    ingredients = [{"food": "sugar", "quantity": "100", "unit": "g", "notes": "", "raw": "100 g sugar"}]
    base = {"recipeIngredients": ingredients, "recipeYield": "חמש מנות"}
    whole = estimate_recipe_nutrition(base)
    four = estimate_recipe_nutrition({**base, "servings": 4})
    assert four["servings"] == 4
    assert four["per_serving"]["calories"] == pytest.approx(whole["total"]["calories"] / 4, abs=0.1)


def test_preview_confirmation_never_touches_the_yield():
    stored = postprocess_recipe(
        recipe_dict_from_extraction(parse_recipe_extraction(json.dumps(_extraction(recipeYield="כיכר אחת")))), "u",
    )
    kept = apply_confirmed_recipe(stored, {"name": "שם חדש"})
    assert kept["recipeYield"] == "כיכר אחת" and kept["servings"] == 4
    edited = apply_confirmed_recipe(stored, {"recipeYield": "6 מנות"})
    assert edited["recipeYield"] == "6 מנות" and "servings" not in edited


# ===== Prompts =====

@pytest.mark.parametrize("prompt", [get_recipe_system_prompt, get_web_recipe_system_prompt])
def test_prompts_carry_the_quality_rules(prompt):
    text = prompt()
    assert '"keywords" (array of 3 to 6 tags' in text
    assert "existing_tags" in text and "religious dietary categories" in text
    assert "spelled exactly as listed" in text and "confident none of them fits" in text
    assert '"servings" (integer): the number of portions the recipe makes as written' in text
    assert "Use 0 only when that is impossible" in text and "never a placeholder" in text
    assert "(cheese 9%, cream 35%)" in text and 'never in "quantity"' in text
    assert "Never reconstruct an amount you are not sure of" in text
    assert "calls to action" in text and "appended to that step" in text


def test_spelling_rule_is_only_in_the_video_prompt():
    video, web = get_recipe_system_prompt(), get_web_recipe_system_prompt()
    assert "clear recognition errors in audio_transcript and on_screen_text" in video
    assert "right-to-left text whose words came out in the wrong order" in video
    assert "recognition errors" not in web


def test_a_provider_that_omits_keywords_still_validates():
    data = _extraction()
    del data["keywords"]
    assert parse_recipe_extraction(json.dumps(data)).keywords == []
