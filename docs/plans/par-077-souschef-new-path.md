# PAR-077: Sous Chef recipes go through the new path

Stacked on 4a2b2 (grounding wiring, PR #422). Owner decision: "Sous Chef should go through the new path."

## Decision: grounding runs at save time (b)

`POST /souschef/save-draft` grounds the final, user-edited draft (`souschef.ground_draft`), then stores it with
`trusted_facts=True`. `invent` itself only asks for `servings` and `keywords` and validates them.

Why not (a), a server-held draft at invent time: it needs a token, a cache, expiry and a re-attach step
(`carry_facts` over an edited draft), and a stale or missing cache would still need (b) as the fallback. (b) is one
path: whatever the user edited is what is weighed, so an edited line cannot keep old facts and nothing from the
browser is trusted. The cost is a few seconds on save (bounded by the grounding's own 90 s deadline), hinted in the
editor's description.

## What changed

- `invent`: sends `existing_tags` (the library's tags, as extraction does; the privacy page already discloses tag
  names to the AI provider), the prompt tells the model to reuse them, and `keywords` go through
  `chef.canonical_tags`. `servings` was already validated by `postprocess_recipe`.
- `chef.ground_recipe(recipe, session)`: the body of `Chef._ground_ingredients`, now shared (no duplicated logic).
- `souschef.ground_draft`: drops any `facts` and `nutrition` the browser sent, canonicalizes tags, grounds with an
  `AiSession` and costs through `set_schema_nutrition`. Without a provider, or when grounding fails or times out,
  the draft is saved without facts, costed from the local table only (no Open Food Facts request). Unknown
  servings: no per-serving nutrition.
- `save_draft` runs under `_one_at_a_time` (grounding is AI work).
- `souschef.draftHint` (en, he) says saving takes a moment.

## Parity

Server-side plus one existing string. Both apps show the web route in a WebView; no `contracts/**`, bridge or
`parity.yaml` change, so no `mobile-impact` trigger. Neither app needs source changes.

## Tests

`tests/test_souschef_grounding.py`: saved draft has stored facts, nutrition from them, canonical tags and the
model's servings; browser facts and nutrition ignored; edited line re-weighed; grounding failure and no provider
save without facts; unknown servings have no per-serving nutrition; `invent` sends `existing_tags` and
canonicalizes keywords.
