"""Tests for recipe LLM schemas and post-parse guardrails."""

import json
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from recipe_schema import (  # noqa: E402
    RECIPE_JSON_SCHEMA,
    NotARecipeError,
    RecipeExtraction,
    ValidationError,
    WrongLanguageError,
    apply_yield_nutrition_guardrails,
    ensure_is_recipe,
    ensure_target_language,
    parse_recipe_extraction,
    parse_yield_nutrition,
    recipe_dict_from_extraction,
    sanitize_duration,
    sanitize_nutrition_fields,
    to_gemini_json_schema,
)


def _valid_recipe(**overrides):
    data = {
        "is_recipe": True,
        "rejection_reason": "",
        "name": "Tomato pasta",
        "description": "A simple pasta.",
        "datePublished": "2026-09-09",
        "recipeYield": "2 servings",
        "recipeInstructions": [{"text": "Boil pasta."}],
        "recipeIngredients": [{
            "food": "pasta",
            "quantity": "200",
            "unit": "g",
            "notes": "",
            "raw": "200 g pasta",
        }],
    }
    data.update(overrides)
    return data


def _valid_nutrition(**overrides):
    data = {
        "servings": 4,
        "recipeYield": "4 servings",
        "prepTime": "PT15M",
        "cookTime": "PT30M",
        "totalTime": "PT45M",
        "nutrition": {
            "calories": "450 kcal",
            "proteinContent": "20 g",
            "fatContent": "18 g",
            "carbohydrateContent": "55 g",
            "fiberContent": "4 g",
            "sugarContent": "3 g",
            "sodiumContent": "680 mg",
            "cholesterolContent": "70 mg",
        },
    }
    data.update(overrides)
    return data


class ParseRecipeExtractionTests(unittest.TestCase):
    def test_parses_valid_payload(self):
        extraction = parse_recipe_extraction(json.dumps(_valid_recipe()))
        self.assertEqual(extraction.name, "Tomato pasta")
        ensure_is_recipe(extraction)

    def test_strips_markdown_fences(self):
        body = "```json\n" + json.dumps(_valid_recipe()) + "\n```"
        extraction = parse_recipe_extraction(body)
        self.assertEqual(extraction.name, "Tomato pasta")

    def test_rejects_extra_fields(self):
        payload = _valid_recipe()
        payload["surprise"] = "nope"
        with self.assertRaises(ValidationError):
            parse_recipe_extraction(json.dumps(payload))

    def test_not_a_recipe_flag(self):
        payload = _valid_recipe(
            is_recipe=False,
            rejection_reason="This is a travel vlog",
            name="",
            recipeInstructions=[],
            recipeIngredients=[],
        )
        extraction = parse_recipe_extraction(json.dumps(payload))
        with self.assertRaises(NotARecipeError) as ctx:
            ensure_is_recipe(extraction)
        self.assertIn("travel vlog", str(ctx.exception))

    def test_empty_name_is_not_a_recipe(self):
        extraction = parse_recipe_extraction(json.dumps(_valid_recipe(name="  ")))
        with self.assertRaises(NotARecipeError):
            ensure_is_recipe(extraction)

    def test_recipe_dict_drops_guardrail_fields(self):
        extraction = parse_recipe_extraction(json.dumps(_valid_recipe()))
        data = recipe_dict_from_extraction(extraction)
        self.assertNotIn("is_recipe", data)
        self.assertNotIn("rejection_reason", data)
        self.assertEqual(data["name"], "Tomato pasta")


class TargetLanguageTests(unittest.TestCase):
    def test_accepts_hebrew_when_target_is_he(self):
        extraction = parse_recipe_extraction(json.dumps(_valid_recipe(
            name="פסטה עגבניות עם בזיליקום",
            description="מנה פשוטה ליום חול עם רוטב עגבניות.",
            recipeInstructions=[{"text": "מרתיחים מים במסיר גדול ומוסיפים את הפסטה."}],
        )))
        ensure_target_language(extraction, "he")

    def test_rejects_english_when_target_is_hebrew(self):
        extraction = parse_recipe_extraction(json.dumps(_valid_recipe(
            name="Tomato basil pasta bake",
            description="A simple weeknight pasta with a tomato sauce.",
            recipeInstructions=[{"text": "Boil a large pot of water and cook the pasta."}],
        )))
        with self.assertRaises(WrongLanguageError):
            ensure_target_language(extraction, "he")

    def test_skips_when_sample_is_too_short(self):
        extraction = parse_recipe_extraction(json.dumps(_valid_recipe(
            name="Pie",
            description="Ok.",
            recipeInstructions=[{"text": "Mix."}],
        )))
        ensure_target_language(extraction, "he")


