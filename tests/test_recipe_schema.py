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


def _fields(recipe):
    return [(i["quantity"], i["unit"], i["food"]) for i in recipe["recipeIngredients"]]


class PostprocessQuantityUnitTests(unittest.TestCase):
    """A unit written into the quantity ("300g") moves to ``unit`` (issue #81)."""

    def test_glued_and_spaced_units_are_split(self):
        recipe = _postprocess([
            _ing("Nudeln", "300g", "g"),
            _ing("Mehl", "1.5kg"),
            _ing("Zucker", "1,5kg"),
            _ing("Gemüsebrühe", "250ml", "ml"),
            _ing("Muskat", "1/3 TL", "TL"),
            _ing("Knoblauch", "2 Zehen"),
            _ing("Hefe", "3-4 g"),
        ])
        self.assertEqual(_fields(recipe), [
            ("300", "g", "Nudeln"),
            ("1.5", "kg", "Mehl"),
            ("1,5", "kg", "Zucker"),
            ("250", "ml", "Gemüsebrühe"),
            ("1/3", "TL", "Muskat"),
            ("2", "Zehen", "Knoblauch"),
            ("3-4", "g", "Hefe"),
        ])

    def test_german_units_keep_their_spelling(self):
        recipe = _postprocess([_ing("Hefeflocken", "2", "EL"), _ing("Salz", "1/2 TL", "tl")])
        self.assertEqual(_fields(recipe), [("2", "EL", "Hefeflocken"), ("1/2", "tl", "Salz")])
        self.assertEqual(recipe["recipeIngredient"], ["2 EL Hefeflocken", "1/2 tl Salz"])

    def test_unclear_quantities_are_left_alone(self):
        recipe = _postprocess([
            _ing("Milch", "300g", "ml"),
            _ing("Butter", "g", "g"),
            _ing("Kartoffeln", "2 große"),
            _ing("Tomaten", "2 x 400g"),
            _ing("Salz", ""),
        ])
        self.assertEqual(_fields(recipe), [
            ("300g", "ml", "Milch"),
            ("g", "g", "Butter"),
            ("2 große", "", "Kartoffeln"),
            ("2 x 400g", "", "Tomaten"),
            ("", "", "Salz"),
        ])

    def test_split_happens_before_dedup(self):
        recipe = _postprocess([
            dict(_ing("pasta", "200g", "g"), raw="200g pasta"),
            dict(_ing("pasta", "100", "g"), raw="100 g pasta"),
        ])
        self.assertEqual(_fields(recipe), [("300", "g", "pasta")])
        self.assertEqual(recipe["recipeIngredients"][0]["raw"], "300 g pasta")

    def test_split_row_merged_into_another_refreshes_its_line(self):
        recipe = _postprocess([
            dict(_ing("pasta", "200", "g"), raw="200 g pasta"),
            dict(_ing("pasta", "100g", "g"), raw="100g pasta"),
        ])
        self.assertEqual(recipe["recipeIngredients"][0]["raw"], "300 g pasta")

    def test_raw_is_refreshed_only_for_split_rows(self):
        recipe = _postprocess([
            dict(_ing("Nudeln", "300g", "g"), raw="300g g Nudeln"),
            dict(_ing("Knoblauch", "2 Zehen", notes="gehackt"), raw="2 Zehen Knoblauch, gehackt"),
            dict(_ing("Hefeflocken", "2", "EL"), raw="2 EL Hefeflocken"),
            dict(_ing("Kartoffeln", "2 große"), raw="2 große Kartoffeln"),
        ])
        self.assertEqual([i["raw"] for i in recipe["recipeIngredients"]], [
            "300 g Nudeln", "2 Zehen Knoblauch, gehackt", "2 EL Hefeflocken", "2 große Kartoffeln",
        ])

    def test_sections_and_dedup_key_are_unchanged(self):
        recipe = _postprocess([
            _ing("Knoblauch", "2 Zehen", section="Bohnen-Kürbis-Sauce"),
            _ing("Knoblauch", "1 Zehe", section="Chili-Tofu"),
        ])
        self.assertEqual(
            [(i["section"], i["quantity"], i["unit"]) for i in recipe["recipeIngredients"]],
            [("Bohnen-Kürbis-Sauce", "2", "Zehen"), ("Chili-Tofu", "1", "Zehe")],
        )


