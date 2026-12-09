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
