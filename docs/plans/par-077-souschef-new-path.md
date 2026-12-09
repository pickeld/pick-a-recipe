# PAR-077: Sous Chef recipes go through the new path

Stacked on 4a2b2 (grounding wiring, PR #422). Owner decision: "Sous Chef should go through the new path."

## Decision: grounding runs at save time (b)

`POST /souschef/save-draft` grounds the final, user-edited draft (`souschef.ground_draft`), then stores it with
`trusted_facts=True`. `invent` itself only asks for `servings` and `keywords` and validates them.

Why not (a), a server-held draft at invent time: it needs a token, a cache, expiry and a re-attach step
(`carry_facts` over an edited draft), and a stale or missing cache would still need (b) as the fallback. (b) is one
path: whatever the user edited is what is weighed, so an edited line cannot keep old facts and nothing from the
browser is trusted. The cost is a few seconds on save (bounded by a 60 s deadline, see below), hinted in the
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

## Changes from the plan

Review findings and the decisions taken. Owner rule: the model returns structured data, our code validates; facts
are server-owned.

- **One shape before grounding.** `ground_draft` reads the draft's ingredients with the library's own
  `normalize_ingredients` (it parses raw-only editor rows and Schema.org `recipeIngredient` strings, no new
  parser) and finishes them with the import's `postprocess_recipe`. Structured rows, raw-only rows and a plain
  string list of one recipe now give the same rows, so the same facts, nutrition and coverage as an import. The
  saved rows are exactly the ones that were grounded.
- **Local-only save.** `souschef.save_draft` grounds first (the model's tools may look foods up), then stores the
  recipe inside `nutrition.local_only()`. Storing recomputes nutrition, so no-provider, failed and timed-out saves
  no longer reach Open Food Facts or its cache.
- **Strict servings.** A draft's `servings` counts only when `valid_servings` accepts it (an int from 1 to 50).
  Any other value (float, string, out of range, bool, null, list) becomes the explicit unknown, 0: no per-serving
  nutrition, and the yield text is never parsed. When the key is absent (the editor drops it when the user retypes
  the yield) the user's own yield text is read as the library always reads user-entered yields: that is user
  input, not model output.
- **Draft allowlist.** Top level: `name`, `description`, `recipeYield`, `servings`, `keywords`, `prepTime`,
  `cookTime`, `totalTime`, `inLanguage`, `datePublished`, `@context`, `@type`, plus the rebuilt ingredient and step
  lists. Ingredient rows: `food`, `quantity`, `unit`, `notes`, `raw`, `section`, `optional`. Steps: `text`,
  `section`. Everything else is dropped: `facts` anywhere, `nutrition`, `tags`, `recipeCategory`, `recipeCuisine`,
  step `start_s`. Tags come only from `keywords` strings (non-strings dropped) through `canonical_tags`. The stored
  `schema_json` and exports carry no browser facts.
- **Save deadline.** `ingredient_grounding.SAVE_LIMITS` (tools 40 s, whole grounding 60 s) next to the import's 60 s
  and 90 s, so a save finishes under Nginx Proxy Manager's 90 s default read timeout with margin to store.
- **Busy and idempotent.** The editor sends an `Idempotency-Key` per draft (the same key while the content is
  unchanged, so a second click after a lost answer replays). The server dedupes through `job_intake` like
  `_intake_begin`: a replay answers the first save's id (`Idempotent-Replayed: true`) with no second recipe, a
  concurrent duplicate answers 409 `Retry-After`, and a failed save frees its key. Keys are scoped to
  `souschef:<username>`: Kitchen has no account id, and a key lives 10 minutes. On 429 (or a busy 409) the editor waits
  `Retry-After` (up to 15 s) and sends once more with the same key; if still busy it shows `souschef.saveBusy`
  (en, he), never the server's English text.

Tests: `tests/test_souschef_grounding.py` (shapes vs import, local-only fallbacks with a pre-filled cache, strict
servings, allowlist, deadline, replay, 429) and `ui/frontend/src/lib/save-draft.test.ts`.

Parent check: save keys were scoped to the username. The kitchen blueprint now gets the app's
account lookup (`kitchen.web.current_account`, wired in `ui/app.py` like `_intake_begin` does), so
a freed username taken by a new account cannot replay an old save.
