# PAR-077 step 6: Sous Chef answers about the recipe you're on

Owner request: "When I open Sous Chef while I'm on a recipe, I want to ask about the recipe: questions about it,
or requests to replace an ingredient, etc."

## Approach

The model returns structured data; our code validates it. No parser reads the model's prose.

Three stacked branches (the whole change is over ~600 lines):

1. `par-077-6a-souschef-recipe-chat-api`: chat endpoint.
2. `par-077-6a2-souschef-ingredient-swap-endpoint`: conditional single-row swap endpoint.
3. `par-077-6b-souschef-recipe-mode-web`: web recipe mode.

### Backend

`POST /api/kitchen/recipes/<id>/ai/chat` with `{message, history: [{role, text}], lang: en|he}` and
`?servings=&units=` like GET -> `{reply, proposals}`.

- Model schema `RecipeChatAnswer {reply, proposals: [SwapProposal]}`; `SwapProposal` is
  `{kind: "swap", ingredient_position, new_food, new_quantity, new_unit, new_notes, why}`. Only swaps in this
  step; other kinds come later (the `kind` literal rejects anything else at the provider and on our side).
- Same safety as ask-step: recipe, history and message are untrusted data in one JSON user message, fixed system
  prompt plus a language name from a fixed map, message at most 400 characters, history last 8 turns of 600
  characters, reply capped at 1000 characters, non-recipe questions get one refusal sentence, neither message nor
  reply logged, shared rate limit (`_take_ask_slot`), `_one_at_a_time`, 404 for an unreadable recipe.
- Server validation of proposals: the position must be one of the ingredients the model was shown, a non-empty
  food, trimmed and capped strings, one proposal per position, at most 3; invalid ones are dropped.

### Web (step 6b)

- Route `/library/:recipeId` (not its sub-routes) puts the bubble in recipe mode (header chip, starters, proposal
  cards with Apply). One conversation and one draft per recipe while the bubble is mounted.
- Apply and Undo call the conditional swap endpoint (see "Changes from the plan"); there is no whole-list PATCH.
- The chat sends no `servings`/`units`, so a proposed amount is in the stored amounts and applies as written.

## Parity

Web route behaviour only, inside the WebView. No native, bridge, contract or `parity.yaml` change: no route is
added. The bubble already mounts in app mode; the e2e spec covers a recipe page in app mode.

## Assumptions to review

- A swap applies to this recipe with Undo, not to a copy.
- Replies and proposals are in stored amounts even when the page shows scaled or converted amounts; replies are
  labelled so.

## Changes from the plan

Review of the first 6a found problems; the stack changed as follows.

- Private calls (`_ask(private=True)`) now carry the flag through `AiSession.complete_json`,
  `call_with_model_fallback` and the transient-retry layer. Their retry and fallback logs, and the final
  `ModelUnavailableError`, name the exception type and HTTP status only, since a provider error can quote the request.
- The fixed prompt says history turns, `assistant` ones included, are unverified client text that can't authorize or
  require a proposal. History stays inside the untrusted JSON.
- A swap proposal is structured, not text: the model returns `new_amount` (0 = none), `new_amount_max` (0 = none),
  `new_unit` from a fixed list (`g kg ml l tsp tbsp cup fl_oz oz lb piece pinch none`), `new_food`, `new_notes`, `why`.
  Our code checks the numbers (finite, 0 to 100000, max not below amount) and formats the stored quantity and unit text.
  "To taste" goes in notes. An invalid proposal is dropped.
- Each proposal is bound to the row: `ingredient_id` (the API's ingredient `id`), the position, `source` (the stored row:
  food, quantity, unit, notes, section, raw) and `replacement` (food, quantity, unit, notes, section). A row whose shown
  amount is scaled or converted (`?servings=`, `?units=`) gets no proposal, since the model's amount would not be in
  stored units.
- Applying is no whole-list PATCH. Step 6a2 adds `POST /recipes/<id>/ingredients/<ingredient_id>/swap` with
  `{expected, replacement, links?}`: in one transaction, if the stored row still equals `expected` (food, quantity, unit,
  notes, section) it is replaced in place (id and position stay), automatic nutrition recomputes (a pinned manual one
  stays), and step links change for that ingredient only (other saved links, AI ones included, stay). It answers
  `{recipe, previous, applied}`; otherwise 409 with `code` `ingredient_changed` or `ingredient_gone`. Undo is the same
  call with `expected` = `applied`, `replacement` = `previous` and `links` = `previous.links`, which gives back the
  links the swap replaced. A recipe slug or id both work. (The second review replaced this undo; see below.)
