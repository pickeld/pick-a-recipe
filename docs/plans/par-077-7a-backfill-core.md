# PAR-077 step 7a: library backfill core (server job, CLI only)

Stacked on 4a2b2 (`par-077-4a2b2-grounding-wiring`, #422). The library has recipes saved before PAR-077: no tags,
often no servings, nutrition from the local table only. This job brings them up to the new path without fetching a
video again.

## Approach

`kitchen/backfill.py`, run in the container as `python -m kitchen.backfill`. Two modes over one validation path. The model step is 7b (`answer`, `run`),
stacked on this:

| Mode | Where the answers come from |
| --- | --- |
| `export --out FILE` | none: writes, per recipe, what the model would get (name, description, ingredient rows with their index, steps, current servings and tags, the library's `existing_tags`), plus the JSON schemas of the answers (`BackfillAnswer` for servings and keywords, `IngredientFacts` from grounding) and the two prompts |
| `import FILE` | an admin's file `{recipe_id: {servings, keywords, facts: [IngredientFact...], spelling?}}`, made elsewhere with the same schemas and tools |

Flags: `--dry-run` (compute and report, write nothing), `--limit`, `--ids`, `--force` (redo recipes already done),
`--max-failures N` (default 5 in a row), `--report FILE`, `--apply-spelling`.

### Validation of a file (admin input, never trusted beyond a model's answer)

- Servings: `valid_servings` (integer 1 to 50). Tags: `canonical_tags` against the live library tags.
- Facts: `clean_facts` / `check_fact`, per entry. For `table` and `open_food_facts` the SERVER looks up the food
  of that row (`ToolRun` with the row's food: the local table, then Open Food Facts within its budget, waiting up
  to 90 s for the request budget instead of skipping) and takes the figures from its own lookup
  (`ingredient_grounding._with_lookup_values`); the file's numbers are never read, and the entry is dropped when
  the lookup finds nothing for that source. `estimate` keeps the file's numbers once `check_fact` accepts them.
- An index not given to the model, a repeated index, a non-object entry: dropped and reported.
- Facts are written straight from the validated dict (`fact_columns`); they are re-checked on every read
  (`facts_from_row`).

### Never overwritten

Servings only when the recipe has none; tags only when it has none; a row that already has facts keeps them; manual
nutrition is untouched (`_write_nutrition` keeps it); notes, ratings, collections, description and steps are never
written. Nutrition is recomputed only when servings, facts or an applied food spelling changed, and a failed
estimate leaves the stored one alone. `updated_at` is never changed by the job.

Spelling fixes (`spelling: {name?, foods?: {index: text}}`) are reported as suggestions. With `--apply-spelling`
they are applied only to a recipe the user never edited (`updated_at == created_at`), and only when the new text
is close to the old one (similarity 0.7), so a rewrite is not taken for a fix.

### Idempotence, resume, failure

`recipes.backfill_version` (nullable column, `ADDED_COLUMNS`) is set when a recipe was processed under
`BACKFILL_VERSION`; selection skips those, so a stopped run resumes by running the same command, and a second
import changes nothing. A recipe without an answer in the file stays unmarked. One transaction per recipe. After
`--max-failures` failures in a row the run stops and exits 1.

### Report

Per recipe: status (`applied`, `dry_run`, `already_done`, `no_answer`, `failed`), changed fields, servings before
and after, tags added, facts stored, kcal per serving and coverage before and after, dropped entries with the
reason, spelling applied and suggested.

## Privacy

The export and the report contain recipe text (names, ingredients, steps). They are written with mode 0600. Keep
them out of git and out of chat; delete them after the run. Nothing leaves the server in `import`, except Open Food
Facts lookups of generic English food names, as in grounding.

## Not in this PR

`answer` (the model step on another machine) and `run` (the configured provider): 7b.

The admin HTTP upload and download route pair (optional in the brief). The CLI covers the one-time run.

## Parity

Server-only: no `contracts/**`, bridge, `parity.yaml`, app-facing route or user-visible string changes. Both apps
are unaffected.

## Tests

`tests/test_backfill.py`: the export has every input and the two schemas; a valid file stores facts and recomputes
nutrition; the table's figures replace the file's; Open Food Facts figures come from the server's lookup and an
entry whose lookup fails is dropped; bad entries are dropped and reported while good ones apply; servings, tags,
manual nutrition and edited text are kept; spelling needs the flag and an unedited recipe; a dry run writes nothing;
a second import skips; stop after consecutive failures, reset by a success; the CLI. `ai-inventory.yaml` lists the new prompt.
