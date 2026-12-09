# PAR-077 step 2a: extraction quality (tags, servings, Hebrew spelling, steps)

## Evidence

Production library, 93 Hebrew recipes (92 from videos):

- 92 have no tags: `RecipeExtraction` has no tags field, so video imports never produce `keywords`.
- 60 have no servings: `recipeYield` is the placeholder "מספר מנות". Being non-empty, it stops
  `chef.py::_enrich_yield_and_nutrition` from estimating servings, so per-serving nutrition is the whole
  recipe. The estimate's fallback text is also English ("4 servings") on Hebrew recipes.
- OCR/speech-to-text slips: "200% כבינה" for "200 גרם גבינה 9%", "הוגת כבינה היפנית" for "עוגת גבינה
  יפנית"; creator calls to action and tips stored as steps.

## Changes

1. Tags at extraction
   - `RecipeExtraction.keywords: list[str]` (default `[]` like `Ingredient.section`; `_require_every_property`
     makes every schema require it). `recipe_dict_from_extraction` already passes it on as the schema.org
     `keywords`, which `kitchen/recipes.py::_tag_names` stores as tags.
   - Video and web prompts: 3 to 6 short tags in the recipe language (course, main ingredients, named key
     product or flavour, cuisine when clear; a diet tag only when every ingredient allows it; no kosher
     categories, hashtags or creator names).
   - `existing_tags` (library tag names, most used first, at most 100, from `kitchen.recipes.list_tags`, `[]`
     when the kitchen DB is unavailable) goes in the video and web payloads, with a reuse rule. After
     extraction `chef.canonical_tags` trims, caps at 40 characters, matches existing names
     case-insensitively, dedupes and caps at 6.
   - Exporters: Tandoor reads `keywords` already. Mealie's exporter has no tags support at all (see open
     questions).
2. Hebrew/OCR spelling: prompt rule (swapped similar letters, RTL order slips; write as a cook would spell,
   never change an amount or invent an ingredient; a percentage is a note, a written unit stays the unit).
3. Steps: prompt rule only (drop greetings, sign-offs, calls to action; append a tip to its step).
4. Servings
   - `postprocess_recipe` drops a `recipeYield` with no digit and no number word (`kitchen.quantities`
     parser), so the estimate runs.
   - Prompt: `recipeYield` is "" when sources give no number.
   - `apply_yield_nutrition_guardrails` fallback is `"{n} מנות"` when the recipe is Hebrew (target language
     `he`, or no target language and the recipe's own text is Hebrew), else `"{n} servings"`.
   - Saving "4 מנות" already gives servings 4 (`parse_servings` reads the digit); covered by a test.

Out of scope: deterministic Hebrew food-name correction, nutrition guard and matching, tag backfill,
re-import of existing recipes.

## Parity

Server-only. No change to `contracts/`, the bridge, `parity.yaml` or either app; both apps load the same
recipes through the WebView, so they get the better recipes with no native work.
No new user-visible strings.

## Tests

`tests/test_extraction_quality.py`: schema and mapping, tag canonicalization and fail-soft, `existing_tags`
in video and web payloads, placeholder yield dropped and the estimate triggered, Hebrew/English fallback
text, "4 מנות" save, prompt rule content.

## Changes from the plan

- The golden fixtures need no update: `keywords` has a default, so fixtures without it still validate.
- `kitchen/souschef.py::_INVENT_PROMPT` also asks for keywords, since invented recipes share the schema.
