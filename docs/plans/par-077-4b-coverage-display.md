# PAR-077 step 4b: show nutrition only as far as it was counted

Stacked on #422. The recipe `nutrition` payload carries `coverage`, `looked_up`,
`estimated`, `servings` and per-line `source`. This step makes the UI honour them.

## Thresholds (owner decision)

Share counted = `coverage`, else `matched / usable` (old rows). Hand-entered and
source nutrition is always shown, unlabelled.

- `>= 0.8`: shown normally.
- `0.4 .. 0.8`: shown with an "Incomplete estimate" label and the ingredients not counted.
- `< 0.4`: no values, "not enough data" message and the ingredients not counted.
- servings unknown: no per-serving tile or tab; whole-recipe values and a hint.
  (The recipe page has no control for the base serving count, so no link.)
- lines with `source: 'estimate'` get an "Estimated" tag in a short list.

## Where

- `ui/frontend/src/lib/nutrition-display.ts`: the one pure function (+ tests in `src/lib`).
- `NutritionPanel` (recipe page, shared page), recipe-page stat tile, library card.
- Server, additive: list items get `nutrition_coverage` (None for hand-entered/absent);
  the card hides calories below 0.4 through the shared function. The meal plan
  drops `per_serving` below 0.4 server-side (day totals are summed there), using
  `NUTRITION_MIN_SHARE` / `nutrition_share` in `kitchen/recipes.py`, mirrored in the TS file.
- Strings in `en.ts` and `he.ts` (`nutrition.*`); the label and list use `dir="auto"` and logical spacing for RTL.

## Parity

Web plus one additive API field. The components are the same in app mode
(`isNativeApp()` does not branch on any of them); both apps show it through the
WebView. No native change, no bridge or `parity.yaml` change. Not a mobile-impact path.

## Changes from the plan

Review fixes on top of the first commit:

- The shared page gates `NutritionPanel` on `recipe.nutrition` being present, so hand-entered nutrition (usable 0) renders; `e2e/shared-nutrition` covers it, unknown servings and Hebrew, in the browser and app-mode projects.
- The manual-edit dialog starts blank when per-serving values are not shown.
- The library card carries a text "Incomplete estimate" chip at 40-80% coverage.
- Outbound/exported Schema.org nutrition: below `NUTRITION_MIN_SHARE` it is omitted (JSON export, `chef.set_schema_nutrition`, so also the Tasks preview, approval and Mealie/Tandoor); hand-entered and source figures are exempt. 40-80% goes out as is. `set_schema_nutrition` also sets `nutritionIncomplete: true` on the preview recipe (not a Schema.org field; dropped from the JSON export) so the Tasks preview and editor show the "Incomplete estimate" label. `NUTRITION_FULL_SHARE` joins `NUTRITION_MIN_SHARE` in `kitchen/recipes.py`.
- The incomplete badge uses the outline badge's theme foreground (the amber text was 3.19:1). "Counted" shows one decimal, rounded down so it never crosses a threshold (39.9%); legacy rows without coverage say "1 of 4 ingredients counted".
- The library list reads coverage independently of the servings filter, so `nutrition_coverage` stays while `calories` is null.
