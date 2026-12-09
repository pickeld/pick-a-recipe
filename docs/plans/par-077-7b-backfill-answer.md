# PAR-077 step 7b: library backfill, the model step (`answer` and `run`)

Stacked on 7a (`par-077-7a-backfill-core`: export, validated import, dry run, resume). 7a never calls a model. This
adds the two ways to get the answers file or the answers themselves.

## Why `answer`

The owner runs the backfill once, with a GitHub Copilot account exposed through CLIProxyAPI as an OpenAI-compatible
endpoint (`http://cli-proxy-api:8317/v1`, model `copilot/fusion-standard`). Production cannot use that provider, so the
model step runs on another machine against the export file and produces the answers file that `import` validates.
Production never calls the model.

## Approach

`kitchen/backfill_model.py`, one function, `model_answer(session, recipe, ...)`, over a recipe as `export_recipe`
writes it. Both modes call it, so they share the prompts, schemas and tool loop of the import pipeline:

1. Servings and keywords: `get_backfill_prompt` (the extraction's tag rules) with `BackfillAnswer`, given the
   exported `existing_tags`. Skipped when the recipe has both.
2. Grounding: `ground_ingredients` (`convert_to_grams` and `lookup_food_nutrition` bound to row indexes, local food
   table, then Open Food Facts within its request budget), then its structured `IngredientFacts` call.
3. Spelling, only when asked: `get_spelling_prompt`, answer `{name, foods: [{index, text}]}`, written to the file as
   `spelling: {name?, foods?: {index: text}}`, the shape `import` already reads. `import` reports it as a suggestion
   only (7a has no flag that applies it); `answer` never applies anything.

Structured calls pass `max_tokens=8000` (a reasoning model spends most of it before the JSON starts). An empty
`content` is a malformed answer: sent back once with a generic note (never what it said), then the recipe fails.
`ground_ingredients` gets keyword options (`max_tokens`, `tools_seconds`, `total_seconds`); imports keep the defaults
(no `max_tokens`, 60 s and 90 s), `answer` gives 300 s and 900 s because no one waits.

| Command | Where it runs |
| --- | --- |
| `answer EXPORT --out FILE --base-url URL --model M [--api-key-env CLIPROXY_API_KEY] [--limit N] [--ids ...] [--resume] [--spelling] [--max-failures N]` | any machine; no kitchen database |
| `run [--provider ID]` | the server, with its configured provider |

`answer` builds `AiProvider(api_type=openai-compatible, base_url, api_key from the variable, model)` and an
`AiSession`. The file is rewritten whole, atomically and with mode 0600, after every recipe (crash-safe: it is always
the last complete file). A file that exists is not overwritten without `--resume`, which skips the recipes in it. A
recipe that fails (an error, two malformed answers, or a failed grounding pass) is not written, so `--resume` retries
it; after `--max-failures` in a row (default 5) the run stops with exit 1. Per recipe it prints `ok` or `failed`
with the recipe id, servings, keyword count, facts stored out of the rows given and the sources of the facts. A failure
prints the exception type only. The key is never printed or logged (`AiSession` logs the provider without it).

The file's lookup values do not matter: `import` re-does every lookup on the server.

## Privacy

The answers file holds recipe-derived data and is private (0600); keep it out of git and delete it after the import.
The key stays in the environment.

## Parity

Server-only, a command line tool: no `contracts/**`, bridge, `parity.yaml`, app-facing route or user-visible
string changes. Both apps are unaffected.

## Tests

`tests/test_backfill_answer.py` runs the real `AiSession` and tool loop over a fake OpenAI-compatible client: the file
`import` accepts (dry run, then stored: tags, servings, table and estimate facts), provider and `max_tokens`, resume
and no overwrite, empty content retried once (and failing the recipe when empty twice), the key absent from output and
logs, spelling only with the flag and only suggested, stop after consecutive failures, `run` through the same
function. `ai-inventory.yaml` lists the spelling prompt and the new user of the backfill prompt.

## Changes from the plan

Review of the first version (PAR-077 7b blockers and fixes):

- **Provider error text stays out of logs.** `llm_resilience.describe_error` keeps the type name and HTTP status;
  the retry, fallback, model-unavailable and persist-failure paths log that, and the `DeadlineExceeded`,
  `_TransientExhausted` and `ModelUnavailableError` messages (`Last error:`) carry it instead of `str(exc)`. The
  same helper covers `ai_providers`' persist warning. Tests use a dummy credential in a fake 429 and 404.
- **A failed grounding pass is not "no facts".** `ingredient_grounding.try_ground_ingredients` returns `None` when the
  structured call failed (provider error, deadline, off the schema twice), `0` for a valid answer without facts;
  `ground_ingredients` keeps its old contract on top of it (`or 0`). `model_answer` raises `GroundingFailed` on `None`,
  so `run` marks the recipe failed (no `backfill_version`) and `answer` writes nothing for it; the old "no ingredient
  was grounded" guard is gone, since a valid empty answer is allowed. Both commands exit 1 when any recipe failed
  (`run` through 7a's `main`; `answer` also when stopped) and `answer` prints the answers path only when a file exists.
- **Answers carry the manifest.** `answer` copies each recipe's `manifest` from the export into its entry; `run`
  attaches the manifest of the snapshot the model saw. The file is `{format: par-backfill-answers/1, header, answers}`;
  `import` reads that or a plain `{recipe_id: answer}` map.
- **Resume checks identity.** `header` holds a digest of the export's manifests, the identity of the prompts and
  schemas (`model_identity`: the servings, grounding with and without tools, and spelling prompts, the three
  schemas, `BACKFILL_VERSION`) and the version. `--resume` rejects another export, other prompts, or a file without a
  header (exit 2, no request made). Exported row indexes are validated (integers, unique, below 500, at most 500
  rows, valid manifest) before `_grounding_recipe` allocates by them.
- **One deadline per recipe.** `model_answer` takes one absolute deadline (`total_seconds` from its start). The
  servings call, the tool turns, the grounding call and the spelling call all use it (grounding clamps its own tool and
  total limits to it with the new `deadline` argument); a stage that would start after it raises `DeadlineExceeded`.
- **Private writes.** The answers file goes through 7a's `write_private_json` (exclusive 0600 temp file, atomic
  replace, cleanup on failure) instead of a fixed `.tmp` name.

Second review (PAR-077 7b hardening):

- **Sanitized errors chain nothing.** `_call_with_transient_retry` records `describe_error` of a transient error
  inside its `except` block and raises `DeadlineExceeded` and `_TransientExhausted` after it, `from None`, so neither
  has a `__cause__` or `__context__` holding the provider's body (a 429 near the deadline used to print it in the
  traceback). `call_with_model_fallback` keeps only the description of the last failure and raises
  `ModelUnavailableError` `from None`. Tests check `traceback.format_exception` of every sanitized error for a dummy
  credential, including the tool loop's own transient retry.
