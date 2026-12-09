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
    build_recipe_user_payload,
    canonical_tags,
    existing_tag_names,
    postprocess_recipe,
)
from helpers import get_recipe_system_prompt, get_web_recipe_system_prompt  # noqa: E402
from recipe_schema import (  # noqa: E402
    RECIPE_JSON_SCHEMA,
    RecipeExtraction,
    apply_yield_nutrition_guardrails,
    parse_recipe_extraction,
    parse_yield_nutrition,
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
        "servings": 6, "recipeYield": "", "prepTime": "PT15M", "cookTime": "PT30M", "totalTime": "PT45M",
        "nutrition": {k: "" for k in (
            "calories", "proteinContent", "fatContent", "carbohydrateContent",
            "fiberContent", "sugarContent", "sodiumContent", "cholesterolContent",
        )},
    }
    data.update(overrides)
    return data


# ===== Tags =====

def test_schema_requires_keywords():
    assert "keywords" in RECIPE_JSON_SCHEMA["required"]
    assert RECIPE_JSON_SCHEMA["properties"]["keywords"]["items"] == {"type": "string"}
    assert "keywords" in to_gemini_json_schema(RecipeExtraction)["required"]


def test_keywords_reach_the_schema_org_dict():
    extraction = parse_recipe_extraction(json.dumps(_extraction()))
    assert recipe_dict_from_extraction(extraction)["keywords"] == ["קינוח", "גבינה"]


def test_canonical_tags_match_existing_spelling_and_cap():
    out = canonical_tags(
        ["  dessert ", "CHEESE", "cheese", "", "x" * 60, "a", "b", "c", "d"],
        ["Dessert", "Cheese"],
    )
    assert out[:2] == ["Dessert", "Cheese"]
    assert out[2] == "x" * 40
    assert len(out) == 6


def test_existing_tags_fail_soft():
    with patch("kitchen.recipes.list_tags", side_effect=RuntimeError("no db")):
        assert existing_tag_names() == []


def test_existing_tags_are_capped_and_most_used_first():
    tags = [{"name": f"t{i}", "count": 200 - i} for i in range(150)]
    with patch("kitchen.recipes.list_tags", return_value=tags):
        names = existing_tag_names()
    assert len(names) == 100 and names[0] == "t0"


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

@pytest.mark.parametrize("text, kept", [
    ("מספר מנות", False), ("servings", False), ("", False),
    ("4 מנות", True), ("שלוש מנות", True), ("4 servings", True), ("2-3", True),
])
def test_placeholder_yield_is_dropped(text, kept):
    recipe = postprocess_recipe({"recipeYield": text}, "u")
    assert ("recipeYield" in recipe) is kept


def test_placeholder_yield_triggers_the_estimate():
    chef, sent = _chef_with({
        "recipe": _extraction(recipeYield="מספר מנות"), "yield_nutrition": _nutrition(),
    }, [])
    with patch("chef.existing_tag_names", return_value=[]):
        recipe = chef.create_recipe()
    assert [p for p in sent if "ingredients" in p and "tool_results" in p]
    assert recipe["recipeYield"] == "6 מנות"


def test_yield_fallback_text_follows_the_recipe_language():
    estimate = parse_yield_nutrition(json.dumps(_nutrition()))
    kwargs = dict(need_yield=True, need_nutrition=False, need_prep_time=False,
                  need_cook_time=False, need_total_time=False)
    with patch("config.Config.TARGET_LANGUAGE", "", create=True):
        hebrew = apply_yield_nutrition_guardrails({"name": "עוגת גבינה"}, estimate, **kwargs)
        english = apply_yield_nutrition_guardrails({"name": "Cheesecake"}, estimate, **kwargs)
    assert hebrew["recipeYield"] == "6 מנות"
    assert english["recipeYield"] == "6 servings"


def test_hebrew_target_language_forces_hebrew_fallback():
    estimate = parse_yield_nutrition(json.dumps(_nutrition()))
    with patch("config.Config.TARGET_LANGUAGE", "he", create=True):
        recipe = apply_yield_nutrition_guardrails(
            {"name": "Cheesecake"}, estimate, need_yield=True, need_nutrition=False,
            need_prep_time=False, need_cook_time=False, need_total_time=False,
        )
    assert recipe["recipeYield"] == "6 מנות"


# ===== Prompts =====

@pytest.mark.parametrize("prompt", [get_recipe_system_prompt, get_web_recipe_system_prompt])
def test_prompts_carry_the_quality_rules(prompt):
    text = prompt()
    assert '"keywords" (array of 3 to 6 short tags' in text
    assert "existing_tags" in text and "No kosher categories" in text
    assert "ג/כ" in text and "Never change an amount" in text
    assert "9%" in text and 'never in "quantity"' in text
    assert "calls to action" in text and "appended to that step" in text
    assert "Never write a placeholder" in text


def test_a_provider_that_omits_keywords_still_validates():
    data = _extraction()
    del data["keywords"]
    assert parse_recipe_extraction(json.dumps(data)).keywords == []


def test_saved_hebrew_yield_sets_servings(tmp_path, monkeypatch):
    from kitchen import db, images
    from kitchen.recipes import get_recipe, save_from_schema

    monkeypatch.setattr(db, "DB_FILE", str(tmp_path / "test.db"))
    monkeypatch.setattr(db, "IMAGES_DIR", str(tmp_path / "images"))
    monkeypatch.setattr(images, "IMAGES_DIR", str(tmp_path / "images"))
    monkeypatch.setattr(db, "_initialized_for", None)
    db.migrate()
    rid = save_from_schema({
        "name": "עוגת גבינה", "recipeYield": "4 מנות", "keywords": ["קינוח", "גבינה"],
        "recipeIngredient": ["200 גרם גבינה"],
        "recipeInstructions": [{"@type": "HowToStep", "text": "אופים."}],
    })
    recipe = get_recipe(rid)
    assert recipe["base_servings"] == 4
    assert sorted(recipe["tags"]) == ["גבינה", "קינוח"]