class ApplyConfirmedRecipeRawTests(unittest.TestCase):
    def _stored(self):
        from chef import postprocess_recipe
        return postprocess_recipe({"name": "Pasta", "recipeIngredients": [
            dict(_ing("Nudeln", "300", "g"), raw="300 g Nudeln"),
            dict(_ing("Salz", "1", "TL"), raw="1 TL Salz"),
        ], "recipeInstructions": [{"text": "Kochen."}]}, "https://example.com")

    def _confirm(self, stored, rows):
        from unittest.mock import patch

        from chef import apply_confirmed_recipe
        with patch("chef.lookup_recipe_nutrition", return_value=None):
            return apply_confirmed_recipe(stored, {"recipeIngredients": rows})

    def test_edited_quantity_drops_the_carried_over_line(self):
        stored = self._stored()
        rows = [dict(i) for i in stored["recipeIngredients"]]
        rows[0]["quantity"] = "500"
        result = self._confirm(stored, rows)
        self.assertEqual([i["raw"] for i in result["recipeIngredients"]], ["500 g Nudeln", "1 TL Salz"])

    def test_match_is_by_content_not_position(self):
        stored = self._stored()
        rows = [dict(i) for i in reversed(stored["recipeIngredients"])]
        result = self._confirm(stored, rows)
        self.assertEqual([i["raw"] for i in result["recipeIngredients"]], ["1 TL Salz", "300 g Nudeln"])

    def test_untouched_and_new_lines_are_kept(self):
        stored = self._stored()
        rows = [dict(i) for i in stored["recipeIngredients"]]
        rows.append({"food": "Pfeffer", "quantity": "", "unit": "", "notes": "", "raw": "Pfeffer aus der Mühle"})
        result = self._confirm(stored, rows)
        self.assertEqual(
            [i["raw"] for i in result["recipeIngredients"]],
            ["300 g Nudeln", "1 TL Salz", "Pfeffer aus der Mühle"],
        )


class StepSectionSchemaTests(unittest.TestCase):
    def test_step_section_is_required_for_openai_and_gemini(self):
        step = RECIPE_JSON_SCHEMA["$defs"]["HowToStep"]
        self.assertEqual(step["required"], ["text", "section", "start_s"])
        self.assertEqual(step["properties"]["section"], {"type": "string"})
        self.assertEqual(step["properties"]["start_s"], {"type": "integer"})
        gemini = to_gemini_json_schema(RecipeExtraction)["$defs"]["HowToStep"]
        self.assertIn("section", gemini["required"])
        self.assertNotIn("default", gemini["properties"]["section"])

    def test_step_without_section_still_validates(self):
        extraction = parse_recipe_extraction(json.dumps(_valid_recipe()))
        self.assertEqual(extraction.recipeInstructions[0].section, "")
        payload = _valid_recipe(recipeInstructions=[{"text": "Simmer.", "section": "Sauce"}])
        extraction = parse_recipe_extraction(json.dumps(payload))
        self.assertEqual(recipe_dict_from_extraction(extraction)["recipeInstructions"][0]["section"], "Sauce")


def _steps(steps):
    from chef import postprocess_recipe
    return postprocess_recipe({"name": "x", "recipeInstructions": steps}, "https://example.com")["recipeInstructions"]


def _runs(steps):
    return [(s.get("section", ""), s["text"]) for s in steps]


