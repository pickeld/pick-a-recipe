# PAR-077 step 4a1a: per-ingredient facts, validated and summed (backend only, no wiring)

Stacked on PR #415 (`par-077-2a-extraction-quality`), which gives a validated integer `servings`.
Step 4a is three branches: this one (the validator and the arithmetic), 4a1b
(`par-077-4a1b-facts-storage`: storage, API, export, editor matching, staged imports) and 4a2 (the AI call
that produces the facts). Nothing here is called by the app yet: `ingredient_facts.py` is new and only its
tests use it.

## Evidence

Production library, 93 Hebrew recipes, nutrition coverage (ingredients matched / usable):

- 35 recipes under 50%, 37 at 50-74%, 18 at 75-99%, 3 at 100%.
- One recipe shows 7 kcal per serving: only vanilla matched. "כבינה" (a misspelled cheese) had quantity 200 and
  no unit; Lotus cookies and Lotus spread are not in the food table.
- 110 of 988 ingredients have a quantity and no unit. Units such as קילו, ליברה, אונקיות, גר and pack units
  (חבילה, פחית, צרור, גביע, קופסה) are not recognised, so those lines are never weighed.

## Approach

The model returns structured data and our code only validates it and does arithmetic. No new text parser.

1. Validation (`ingredient_facts.check_fact`, `clean_facts`). A fact is one ingredient's `amount`, `amount_max`
   (0 none), `unit` (g, kg, ml, l, tsp, tbsp, cup, fl_oz, oz, lb, piece, pinch, none), `grams` (0 unknown),
   `grams_basis` (stated, converted, typical_piece, package, estimated, unknown), `food_en`, `per_100g` (kcal,
   protein_g, fat_g, carbs_g, fiber_g, sugar_g, sodium_mg, cholesterol_mg) and `nutrition_source` (table,
   open_food_facts, estimate, none). An invalid entry is dropped, never repaired: that ingredient falls back to
   the local table.
   - Types and enums; numbers are compared to their bounds before any float conversion (an int of 10**400 is
     dropped, not an `OverflowError`).
   - The index is an integer in range and given once (a repeated index drops every entry for it).
   - `grams` 0..20000, with a basis other than `unknown` when above 0. `amount` and `amount_max` 0..100000,
     `amount_max` 0 or at least `amount`.
   - Field relationships: a line written as a weight must weigh it (g: grams is amount; kg: amount x 1000; oz
     and lb likewise; 10% or 1 g of slack; a range is weighed at its larger end); a pinch is at most 5 g; sugar
     and fiber are at most the carbs (1 g of slack). Volumes and pieces depend on the food, so they are not
     checked.
   - `per_100g` complete, kcal 0..902, macros 0..100 g (sum at most 105), sodium 0..40000 mg, cholesterol
     0..5000 mg; every food of the local table passes. `food_en` one line of at most 100 characters; a source
     other than `none` must bring `per_100g`.
2. Column helpers for 4a1b: `FACT_COLUMNS`, `fact_columns` and `facts_from_row` (which re-checks a stored row).
3. Arithmetic (`ingredient_facts.estimate_nutrition`): total = sum(grams x per_100g / 100) over lines with
   facts, the existing table path (`nutrition._nutrients_for`, `ingredient_grams`) for the others. Per serving
   and total both come from the unrounded sum. A line with 0 g adds nothing and counts as matched, looked up or
   estimated for no one. Unknown servings give `per_serving` null; the total is kept. `coverage` = grams of
   lines with nutrition / grams of all lines with a known weight (estimated weights count). `looked_up` counts
   lines costed from the table or Open Food Facts, `estimated` those the model estimated. The per-line
   breakdown gains `source` and `grams_basis`. No coverage threshold: that is the web PR's decision.

## Parity

Server-only, and nothing calls the new module yet: no API, contract, bridge or route change. Both apps are
unaffected; no `mobile-impact` trigger.

## Tests

`tests/test_ingredient_facts.py`: the validator (enums, bounds, huge ints, written weights, pinch, sugar and
fiber, every local-table food, duplicates and indexes), the column round trip, and the arithmetic (unrounded
sum, coverage, 0 g lines, unknown servings, table fallback).

## Changes from the plan

- Split from the first 4a1 draft (`par-077-4a1-ingredient-facts`) at the reviewer's boundary, for PR size: the
  validator and the arithmetic here, everything that stores or serves facts in 4a1b.
- A 0 g line counted as matched, looked up or estimated; it counts for nothing.
- Per serving was rebuilt from a rounded total; both come from the unrounded sum.
- The field checks of point 1 (relationships between amount, unit, grams and nutrients; bounds before float
  conversion) are new.

Third review: `check_fact` returned rounded numbers, and a rounded copy could fail the same
check when read back (0.0055 kg against 6.5 g passed, the stored 0.005 kg did not). It now keeps
the validated values; display rounds.
