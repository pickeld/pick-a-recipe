# Issue #81: units glued into the quantity ("300g g")

## The bug

A tiny extraction model produced ingredient rows like {quantity:"300g", unit:"g", food:"Nudeln"}, {"150g","g","weiße Bohnen"}, {"250ml","ml","Gemüsebrühe"}, {"1/3 TL","TL","Muskat"}, {"1/2 TL","TL","Salz"}, {"2","EL","Hefeflocken"}, {"2 Zehen","","Knoblauch"}, {"","","Salz", notes:"je nach Gehalt der Gemüsebrühe"}. Preview (joins quantity+unit) showed "300g g". helpers.coerce_num (helpers.py:279) is float() after a comma swap, so "300g", "1/3", "½", "2 Zehen" → 0; tandoor.py:93-103 sends amount 0 + no_amount true → Tandoor hides amount AND unit. Mealie (mealie.py:207, disableAmount when 0/None at :229-230) has the same symptom.

## Research summary

- coerce_num callers (only three; all rely on 0-on-failure and range→low): tandoor.py:93, mealie.py:207, units.py:151 quantity_to_grams (feeds nutrition.py:511, chef_tools.py:38). No circular import if helpers imports kitchen.quantities (kitchen/quantities.py imports only re/dataclasses at top; units imported lazily).
- kitchen.quantities.parse_quantity: "1/3"→0.333, "½"→0.5, "1 ½"→1.5, "2 Zehen"→2, "2 EL"→2, "1,5"→1.5, "1-2"→1 max 2, "2–3"→2 max 3, "a pinch"→1.0; "300g"/"250ml"/"1.5kg"→None. _parse_single (:78) sums all numbers and skips unknown tokens ("3 4"→7, "2 x 400g"→2) — hence the strict mode below.
- chef.postprocess_recipe (chef.py:86-170): trims fields (~:102-108), raw_line = model raw or joined parts (:110-116), dedup key (section.casefold(), food.casefold()), sums with float() (:126-134), then group_ingredients_by_section, normalize_ingredient_units (:153), rebuilds flat recipeIngredient (:155-160), clean_steps. Preview edits go through chef.apply_confirmed_recipe (chef.py:171-191) → postprocess_recipe; kitchen chat draft kitchen/souschef.py:485 also calls it.
- kitchen/ingredients.py:26 `_is_unit(token)`; units.py canonicalize_unit (:110) knows English+Hebrew volume/mass, count→piece, pinch; NOT German EL/TL/Zehe(n)/Prise/Stück/Bund/Dose.
- Stale raw: postprocess keeps model raw whenever set; the preview edit form sends the original raw unchanged even after Qty/Unit edits; the kitchen view (ui/frontend/src/lib/kitchen-format.ts:54-55) and kitchen editor (section-text.ts:87) show raw.
- #75 design rules to keep: sections never merged across blocks (dedup key includes section); steps never reordered; unsectioned ingredient rows first; step `section` key omitted when empty (recipes without sections byte-identical); kitchen editor sends {raw, section} rows that the server parses — don't break those.
- Frontend and Flutter mobile app need no change (client never parses quantities; mobile is a sign-in shell, WebView plan).
- Prompts at helpers.py:450 and :505 describe "quantity".
- Tests: tests/test_exporter_sections.py (helpers _ing, _recipe, _tandoor_rows; Tandoor.__new__(Tandoor)._to_tandoor_payload; Mealie tests), tests/test_recipe_schema.py:197-252, tests/test_kitchen_quantities.py, tests/test_units_nutrition.py, tests/test_golden_recipes.py, tests/test_step_sections_e2e.py. CI: Python 3.11, `pip install -r requirements-dev.txt`, `python -m pytest tests/ -q`. No venv exists — create `.venv` in the worktree (gitignored? check; don't commit it).

## Plan

Keep section grouping, the (section, food) dedup key, step order, and omission of empty step `section` keys unchanged.

1. Parse structured quantities without guessing. Add an opt-in strict mode to kitchen/quantities.py (parse_quantity(..., strict=True) or a separate parse_structured_quantity) and use it in helpers.coerce_num. Accept complete decimals (incl. comma decimals), slash and Unicode fractions, mixed fractions, and ranges; reject partial matches such as "2 große" and "2 x 400g". Keep the wrapper's zero-on-failure and range-low behaviour; leave the kitchen parser's default mode unchanged. Tell both extraction prompts (helpers.py ~450, ~505) that the unit belongs only in `unit`, never in `quantity`.

2. Split units before dedup. Add a shared structured-field helper in kitchen/ingredients.py (e.g. split_quantity_unit(quantity, unit) -> (quantity, unit)) and call it in chef.postprocess_recipe right after trimming fields, before food_key/raw/dedup. Match the longest recognised unit suffix, glued ("300g", "1.5kg", "1,5kg", "250ml") or spaced ("1/3 TL", "2 Zehen", "3-4 g"), only if the entire remaining prefix parses in strict mode. Reuse existing unit recognition and add German spellings (EL/Esslöffel, TL/Teelöffel, Zehe/Zehen, Prise, Stück, Bund, Dose) for RECOGNITION ONLY — do not make normalize_ingredient_units rewrite the stored unit "EL"→"tbsp" (recipes stay in their own language). Fill an empty unit from the suffix (keeping the source spelling); remove a suffix that duplicates the explicit unit (compare canonicalized, casefolded) while keeping the explicit unit. Leave conflicting units ("300g" with unit "ml"), unknown words, and unit-only quantities ("g") untouched for the fallback; never infer 1. Keep dedup arithmetic unchanged.

3. Refresh only stale raw. When the split changed qty/unit, rebuild that row's raw/display line from the final fields (if a split row merged into another, use the final merged quantity), keeping the source unit spelling. In apply_confirmed_recipe, clear carried-over raw when it matches a previous row's raw text but that row's structured fields changed; match by content, not position. Preserve untouched source lines and leave kitchen {raw, section} inputs alone.

4. Preserve text in both exports. Apply the same split per row in tandoor.py (~:93) and mealie.py (~:205) so old history re-uploads work without reprocessing. For a non-empty quantity that still can't be parsed, prepend its text to the visible note (keep existing notes/modifiers; cap Tandoor's note at 256 chars). Keep disabled-amount flags and empty-quantity payloads unchanged otherwise. No note for valid ranges; exporters still send the low endpoint.