class OpenAISchemaTests(unittest.TestCase):
    def test_strict_object_contract(self):
        self.assertEqual(RECIPE_JSON_SCHEMA.get("additionalProperties"), False)
        required = RECIPE_JSON_SCHEMA.get("required") or []
        self.assertIn("is_recipe", required)
        self.assertIn("recipeIngredients", required)
        self.assertNotIn("default", RECIPE_JSON_SCHEMA)

    def test_ingredient_section_is_required(self):
        ingredient = RECIPE_JSON_SCHEMA["$defs"]["Ingredient"]
        self.assertIn("section", ingredient["required"])
        self.assertEqual(ingredient["properties"]["section"], {"type": "string"})

    def test_section_defaults_to_empty_when_a_provider_omits_it(self):
        extraction = parse_recipe_extraction(json.dumps(_valid_recipe()))
        self.assertEqual(extraction.recipeIngredients[0].section, "")
        payload = _valid_recipe()
        payload["recipeIngredients"][0]["section"] = "Sauce"
        extraction = parse_recipe_extraction(json.dumps(payload))
        self.assertEqual(recipe_dict_from_extraction(extraction)["recipeIngredients"][0]["section"], "Sauce")


class GeminiSchemaTests(unittest.TestCase):
    def test_strips_additional_properties_recursively(self):
        # The Gemini Developer API rejects additionalProperties (issue #29), so it
        # must not survive anywhere in the schema, including nested list items.
        schema = to_gemini_json_schema(RecipeExtraction)

        def _assert_clean(node):
            if isinstance(node, dict):
                self.assertNotIn("additionalProperties", node)
                for value in node.values():
                    _assert_clean(value)
            elif isinstance(node, list):
                for value in node:
                    _assert_clean(value)

        _assert_clean(schema)
        # Field contract is otherwise preserved.
        self.assertEqual(schema.get("type"), "object")
        self.assertIn("recipeIngredients", schema.get("required") or [])

    def test_ingredient_section_is_required(self):
        ingredient = to_gemini_json_schema(RecipeExtraction)["$defs"]["Ingredient"]
        self.assertIn("section", ingredient["required"])
        self.assertNotIn("default", ingredient["properties"]["section"])


def _ing(food, quantity="1", unit="", section=None, notes=""):
    item = {"food": food, "quantity": quantity, "unit": unit, "notes": notes, "raw": ""}
    if section is not None:
        item["section"] = section
    return item


def _postprocess(items):
    from chef import postprocess_recipe
    return postprocess_recipe({"name": "x", "recipeIngredients": items}, "https://example.com")


def _rows(recipe):
    return [(i["section"], i["food"], i["quantity"]) for i in recipe["recipeIngredients"]]


class PostprocessSectionTests(unittest.TestCase):
    def test_same_food_in_two_sections_is_not_merged(self):
        recipe = _postprocess([_ing("onion", section="Sauce"), _ing("onion", section="Marinade")])
        self.assertEqual(_rows(recipe), [("Sauce", "onion", "1"), ("Marinade", "onion", "1")])
        self.assertEqual(recipe["recipeIngredient"], ["1 onion", "1 onion"])

    def test_same_food_within_a_section_is_still_summed(self):
        recipe = _postprocess([
            _ing("olive oil", "1", "tbsp", section="Sauce"),
            _ing("olive oil", "2", "tbsp", section="sauce"),
        ])
        self.assertEqual(_rows(recipe), [("Sauce", "olive oil", "3")])

    def test_identical_rows_within_a_section_are_dropped(self):
        recipe = _postprocess([_ing("salt", section="Dough"), _ing("salt", section="Dough", notes="flaky")])
        self.assertEqual(_rows(recipe), [("Dough", "salt", "1")])
        self.assertEqual(recipe["recipeIngredients"][0]["notes"], "flaky")

    def test_interleaved_sections_are_grouped_stably(self):
        recipe = _postprocess([
            _ing("tomato", section="Sauce"),
            _ing("chicken", section="Marinade"),
            _ing("garlic", section="Sauce"),
            _ing("yogurt", section="Marinade"),
        ])
        self.assertEqual(_rows(recipe), [
            ("Sauce", "tomato", "1"), ("Sauce", "garlic", "1"),
            ("Marinade", "chicken", "1"), ("Marinade", "yogurt", "1"),
        ])

    def test_missing_section_key_defaults_to_empty(self):
        recipe = _postprocess([_ing("pasta", "200", "g"), _ing("pasta", "100", "g")])
        self.assertEqual(_rows(recipe), [("", "pasta", "300")])

    def test_unsectioned_rows_come_first(self):
        recipe = _postprocess([
            _ing("chicken", section="Marinade"),
            _ing("salt", section=""),
            _ing("lemon"),
        ])
        self.assertEqual(_rows(recipe), [("", "salt", "1"), ("", "lemon", "1"), ("Marinade", "chicken", "1")])

    def test_section_whitespace_is_collapsed(self):
        recipe = _postprocess([_ing("onion", section="  For   the sauce ")])
        self.assertEqual(recipe["recipeIngredients"][0]["section"], "For the sauce")


