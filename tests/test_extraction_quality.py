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
    YieldNutritionEstimate,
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

@pytest.mark.parametrize("given, kept", [(4, 4), (0, 0), (99, 0), (-1, 0), (True, 0), ("4", 0), (4.0, 0)])
def test_servings_are_validated(given, kept):
    """A wrong type is an explicit unknown (0), never coerced."""
    recipe = postprocess_recipe({"servings": given, "recipeYield": "x"}, "u")
    assert recipe["servings"] == kept
    assert recipe["recipeYield"] == "x"
    assert "servings" not in postprocess_recipe({"recipeYield": "x"}, "u")


@pytest.mark.parametrize("given", [True, "4", 4.0, 99, 0])
def test_the_extraction_models_do_not_coerce_servings(given):
    assert RecipeExtraction.model_validate(_extraction(servings=given)).servings == 0
    assert YieldNutritionEstimate.model_validate(_nutrition(servings=given)).servings == 0
    assert RecipeExtraction.model_validate(_extraction(servings=4)).servings == 4


def test_an_explicit_unknown_never_reads_the_display_text(tmp_path, monkeypatch):
    from helpers import extract_servings
    from kitchen.recipes import get_recipe, save_from_schema

    _library(tmp_path, monkeypatch)
    assert extract_servings({"servings": 0, "recipeYield": "99 cookies"}) == 1
    assert extract_servings({"servings": True, "recipeYield": "99 cookies"}) == 1
    assert extract_servings({"servings": 6, "recipeYield": "99 cookies"}) == 6
    assert extract_servings({"recipeYield": "8 portions"}) == 8  # legacy: no key
    base = {"name": "r", "recipeIngredient": ["1 egg"], "recipeInstructions": [{"@type": "HowToStep", "text": "x"}]}
    unknown = get_recipe(save_from_schema({**base, "servings": 0, "recipeYield": "99 cookies"}))
    assert unknown["base_servings"] is None and unknown["yield_text"] == "99 cookies"
    legacy = get_recipe(save_from_schema({**base, "recipeYield": "8 portions"}))
    assert legacy["base_servings"] == 8
    # An imported document (a re-imported export, another app) keeps a count the model range excludes.
    party = get_recipe(save_from_schema({**base, "servings": 60, "recipeYield": "60 servings"}))
    assert party["base_servings"] == 60
    assert get_recipe(save_from_schema({**base, "servings": "4"}))["base_servings"] == 4


def test_photo_import_validates_servings():
    from kitchen.importers import _extraction_to_schema

    for given, kept in ((12, 12), (99, 0)):
        text = json.dumps(_extraction(servings=given, recipeYield="99 cookies"))
        assert _extraction_to_schema(text)["servings"] == kept


def test_timing_only_prompt_does_not_ask_for_servings():
    from helpers import get_yield_nutrition_prompt

    with patch("helpers._get_target_lang", return_value=""):
        timing = get_yield_nutrition_prompt(need_servings=False)
        both = get_yield_nutrition_prompt()
    assert "estimate:\n- servings" in both and "- servings" not in timing
    assert '"servings": 0' in timing
    for text in (timing, both):
        assert "מנות" not in text and "Hebrew" not in text and "English" not in text


def _library(tmp_path, monkeypatch):
    from kitchen import db, images

    monkeypatch.setattr(db, "DB_FILE", str(tmp_path / "test.db"))
    monkeypatch.setattr(db, "IMAGES_DIR", str(tmp_path / "images"))
    monkeypatch.setattr(images, "IMAGES_DIR", str(tmp_path / "images"))
    monkeypatch.setattr(db, "_initialized_for", None)
    db.migrate()


def test_export_takes_servings_from_the_current_row(tmp_path, monkeypatch):
    from kitchen.recipes import recipe_to_schema, save_from_schema, update_recipe

    _library(tmp_path, monkeypatch)
    rid = save_from_schema({
        "name": "r", "servings": 4, "recipeYield": "4 servings", "recipeIngredient": ["1 egg"],
        "recipeInstructions": [{"@type": "HowToStep", "text": "x"}],
    })
    assert recipe_to_schema(rid)["servings"] == 4
    update_recipe(rid, {"servings": 6})
    assert recipe_to_schema(rid)["servings"] == 6
    update_recipe(rid, {"servings": None})
    assert "servings" not in recipe_to_schema(rid)


def test_tags_are_atomic_and_six_tags_store_as_six(tmp_path, monkeypatch):
    from kitchen.recipes import get_recipe, save_from_schema

    _library(tmp_path, monkeypatch)
    tags = ["dessert", "chocolate, dark", "baking", "cake", "party", "easy"]
    rid = save_from_schema({
        "name": "r", "keywords": tags, "recipeIngredient": ["1 egg"],
        "recipeInstructions": [{"@type": "HowToStep", "text": "x"}],
    })
    assert sorted(get_recipe(rid)["tags"]) == sorted(tags)
    legacy = save_from_schema({
        "name": "s", "keywords": "a, b", "recipeIngredient": ["1 egg"],
        "recipeInstructions": [{"@type": "HowToStep", "text": "x"}],
    })
    assert sorted(get_recipe(legacy)["tags"]) == ["a", "b"]


def test_a_long_tag_is_matched_before_it_is_cut():
    stored = "X" * 40
    # Cut first would collide with the stored name; matching first keeps the model's own tag.
    assert canonical_tags(["x" * 40 + "y"], [stored]) == ["x" * 40]
    assert canonical_tags(["x" * 40], [stored]) == [stored]
    # A stored name over the cap is never a reuse candidate.
    assert canonical_tags(["y" * 45], ["y" * 45]) == ["y" * 40]


def test_existing_tags_with_a_missing_database_creates_no_file(tmp_path, monkeypatch):
    from kitchen import db

    path = tmp_path / "nope" / "kitchen.db"
    monkeypatch.setattr(db, "DB_FILE", str(path))
    assert existing_tag_names() == []
    assert not path.exists() and not path.parent.exists()


def test_list_tags_limit_zero_returns_nothing(tmp_path, monkeypatch):
    from kitchen.recipes import list_tags, save_from_schema

    _library(tmp_path, monkeypatch)
    save_from_schema({"name": "r", "keywords": ["a", "b"], "recipeIngredient": ["1 egg"],
                      "recipeInstructions": [{"@type": "HowToStep", "text": "x"}]})
    assert list_tags(limit=0) == []
    assert len(list_tags(limit=1)) == 1 and len(list_tags()) == 2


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
    assert "(fat, alcohol, cocoa: cream 35%, cheese 9%)" in text and 'never in "quantity"' in text
    assert "kept exactly as given" in text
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
