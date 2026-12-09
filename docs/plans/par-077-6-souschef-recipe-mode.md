# PAR-077 step 6: Sous Chef answers about the recipe you're on

Owner request: "When I open Sous Chef while I'm on a recipe, I want to ask about the recipe: questions about it,
or requests to replace an ingredient, etc."

## Approach

The model returns structured data; our code validates it. No parser reads the model's prose.

Two stacked branches (the whole change is over ~600 lines):

1. `par-077-6a-souschef-recipe-chat-api`: backend endpoint.
2. `par-077-6b-souschef-recipe-mode-web`: web recipe mode.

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