class PostprocessStepSectionTests(unittest.TestCase):
    def test_steps_without_sections_keep_their_exact_shape(self):
        self.assertEqual(
            _steps([{"text": " A "}, {"text": "B", "section": ""}, "C", {"text": "  "}, ""]),
            [
                {"@type": "HowToStep", "text": "A"},
                {"@type": "HowToStep", "text": "B"},
                {"@type": "HowToStep", "text": "C"},
            ],
        )

    def test_a_section_that_returns_later_stays_a_separate_run(self):
        steps = _steps([
            {"text": "Chop.", "section": "Sauce"},
            {"text": "Layer.", "section": "Assemble"},
            {"text": "Simmer.", "section": "Sauce"},
        ])
        self.assertEqual(_runs(steps), [("Sauce", "Chop."), ("Assemble", "Layer."), ("Sauce", "Simmer.")])

    def test_unsectioned_steps_are_not_moved(self):
        steps = _steps([
            {"text": "Marinate.", "section": "Marinade"},
            {"text": "Grill.", "section": "Grill"},
            {"text": "Serve.", "section": ""},
        ])
        self.assertEqual([s["text"] for s in steps], ["Marinate.", "Grill.", "Serve."])
        self.assertNotIn("section", steps[2])

    def test_a_run_takes_its_first_spelling(self):
        steps = _steps([
            {"text": "A", "section": "Sauce"},
            {"text": "B", "section": "sauce"},
            {"text": "C", "section": "Grill"},
        ])
        self.assertEqual(_runs(steps), [("Sauce", "A"), ("Sauce", "B"), ("Grill", "C")])

    def test_a_single_section_covering_every_step_is_cleared(self):
        steps = _steps([{"text": "A", "section": "Preparation"}, {"text": "B", "section": "preparation"}])
        self.assertEqual(steps, [{"@type": "HowToStep", "text": "A"}, {"@type": "HowToStep", "text": "B"}])

    def test_how_to_section_input_is_flattened_not_dropped(self):
        steps = _steps([
            "Preheat the oven.",
            {"@type": "HowToSection", "name": " For the  sauce ", "itemListElement": [
                "Chop the onion.",
                {"@type": "HowToStep", "text": "Simmer 10 minutes."},
                {"@type": "HowToStep", "text": ""},
            ]},
            {"@type": "HowToSection", "name": "Assembly", "itemListElement": [{"text": "Layer."}]},
        ])
        self.assertEqual(_runs(steps), [
            ("", "Preheat the oven."),
            ("For the sauce", "Chop the onion."),
            ("For the sauce", "Simmer 10 minutes."),
            ("Assembly", "Layer."),
        ])

    def test_step_name_is_not_a_section(self):
        steps = _steps([{"@type": "HowToStep", "name": "Boil", "text": "Boil water."}, {"text": "Add pasta."}])
        self.assertEqual(steps, [{"@type": "HowToStep", "text": "Boil water."}, {"@type": "HowToStep", "text": "Add pasta."}])

    def test_clean_steps_is_idempotent(self):
        from recipe_schema import clean_steps

        source = [
            {"text": "A", "section": "Sauce"},
            {"text": "B", "section": "SAUCE"},
            {"text": "C"},
            {"@type": "HowToSection", "name": "Grill", "itemListElement": ["D"]},
        ]
        once = clean_steps(source)
        self.assertEqual(clean_steps(once), once)
        self.assertEqual(clean_steps([]), [])
        self.assertEqual(clean_steps(None), [])

    def test_a_step_with_child_items_keeps_its_own_text(self):
        from recipe_schema import clean_steps

        source = [
            {"@type": "HowToStep", "text": "Knead the dough.", "itemListElement": [
                {"@type": "HowToDirection", "text": "Fold."}, {"@type": "HowToTip", "text": "Oil your hands."},
            ]},
            {"text": "Rest.", "itemListElement": []},
            {"text": "Shape.", "itemListElement": None},
            {"text": "Bake.", "itemListElement": {"text": "x"}},
            {"itemListElement": None},
        ]
        steps = clean_steps(source)
        self.assertEqual(steps, [
            {"@type": "HowToStep", "text": "Knead the dough."},
            {"@type": "HowToStep", "text": "Rest."},
            {"@type": "HowToStep", "text": "Shape."},
            {"@type": "HowToStep", "text": "Bake."},
        ])
        self.assertEqual(clean_steps(steps), steps)

    def test_an_untyped_group_without_text_is_a_section(self):
        from recipe_schema import clean_steps

        source = [
            {"text": "Preheat."},
            {"name": "Sauce", "itemListElement": ["Chop.", {"text": "Simmer."}]},
            {"@type": "HowToSection", "name": "Empty", "itemListElement": []},
        ]
        steps = clean_steps(source)
        self.assertEqual(_runs(steps), [("", "Preheat."), ("Sauce", "Chop."), ("Sauce", "Simmer.")])
        self.assertEqual(clean_steps(steps), steps)

    def test_section_is_capped_and_collapsed(self):
        steps = _steps([{"text": "A", "section": "x" * 300}, {"text": "B"}])
        self.assertEqual(steps[0]["section"], "x" * 120)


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