- **A partial grounding pass is retryable in the backfill.** `try_ground_ingredients(strict=True)`, used only by
  `model_answer`, returns `None` when the tool session raised (a provider error or timeout) or ended at its deadline
  (a call refused with `out of time`, or the tool time used up), not only when the structured call failed. `answer`
  writes no entry and exits 1; `run` reports 7a's `retry` status (no `backfill_version`, counted toward
  `--max-failures`, exit 1) for `GroundingFailed` and `DeadlineExceeded`. Interactive imports keep the best-effort
  behaviour: without `strict` the structured call still runs on whatever the tools returned.
- **Lookup targets are validated before they are sent.** `ToolRun.call` applies the file path's rule to every tool
  lookup, in the backfill and in interactive grounding and the yield step: a row the table knows is looked up only as
  its canonical food; any other name must be plain words (`chef_tools.plain_food_name`, moved from `kitchen.backfill`:
  1-60 characters, letters with their marks, spaces, hyphens, apostrophes), or the call answers an error and nothing
  leaves the server. A model that copied a recipe note into the argument gets that error and can retry with a plain
  name. `_ToolLog` logs the tool name, the argument count and whether it failed, never the arguments.
- Tests block every socket and fake Open Food Facts at `url_safety.safe_get`, recording the queries that would leave.

Open: a lookup the tool loop could not make (spent Open Food Facts budget) is still answered as a miss inside the
loop, and the model estimates; `import` re-does the lookup on the server, waiting for the budget. Making it retryable in
`answer` would fail every recipe with more unknown foods than one minute's budget.

Third review, fixed in the coordinating thread:
- `model_answer` re-raises any provider error as `ModelStepFailed` (a retryable `GroundingFailed`)
  carrying only type and HTTP status, unchained; `answer` prints that type and status.
- A Responses tool turn with status failed/incomplete/cancelled raises `ToolTurnFailed`, so strict
  grounding retries instead of treating it as finished.
- Logs carry no lookup query (Open Food Facts lines) and no unrecognised tool name.
- Accepted residual risk: for a row the local table doesn't know, the model may send any plain-words
  name (1-60 letters) to Open Food Facts search; that is the point of the lookup. The query is not logged.
