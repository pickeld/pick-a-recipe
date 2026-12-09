# PAR-077 step 4a2b1: the grounding call, its tools and the provenance of looked-up values (backend only)

Stacked on 4a2a (`par-077-4a2a-provider-limits`: deadlines and request budgets), on 4a1b2 and 4a1b1 (library
edits, storage, API) and 4a1a (validation, arithmetic). This step adds `ingredient_grounding.ground_ingredients`
and the index-bound tools; nothing calls it yet. The next branch, 4a2b2 (`par-077-4a2b2-grounding-wiring`),
wires it into the chef, the photo and PDF imports and the approval.

## Approach

The model returns the data structured and in our format; our code only validates it (4a1a) and does
arithmetic. The model is exact because it has tools. No text parser, and no matching of ingredient text.

1. Grounding (`ingredient_grounding.py`): one tool session per recipe, then one structured call
   (`IngredientFacts`). The prompt says: weigh every ingredient, never change the recipe text, call the tools
   for measured amounts and one lookup per food, give a typical weight for pieces and packs, estimate per 100 g
   when the tools find nothing, weigh a range at its top, `unit: none` means no unit was written even if an
   amount was, a pinch is at most 5 g, and a looked-up claim names the food its lookup was for.
2. Tools bound to the prompted row. `chef_tools.GROUNDING_TOOLS` are `convert_to_grams` and
   `lookup_food_nutrition` with a required integer `index` (the lookup drops its free-text `ingredient`); the
   yield step's `CHEF_TOOLS` are unchanged. `ToolRun(foods=...)` holds each prompted index with its row's food,
   refuses an index that was not prompted, and keeps every successful lookup under its index and source with the
   food it was for (the name looked up and the table food it matched) and its per-100 g (`ToolRun.found`).
   When the row's food resolves in the local table (`nutrition.match_food`), a lookup for that index must
   resolve to the same table food, else it gets an error result naming it; when it does not resolve (a
   misspelled Hebrew word, an unknown food), the model's generic English name is looked up, since naming the
   food is the model's job.
3. Values from the lookup, not the model. For `nutrition_source` `table` or `open_food_facts` the model names the
   source and sends zeros; our code takes `per_100g` from that index's successful lookup of that source, for the
   food the entry names (`food_en` equal to the name looked up or its matched table food, case and spacing
   ignored), translated from the tool's Schema.org keys. No such lookup, or two that disagree: the entry is
   dropped and the ingredient falls back to the local table. Only `estimate` entries carry the model's per-100 g
   figures, checked by the validator.
4. Limits (4a2a does the I/O side). Tool calls and lookups stop at 60 s (`TOOLS_SECONDS`), every request at
   90 s (`TOTAL_SECONDS`), and a structured answer after that is a failed grounding. One lookup per ingredient up
   to 25 (`MAX_GROUNDED`), calls = lookups + ingredients, 6 tool turns.
5. Retries. Only an answer off the schema (or not JSON) is sent back, once. The note names schema field paths
   and fixed words only (`facts[3].grams: wrong type`, `facts[1]: not in the schema`): each name is checked
   against the fields of its own level and a path stops at the first one that is not there, so nothing the
   model wrote reaches it, not even a key named like a field elsewhere (`kcal` on a fact). A provider error or
   the deadline is not retried here.

## Privacy

The grounding call sends the ingredient lines the extraction produced, plus tool results, to the AI provider
the admin chose: the same data class as the yield step, and covered by `ui/privacy_page.py`. Open Food Facts
receives the model's generic English food names, which the page already calls "ingredient names (not your
account)". No change to `ui/privacy_page.py`, `docs/store/privacy-policy.md` or any user-visible string.

## Parity

Server-only. No `contracts/**`, bridge, `parity.yaml` or app-facing route changes, so no `mobile-impact`
trigger. Both apps are unaffected.

## Tests

`tests/test_ingredient_grounding.py`, with one scripted session that runs the model's tool calls through the
real handlers: index-bound tools, the lookup's figures over the model's (364 against a claimed 100), claims
without their own row's lookup (another row's, another source, a failed one, none), a cheese lookup refused for
the flour row and another name for flour accepted, the model's name for a row the table does not know, a claim
naming another food than the one looked up, two lookups for one row keeping their own foods, two disagreeing
lookups of the same food, a long line bound by index, unprompted indexes refused, the session sizes and
deadlines, the lookup cap, the retry note (schema paths only, no path the schema lacks), provider errors and
the deadline not retried, and a real `AiSession` answering at 140 s of 90.

## Changes from the plan

Review findings that changed this step since the first draft (`par-077-4a2-ingredient-grounding`), and the
split:

- Split for size: the deadline plumbing is 4a2a, and the wiring (chef, imports, approval, README, inventory)
  is 4a2b2.
- Lookup provenance: the claim check matched ingredient text, so it accepted 100 kcal per 100 g after the flour
  lookup returned 364, accepted a cheese lookup for the row `200 g flour`, and rejected a correct lookup whose
  ingredient text the adapter had cut at 120 characters. Tool calls are bound to the row by index and a looked-up
  source takes the lookup's figures (points 2 and 3).
- The retry note echoed an extra property's name from the model's answer; it is built from schema field paths
  (point 5).
- Tool results used other keys than the answer schema, and the model was asked to copy them; the model no
  longer copies figures at all.
- Third review: the lookup trusted the model's food for any valid index, so `lookup(0, "cheese")` backed row
  0's flour claim (402 kcal instead of 364). A row the table knows can only be looked up as that food, and a
  claim must name the food its lookup was for (points 2 and 3).
- Third review: the retry note's global field-name allowlist let model keys produce paths that do not exist
  (`facts[0].kcal`). Each segment is checked against its own level (point 5).