class ChefGroundingToolsTests(unittest.TestCase):
    """The tool loop before the yield estimate: optional, and never fatal."""

    def setUp(self):
        from unittest.mock import patch

        import nutrition
        from chef import Chef

        nutrition._off_cache.clear()
        self.addCleanup(nutrition._off_cache.clear)
        no_network = patch.object(nutrition, "_lookup_enabled", return_value=False)
        no_network.start()
        self.addCleanup(no_network.stop)
        self.chef = Chef(source_url="https://example.com/video", description="", transcription="")
        self.llm_payloads = []

        def _call_llm(system_prompt, user_content, **kwargs):
            self.assertEqual(kwargs["schema_name"], "yield_nutrition")
            self.llm_payloads.append(json.loads(user_content))
            return json.dumps(_valid_nutrition())

        self.chef._call_llm = _call_llm

    def _recipe(self, **overrides):
        recipe = {
            "recipeIngredients": [
                {"food": "pasta", "quantity": "200", "unit": "g"},
                {"food": "grapeseed oil", "quantity": "2", "unit": "tbsp"},
            ],
            "recipeIngredient": ["200 g pasta", "2 tbsp grapeseed oil"],
            "recipeInstructions": [{"text": "Boil pasta."}],
        }
        recipe.update(overrides)
        return recipe

    @staticmethod
    def _kcal(recipe):
        return float(recipe["nutrition"]["calories"].split()[0])

    def test_tool_overrides_reach_the_stored_nutrition(self):
        calls = []

        def _run_tools(system_prompt, user_content, tools, handlers, **kwargs):
            calls.append(json.loads(user_content))
            result = handlers["lookup_food_nutrition"](
                {"food": "canola oil", "ingredient": "grapeseed oil"})
            return [{"tool": "lookup_food_nutrition",
                     "args": {"food": "canola oil", "ingredient": "grapeseed oil"},
                     "result": result}]

        self.chef.session.run_tools = _run_tools
        recipe = self.chef._enrich_yield_and_nutrition(self._recipe())

        self.assertEqual(calls[0]["unmatched_ingredients"],
                         [{"food": "grapeseed oil", "quantity": "2", "unit": "tbsp"}])
        self.assertEqual(len(self.llm_payloads), 1)
        self.assertEqual(self.llm_payloads[0]["tool_results"][0]["result"]["source"], "table")
        self.assertEqual(recipe["recipeYield"], "4 servings")
        # 200 g pasta + 27.6 g oil over 4 servings, not pasta alone (~66 kcal).
        self.assertGreater(self._kcal(recipe), 120)

    def test_a_failing_tool_loop_falls_back_to_the_plain_estimate(self):
        def _run_tools(*args, **kwargs):
            raise RuntimeError("provider rejected tools")

        self.chef.session.run_tools = _run_tools
        with self.assertLogs("chef", level="WARNING") as logs:
            recipe = self.chef._enrich_yield_and_nutrition(self._recipe())

        self.assertIn("RuntimeError", logs.output[0])
        self.assertNotIn("provider rejected tools", logs.output[0])
        self.assertEqual(self.llm_payloads[0]["tool_results"], [])
        self.assertEqual(recipe["recipeYield"], "4 servings")
        self.assertLess(self._kcal(recipe), 70)

    def test_no_model_call_when_nothing_is_missing(self):
        def _run_tools(*args, **kwargs):
            raise AssertionError("no tool loop expected")

        self.chef.session.run_tools = _run_tools
        recipe = self.chef._enrich_yield_and_nutrition(self._recipe(
            recipeYield="2", servings=2, prepTime="PT5M", cookTime="PT10M", totalTime="PT15M"))
        self.assertEqual(self.llm_payloads, [])
        self.assertIn("nutrition", recipe)

    def _anthropic_session(self, *turns):
        from unittest.mock import Mock

        from ai_providers import ANTHROPIC, AiProvider, AiSession

        session = AiSession(AiProvider(id="c", name="Claude", api_type=ANTHROPIC,
                                       api_key="k", model="claude-sonnet-4-5"))
        session._client = Mock()
        session._client.messages.create.side_effect = list(turns)
        self.chef.session = session
        return session

    def test_the_real_tool_loop_gets_the_chef_tools_and_the_tool_prompt(self):
        from types import SimpleNamespace

        from chef_tools import CHEF_TOOLS
        from helpers import get_yield_nutrition_prompt

        session = self._anthropic_session(
            SimpleNamespace(content=[SimpleNamespace(
                type="tool_use", id="t1", name="lookup_food_nutrition",
                input={"food": "canola oil", "ingredient": "grapeseed oil"})]),
            SimpleNamespace(content=[SimpleNamespace(type="text", text="done")]),
        )
        recipe = self.chef._enrich_yield_and_nutrition(self._recipe())

        first = session._client.messages.create.call_args_list[0].kwargs
        self.assertIs(first["tools"], CHEF_TOOLS)
        self.assertEqual(first["system"], get_yield_nutrition_prompt(with_tools=True))
        self.assertNotIn("Return a single valid JSON object", first["system"])
        self.assertEqual(self.llm_payloads[0]["tool_results"][0]["tool"], "lookup_food_nutrition")
        self.assertGreater(self._kcal(recipe), 120)
        self.assertFalse([key for key in recipe if key.startswith("_")])

    def test_a_model_that_rejects_tools_mid_loop_leaves_no_trace(self):
        from types import SimpleNamespace
        from unittest.mock import patch

        import nutrition

        session = self._anthropic_session(
            SimpleNamespace(content=[SimpleNamespace(
                type="tool_use", id="t1", name="lookup_food_nutrition",
                input={"food": "canola oil", "ingredient": "grapeseed oil"})]),
            Exception("400 'tools' is not supported with this model"),
        )
        with patch.object(session, "_remember_model") as remember:
            recipe = self.chef._enrich_yield_and_nutrition(self._recipe())

        remember.assert_not_called()
        self.assertEqual(session.model, "claude-sonnet-4-5")
        self.assertEqual(session._client.messages.create.call_count, 2)
        self.assertEqual(len(self.llm_payloads), 1)
        self.assertEqual(self.llm_payloads[0]["tool_results"], [])
        self.assertNotIn("grapeseed oil", nutrition._off_cache)
        self.assertLess(self._kcal(recipe), 70)


if __name__ == "__main__":
    unittest.main()
