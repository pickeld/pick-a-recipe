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

- Route `/library/:recipeId` and sub-routes except `/cook` put the bubble in recipe mode (header chip, starters,
  proposal cards with Apply). One conversation per recipe while the bubble is mounted.
- Apply sends the whole ingredient list through `PATCH /recipes/<id>` (server validates as for any edit; nutrition
  and step links recompute) and shows an Undo toast that PATCHes the previous list back.
- The chat sends no `servings`/`units`, so a proposed amount is in the stored amounts and applies as written.

## Parity

Web route behaviour only, inside the WebView. No native, bridge, contract or `parity.yaml` change: no route is
added. The bubble already mounts in app mode; the e2e spec covers a recipe page in app mode.

## Assumptions to review

- A swap applies to this recipe with Undo, not to a copy.
- Replies and proposals are in stored amounts even when the page shows scaled or converted amounts.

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
  links the swap replaced. A recipe slug or id both work.
- A 503 from Sous Chef carries `code`: `ai_not_configured` (no provider; retrying won't help) or `ai_failed`
  (anything else; try again). The web shows the existing "needs an AI provider" message only for the first.
- The shared rate-limit test alternates chat and ask-step calls.

The second review found the following; the stack changed again.

- A private call's provider error no longer travels in an exception either. `call_with_model_fallback` raises a
  `RedactedProviderError` (type and HTTP status) in place of a refused request, and keeps only the text of the
  last error, so `ModelUnavailableError` holds no provider exception in its frames. `_ask` raises its
  `SousChefUnavailable` with no cause or context. A test checks logs, the response, and `str`, `repr`,
  `traceback.format_exception` and the frames of everything raised to the endpoint, for 400, 404 and 503.
- Chat ingredients carry their `section` (when not empty), so the model can tell identical rows in different parts
  of a recipe apart.
- A proposal's `source` also carries `optional` and `scalable`, so the swap endpoint can compare the whole row.