class NutritionGuardrailTests(unittest.TestCase):
    def test_drops_impossible_calories(self):
        cleaned = sanitize_nutrition_fields({"calories": "90000 kcal", "proteinContent": "20 g"})
        self.assertNotIn("calories", cleaned)
        self.assertEqual(cleaned["proteinContent"], "20 g")

    def test_accepts_iso_durations(self):
        self.assertEqual(sanitize_duration("PT15M"), "PT15M")
        self.assertEqual(sanitize_duration("PT1H30M"), "PT1H30M")
        self.assertIsNone(sanitize_duration("15 minutes"))
        self.assertIsNone(sanitize_duration("PT"))

    def test_clamps_servings_and_times(self):
        estimate = parse_yield_nutrition(json.dumps(_valid_nutrition(
            servings=999,
            recipeYield="",
            prepTime="soon",
            cookTime="PT30M",
            nutrition={"calories": "450 kcal", **{
                k: "" for k in (
                    "proteinContent", "fatContent", "carbohydrateContent",
                    "fiberContent", "sugarContent", "sodiumContent",
                    "cholesterolContent",
                )
            }},
        )))
        recipe = apply_yield_nutrition_guardrails(
            {},
            estimate,
            need_yield=True,
            need_nutrition=True,
            need_prep_time=True,
            need_cook_time=True,
            need_total_time=True,
        )
        self.assertNotIn("recipeYield", recipe)
        self.assertNotIn("prepTime", recipe)
        self.assertEqual(recipe["cookTime"], "PT30M")
        self.assertEqual(recipe["nutrition"]["calories"], "450 kcal")


class ChefGuardrailTests(unittest.TestCase):
    def setUp(self):
        from chef import Chef
        self.chef = Chef(
            source_url="https://example.com/video",
            description="",
            transcription="מרתיחים פסטה עם רוטב עגבניות.",
        )
        self.chef._enrich_yield_and_nutrition = lambda recipe: recipe

    def test_create_recipe_from_structured_payload(self):
        payload = _valid_recipe(
            name="פסטה עגבניות ביתית עם בזיליקום",
            description="מנה פשוטה ליום חול עם רוטב עגבניות טרי.",
            recipeInstructions=[{"text": "מרתיחים מים במסיר גדול ומוסיפים את הפסטה."}],
        )
        payload["recipeIngredients"][0]["unit"] = "tablespoon"
        self.chef._call_llm = lambda *args, **kwargs: json.dumps(payload)
        recipe = self.chef.create_recipe()
        self.assertEqual(recipe["name"], "פסטה עגבניות ביתית עם בזיליקום")
        self.assertEqual(recipe["@type"], "Recipe")
        self.assertEqual(recipe["recipeInstructions"][0]["@type"], "HowToStep")
        self.assertEqual(recipe["recipeIngredients"][0]["unit"], "tbsp")

    def test_create_recipe_rejects_non_recipe(self):
        payload = _valid_recipe(
            is_recipe=False,
            rejection_reason="just a song",
            name="",
            recipeInstructions=[],
            recipeIngredients=[],
        )
        self.chef._call_llm = lambda *args, **kwargs: json.dumps(payload)
        with self.assertRaises(NotARecipeError):
            self.chef.create_recipe(max_retries=1)


if __name__ == "__main__":
    unittest.main()