Verification (add tests):
- Exporter tests (extend tests/test_exporter_sections.py or new tests/test_exporter_quantities.py): assert amount, unit, no_amount/disableAmount, and note for 300g/g, 250ml/ml, 1/3 TL/TL, 1/2 TL/TL, 2/EL, 2 Zehen/blank, blank Salz, and an unparseable quantity with existing notes. Exercise the issue rows both directly and after postprocess_recipe. Include a sectioned case ("Bohnen-Kürbis-Sauce", "Chili-Tofu") to show header rows unchanged.
- Normalisation regressions in tests/test_recipe_schema.py: 1.5kg, 1,5kg, 3-4 g, conflict, unit-only, "2 große", raw refresh, and apply_confirmed_recipe stale-raw clearing.
- tests/test_kitchen_quantities.py: strict mode cases; default mode unchanged.
- tests/test_units_nutrition.py: ½ cup → 120 g, range-low conversion, no inferred grams for unknown text / unsupported German units.
Run:
python -m pytest -q tests/test_exporter_sections.py tests/test_recipe_schema.py tests/test_golden_recipes.py tests/test_kitchen_quantities.py tests/test_units_nutrition.py tests/test_step_sections_e2e.py
python -m pytest tests/ -q
Also add a CHANGELOG.md entry if the repo keeps an Unreleased section.

## Changes from the plan

- Strict mode is `parse_quantity(text, strict=True)`. Its range separators are "-", "–", "—" and "to"; the word separators the default mode also takes ("or", "עד", "או") and number words ("half", "חצי") are rejected in strict mode, as are filler words ("about", "כ-200").
- The German recognition list also takes the plurals and short forms "Prisen", "Dosen" and "Stk". It lives in `kitchen/ingredients.py` (`_GERMAN_UNITS`) and is used only by `split_quantity_unit`; `_is_unit` and `parse_ingredient_line` (free-text lines from imports and the kitchen editor) are unchanged.
- In `apply_confirmed_recipe`, the "structured fields" compared against the stored row are food, quantity, unit and notes. Section is not compared, because the raw line never contains it.
- Tandoor joins the unread quantity and the existing note with ", "; Mealie adds it as the first of its " | "-joined note parts, matching how it already joins notes and modifiers.
- The exporter tests are in a new file, `tests/test_exporter_quantities.py`, with `tests/test_exporter_sections.py` left as is.
- Tests were run locally on Python 3.13 (no 3.11 interpreter in this environment); CI uses 3.11.

### After review

- Strict mode refuses thousands separators ("1,000", "1.500"): they could be a decimal or a separator, so the text goes to the note instead of a wrong amount. It now accepts ".5" and "5." as `float()` did.
- The "repeats the unit" check needs the same word (ignoring case, a trailing "." and a plural "s") when the canonical unit is the broad "piece" or "pinch" group, so "2 cloves" with unit "piece" stays as it was instead of losing "cloves".
- A suffix that is the same word as a non-empty unit field is dropped even when it is not a known unit ("1-2 Becher" / "Becher" → "1-2"). Free text with an unknown word and an empty unit still stays put.
- Strict parsing and the split collapse whitespace first, so long whitespace runs stay fast.
- A rebuilt line puts notes after a comma ("2 Zehen Knoblauch, gehackt"), matching how source lines write them.
- Behaviour change worth knowing: the old parser read the low end of a range even with text after it ("1-2 Becher" → 1, "2-" → 2). Strict mode rejects text after an amount unless the split above removes a unit first; what is still rejected goes to the note.
- "Stk." is stored as "Stk" (a trailing "." is dropped when the split fills an empty unit).
