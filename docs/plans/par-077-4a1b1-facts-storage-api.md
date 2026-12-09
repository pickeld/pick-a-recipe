# PAR-077 step 4a1b1: per-ingredient facts stored and served (backend only)

Stacked on 4a1a (`par-077-4a1a-facts-validation`), which adds `ingredient_facts.py` (the validator and the
arithmetic). The next branch, 4a1b2 (`par-077-4a1b2-facts-carry`), keeps the facts across library edits and
staged imports; 4a2 adds the AI call that produces them. Nothing here calls a model: the facts arrive from tests
or from 4a2.

## Approach

1. Storage: nullable columns through `kitchen/db.py::ADDED_COLUMNS` (an old database gets them on migrate).
   - `recipe_ingredients`: `grams`, `grams_basis`, `food_en`, `per_100g` (JSON), `nutrition_source`,
     `unit_code`, `fact_amount`, `fact_amount_max` (`quantity_value` and `quantity_max` already hold our own
     parse of the text).
   - `recipe_nutrition`: `coverage`, `looked_up`, `estimated`.
   - Facts travel on the rows of a recipe dict (`recipeIngredients[i]["facts"]`); `save_from_schema` writes them
     to the columns and strips them from the stored `schema_json`, so exports are unchanged.
2. Facts are server-owned. Only server-made structured rows (`recipeIngredients`) keep them, and only when the
   caller passes `trusted_facts` (`save_from_schema(trusted_facts=True)`): here only a pipeline extraction
   (`kitchen/library.py`). Rows of Schema.org's `recipeIngredient` never carry facts, and a browser draft
   (`POST /recipes`, Sous Chef) never brings them. Staged imports are not trusted yet (4a1b2).
3. Library edits: an ingredient edit re-reads every line, as before, so the edited recipe loses its facts until
   4a1b2; a servings or other non-ingredient edit keeps them.
4. Nutrition (`compute_nutrition` / `_write_nutrition` use `ingredient_facts.estimate_nutrition`). Unknown
   servings store `per_serving` `{}` (the column is NOT NULL) and keep the total.
5. API and export. `GET /recipes/<id>` `nutrition` gains `servings`, `coverage`, `looked_up` and `estimated`
   (additive).
   - Computed (`auto`) nutrition: `total` is the stored sum; only a view at another serving count
     (`?servings=`) scales it. Without known servings `per_serving` is `{}`, also for a row saved before this
     step (which counted the whole recipe as one serving); the library list and the meal plan then show no
     per-serving calories, and the JSON export (`recipe_to_schema`) has no `nutrition` key.
   - Nutrition given per serving (`manual`, typed by hand, or `source`, from the document): `per_serving` is as
     given, and `total` is per serving x the requested, else the current, serving count (`{}` when neither is
     known). A servings edit therefore moves the total.
6. Nothing changes without facts: recipes saved before, or by paths that do not ground, keep the table path.

## Parity

Server-only. The API change is additive (new keys on `nutrition`, an empty `per_serving` object when servings
are unknown); neither app reads nutrition today, and the web keeps working. No `contracts/**`, bridge,
`parity.yaml` or app-facing route changes, so no `mobile-impact` trigger. Both apps are unaffected.

## Tests

`tests/test_ingredient_facts_storage.py`: storage and an old database, the API total for computed and manual
nutrition, servings edits, legacy rows without servings (API, export, library list, meal plan), and client
facts never kept.

## Changes from the plan

Review findings that changed this part since the first draft (`par-077-4a1-ingredient-facts`), and the split:

- Split for size: storage and the API are this branch; library edits and staged imports are 4a1b2.
- Facts were accepted from the client (`normalize_ingredient`). They are server-owned (point 2).
- Manual nutrition kept a frozen total: pinned at 100 kcal a serving for 4 and edited to 8 servings it showed
  400 (should be 800), and 600 at a 12-serving view (should be 1200). Per-serving nutrition derives its total
  from the serving count (point 5).
- A legacy automatic row for a recipe without servings exported the whole recipe as one serving. Per-serving
  figures of automatic rows are hidden at read time when servings are unknown (point 5).
- The API total was rebuilt from the rounded per-serving values (4.9 kcal stored showed as 0). It is the stored
  sum.
- The JSON export wrote zeros for unknown servings; it omits `nutrition`.
- Unknown servings: the API keeps `nutrition.per_serving` as an empty object instead of null, because the web
  reads `nutrition.per_serving.calories` and a null would crash the recipe page. `servings` is null then. The
  web PR can switch to null together with its change.
- Every ingredient row has the facts' `unit_code` column; the model's `amount` and `amount_max` are stored in
  `fact_amount` and `fact_amount_max` because `quantity_value` and `quantity_max` already hold our own parse.
- Previously saved recipes keep `coverage`, `looked_up` and `estimated` NULL until their nutrition is next
  recalculated (an ingredient or servings edit).
