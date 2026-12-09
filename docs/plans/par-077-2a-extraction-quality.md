# PAR-077 step 2a: extraction quality (tags, servings, Hebrew spelling, steps)

## Evidence

Production library, 93 Hebrew recipes (92 from videos):

- 92 have no tags: `RecipeExtraction` has no tags field, so video imports never produce `keywords`.
- 60 have no servings: `recipeYield` is the placeholder "מספר מנות". Being non-empty, it stops
  `chef.py::_enrich_yield_and_nutrition` from estimating servings, so per-serving nutrition is the whole
  recipe. The estimate's fallback text is also English ("4 servings") on Hebrew recipes.
- OCR/speech-to-text slips: "200% כבינה" for "200 גרם גבינה 9%", "הוגת כבינה היפנית" for "עוגת גבינה
  יפנית"; creator calls to action and tips stored as steps.

## Approach

The extraction model returns the data already structured; our code only validates it (types, bounds, caps,
exact spelling against stored names). No parser interprets free text the model wrote.

1. Tags chosen by the model
   - `RecipeExtraction.keywords: list[str]` (default `[]`, but every generated schema requires it).
     `recipe_dict_from_extraction` passes it on as the schema.org `keywords`, which
     `kitchen/recipes.py::_tag_names` stores as tags.
   - `existing_tags` (library tag names, most used first, at most 150, `LIMIT` in SQL; `[]` on a missing DB or
     table, only `sqlite3.Error` is caught) goes in the video and web payloads.
   - Prompt: 3 to 6 tags in the recipe language (course, main ingredients, named key product or flavour,
     cuisine when clear; a diet tag only when every ingredient allows it); reuse an `existing_tags` entry
     spelled exactly when one means the same, a new tag only when confident none fits; no hashtags, creator
     names or religious dietary categories.
   - `chef.canonical_tags` validates: trim, drop empties, cap 40 characters and 6 tags, dedupe, and a tag equal
     to a library tag after NFC, whitespace and case normalization takes the stored spelling. No fuzzy match.
   - Privacy: tag names now go to the AI provider on imports; `ui/privacy_page.py` (en and he) and
     `docs/store/privacy-policy.md` say so.
2. Servings from the model
   - `RecipeExtraction.servings: int` (0 = the sources give no number), required in every schema.
     `recipeYield` is display text the model writes in the recipe language, "" when unknown.
   - `postprocess_recipe` keeps `servings` only when it is an int in 1..50 (`clamp_servings`); else the key is
     dropped. The key is named `servings` because `kitchen/recipes.py::save_from_schema` already reads
     `schema["servings"]` before parsing `recipeYield`, and `helpers.extract_servings` (nutrition, Tandoor,
     Mealie exporter) now reads it first too. Recipes from other importers have no such key: unchanged.
   - `_enrich_yield_and_nutrition`: `need_yield` means "no valid servings integer"; the estimate then sets
     `servings` and fills `recipeYield` only when its text is empty. The deterministic yield guard and the
     language-detection fallback text are gone.
   - Preview confirmation never touches the yield; when the user retypes it, the model's `servings` is dropped
     so the text they typed wins.
3. Prompt rules (narrowed after review)
   - Spelling: only clear recognition errors in `audio_transcript` and `on_screen_text` (swapped similar
     letters, right-to-left words in the wrong order); keep correct names, brands and wording; never
     translate. Video prompt only.
   - A percentage after a product name goes in notes, never quantity; a ratio stays in notes with quantity
     empty; never reconstruct an amount that is not certain.
   - Steps: drop greetings, sign-offs and calls to action; append a tip to its step.
   - With no target language the prompts name no language.
4. Sous Chef invent uses the same schema and gets the `servings` instruction.

Out of scope: deterministic food-name correction, nutrition guard and matching, tag backfill, re-import,
how other importers derive servings.

## Parity

Server-only. No change to `contracts/`, the bridge, `parity.yaml` or either app; both apps load the same
recipes through the WebView, so they get the better recipes with no native work.
No new user-visible strings.

## Tests

`tests/test_extraction_quality.py`: schema and mapping for `servings` and `keywords`, tag validation, `existing_tags`
(payloads, SQL limit, no DB), servings bounds and the estimate, the integer beating the yield text on save and in
nutrition, preview confirmation, prompt rules. Also the privacy page (en, he) and a multi-language check that an
unset target language names no language.

## Changes from the plan

- The golden fixtures need no update: `keywords` and `servings` have defaults, so fixtures without them validate.
- Review findings on the first version (deterministic yield guard, language-detected yield text, fuzzy-ish tag
  matching, broad spelling and percentage rules, a Hebrew-only letter list in the prompt) led to the owner decision
  below.
- Owner decision: our own parsers must not interpret what the model wrote. The model returns `servings` and tags
  in the final form, and the code validates only. The yield guard, the fallback yield text and the stash of
  parser-based review fixes were dropped.
- `list_tags` gained an optional `limit`, applied in SQL.
- The existing test that expected no model call with `recipeYield="2"` now passes `servings=2` too.
- Parity: server-only; both apps get it through the WebView. The apps open `/privacy` in the browser (server
  rendered), so the privacy text change needs no native change.
- Review round 2 (the model returns data, our code only validates):
  - `servings` is strict in `RecipeExtraction` and the yield estimate (`valid_servings`): a bool, string, float or
    count outside 1..50 becomes an explicit unknown, `servings: 0`, never coerced. `helpers.extract_servings`,
    `save_from_schema` and the photo/PDF importer treat the key as explicit: no fallback to the model's display
    text. Without the key (legacy recipes, other importers, a retyped yield) the text fallback stays.
  - The editor drops `servings` when the yield text changes; export takes the count from the current DB row.
  - Tags: matched before the 40-character cut, stored names over 40 are not reuse candidates, list entries are
    never split on commas (only a legacy single string is).
  - Prompts: recognition fixes are not translation, reused tags are kept as given, a percentage goes to notes only
    when it describes the product's composition; the yield/timing fallback names no language and asks for servings
    only when the count is unknown.
  - `existing_tag_names` makes no empty DB file; `list_tags(limit=0)` returns no rows.

Parent check after the second review: `save_from_schema` treats only an explicit `servings: 0` (or a
bool) as unknown. Any other count that is not a model-range integer comes from an imported document
(a re-imported export with 60 servings, another app's "4") and keeps the old parsing.