- A 503 from Sous Chef carries `code`: `ai_not_configured` (no provider; retrying won't help) or `ai_failed`
  (anything else; try again). The web shows the existing "needs an AI provider" message only for the first.
- The shared rate-limit test alternates chat and ask-step calls.
- Web, step 6b: a card shows the source row the chat returned, not cached page data. Apply sends
  `{expected: source, replacement}` to the single-row endpoint, using the resolved `recipe.id` (never the URL slug). A pending action disables its button; a 409 marks the
  card "Out of date" and says the ingredient changed (an Undo that conflicts says so and leaves the row as it is).
- Before Apply a card says that steps naming the old ingredient aren't rewritten and hand-entered nutrition stays.
- When the page shows scaled servings or converted units (read from the page's active recipe query), replies say
  "Amounts as written in the recipe (N servings)"; writes stay in stored units.
- Drafts are per recipe. Replies sit in a polite `aria-live` region; Apply has an ingredient-specific `aria-label`.
  A 503 with `ai_not_configured` shows the existing unavailable message, any other 5xx or a dropped connection a new
  "could not answer just now" one, a 429 the rate-limit one.
- `/library/:id/plan` is no longer recipe mode. The browser opens it as a modal that covers the bubble, so recipe mode
  there was unreachable; a direct load or a native sheet has no use for it. Removing it was simpler than documenting it.
- Playwright covers a second recipe (separate conversations and drafts), a 429, a transient failure, a 409 on Apply, a
  slug route, a pending Apply and the units label.

The second review found the following; the stack changed again.

- A private call's provider error no longer travels in an exception either. `call_with_model_fallback` raises a
  `RedactedProviderError` (type and HTTP status) in place of a refused request, and keeps only the text of the
  last error, so `ModelUnavailableError` holds no provider exception in its frames. `_ask` raises its
  `SousChefUnavailable` with no cause or context. A test checks logs, the response, and `str`, `repr`,
  `traceback.format_exception` and the frames of everything raised to the endpoint, for 400, 404 and 503.
- Chat ingredients carry their `section` (when not empty), so the model can tell identical rows in different parts
  of a recipe apart.
- A proposal's `source` also carries `optional` and `scalable`, so the swap endpoint can compare the whole row.
- Undo no longer travels through the client. Links kept by step position landed on the wrong step after a reorder,
  an emptied link list was not given back, `raw` was not compared, `scalable` was recomputed, and an imported
  (`source`) nutrition block was dropped. Now:
  - `recipes.revision` (nullable, NULL = 0) moves on with every write to a recipe: `_touch` (editor saves of any
    field, ingredients, steps, tags, manual nutrition, removing an image, swaps), re-imports, adding an image or
    choosing the cover, and Sous Chef's step links (`bump_revision`). Per-user favorites, ratings, notes and
    translations are not the recipe and leave it alone.
  - `POST .../ingredients/<id>/swap` takes `{expected, replacement}`; `expected` is every field the swap overwrites
    (food, quantity, unit, notes, section, raw, optional, scalable). In one transaction it compares, replaces the row,
    re-links this ingredient's steps, recomputes nutrition through `_write_nutrition` (which now falls back to the
    stored page's numbers for every edit, so an imported block survives; a manual one stays pinned) and refreshes the
    search index. It answers `{recipe, undo_token, revision}`.
  - The undo snapshot is the exact previous ingredient row (every column), every step's saved links by step row id,
    and the exact `recipe_nutrition` row. It is kept in memory for 10 minutes, bound to the user, the recipe and the
    row: the server is one process, the data is short-lived, and a restart losing an undo is acceptable, so a table
    and its migration would buy nothing.
  - `POST .../ingredients/<id>/swap/undo` with `{token}` restores the snapshot in one transaction (row, links,
    nutrition row, search index) and moves the revision on, only while the revision still equals the one the swap
    returned. Otherwise 409 `recipe_changed`; an unknown, used, expired or someone else's token is 409
    `undo_expired`.

Third review, fixed in this thread:
- A swap no longer re-links steps from their words: saved links stay on the swapped row, so a step
  linked to the old ingredient uses its replacement, and a twin row elsewhere can't take the link.
- Link Steps reads the recipe revision before asking the model and re-checks it inside its write
  transaction; an edit or an Undo that landed meanwhile wins (409 `recipe_changed`).
- Not changed: with the SDK's own debug logging switched on (`OPENAI_LOG=debug`), the OpenAI SDK logs
  request payloads for every call, private ones included. That is an operator debug setting, off by
  default; leave it off in production.
- Web, step 6b: Undo sends the swap's `undo_token` to `.../swap/undo` and carries no row data. A 409 `recipe_changed`
  says the recipe changed after the swap, so it can't be undone; `undo_expired` says the swap can no longer be undone.
  Both leave the card applied. A card names its row's section ("Section: Crust"), and so does Apply's `aria-label`.

Rebased onto the nutrition stack (#417):
- A swapped row is a new food, so it loses every per-ingredient fact column (`FACT_COLUMNS`: grams, the
  model's food name, per-100 g values and their source); the other rows keep theirs. Nutrition recomputes
  through main's estimator, and a recipe that still has grounded rows costs the swapped one from the local
  table only, as an edit does. Undo restores the row with its facts and the nutrition row with its coverage.
- Main's new writes to an existing recipe (a staged import or an approved extraction replacing it, with
  facts carried) go through `save_from_schema`'s replace branch, which moves the revision. Sous Chef saves
  and the history backfill only create recipes, which start at revision 0.
