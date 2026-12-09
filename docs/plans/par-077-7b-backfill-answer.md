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
   (or applies it only with its own `--apply-spelling`); `answer` never applies anything.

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
recipe that fails (an error, two malformed answers, or no ingredient grounded) is not written, so `--resume` retries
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
