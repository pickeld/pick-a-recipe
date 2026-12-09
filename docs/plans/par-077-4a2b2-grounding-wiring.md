# PAR-077 step 4a2b2: grounding wired into the chef, the imports and the approval (backend only)

Stacked on 4a2b1 (`par-077-4a2b1-grounding-core`: the grounding call and its tools), on 4a2a (deadlines), 4a1b2
and 4a1b1 (library edits, storage, API) and 4a1a (validation, arithmetic). The web display is the next PR, 4b.

## Approach

1. Where it runs.
   - `Chef._ground_ingredients` runs after `_enrich_yield_and_nutrition` for videos and web pages;
     `kitchen/importers.py::from_photos` and `from_pdf` ground their extraction with the session they hold.
     Facts ride on the rows and are saved with `trusted_facts` (4a1b1, 4a1b2).
2. Nutrition on the recipe (`Chef`, and again on approval in `chef.apply_confirmed_recipe`) is
   `ingredient_facts.estimate_nutrition`, the mixed estimator.
   - Without known servings the recipe has no per-serving nutrition, whether grounding worked or not, and the
     chef estimates and looks up nothing for it.
   - After grounding, the chef costs a row without facts from the local table only (`nutrition.local_only()`:
     no Open Food Facts request, not even its cache); the grounding tools were the lookups. A failed or
     timed-out grounding makes no request at all and leaves the extraction's nutrition as it was.
3. The preview edit keeps the facts of rows it still has (`kitchen.recipes.carry_facts`, 4a1b2: unchanged food,
   quantity, unit and notes, one to one, within the same section first, rows without facts included); an edited
   row loses them, and a row from the browser never brings facts.
4. The README's nutrition line says what is looked up and what is estimated, and `ai-inventory.yaml` (with its
   generated `ai-inventory.scan.json`) lists the grounding prompt, the lookup-values guardrail and the tools'
   new caller.

### Which paths run it

| Path | Grounded | Why |
| --- | --- | --- |
| Video and web page (`Chef`) | yes | after `_enrich_yield_and_nutrition` |
| Photo and PDF import | yes | they already hold an `AiSession` |
| Direct Schema.org URL import, Mealie, Tandoor, Paprika, files, manual recipes | no | not model output; no AI call is made for them today |
| Sous Chef invent | no | the draft round-trips through the browser editor, which does not know the facts |
| Existing recipes | no | no backfill in this PR |

## Privacy

Unchanged from 4a2b1: the ingredient lines and tool results go to the admin's AI provider, generic English food
names to Open Food Facts. No change to `ui/privacy_page.py`, `docs/store/privacy-policy.md` or any user-visible
string.

## Parity

Server-only. No `contracts/**`, bridge, `parity.yaml` or app-facing route changes, so no `mobile-impact`
trigger. Both apps are unaffected.

## Tests

`tests/test_ingredient_grounding.py` (imports, chef and approval): an imported extraction saved with its facts,
and the approval (a rename and the browser's own facts keep 200 kcal per serving, an edited line, a retyped
yield, two identical lines under two headings, a weighed line removed while its unweighed twin stays, unknown
servings with and without grounding, a failed grounding keeping known servings' extraction nutrition), and no
Open Food Facts request after grounding whether it worked, failed or timed out, with known and unknown
servings. The chef tests that stub the pipeline also stub `_ground_ingredients`; the inventory test counts the
new prompt.

## Changes from the plan

Review findings that changed this step since the first draft (`par-077-4a2-ingredient-grounding`), and the
split:

- Split for size: the grounding call and its tools are 4a2b1.
- Approval carry-forward ignored sections: removing the Filling row gave an identical Frosting line Filling's
  250 g instead of its own 500 g (point 3; the shared matcher is in 4a1b2).
- Unknown servings with a failed grounding kept the extraction's 728 kcal as per serving (point 2).
- Approval used to discard grounded nutrition for outbound recipes (point 2).
- Scope: the direct Schema.org URL import and the other non-AI paths stay ungrounded (the owner's decision).
- Third review: with Frosting unweighed and Filling (250 g) removed on approval, Frosting took 250 g. Fixed in
  the shared matcher (4a1b2); the approval has its own test here (point 3).
- Third review: after grounding timed out, a fresh Open Food Facts lookup started for the rows left without
  facts, and unknown servings still ran an estimate with lookups before clearing it. Nutrition after grounding
  uses the local table only, a failed grounding makes no request, and unknown servings clear nutrition at once
  (point 2).

Final check: approval and library storage recalculated outside the preview's local-only guard, so a
cached Open Food Facts entry for an unweighed row changed 279 kcal to 354 on a rename-only approval.
Now one rule everywhere: a recipe with any grounded row costs its other rows from the local table
only (preview, approval, `compute_nutrition` on save and edits), and approval with unknown servings
returns before any costing. Grounding itself still runs with unknown servings: its facts give the
whole-recipe total.
