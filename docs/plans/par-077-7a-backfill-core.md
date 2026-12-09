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
| `import FILE` | an admin's file `{recipe_id: {servings, keywords, facts: [IngredientFact...], spelling?, manifest}}`, made elsewhere with the same schemas and tools; `manifest` is required, copied unchanged from the export |

Flags: `--dry-run` (compute and report, write nothing), `--limit`, `--ids`, `--force` (redo recipes already done),
`--max-failures N` (default 5 in a row), `--report FILE`.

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

Spelling fixes (`spelling: {name?, foods?: {index: text}}`) are reported as suggestions only (similarity 0.7 to the
old text, so a rewrite is not taken for a fix). Nothing applies them: at this base the schema has no revision or edit
marker, and `updated_at` has second resolution and no history, so "never edited" cannot be proved.

### Idempotence, resume, failure

`recipes.backfill_version` (nullable column, `ADDED_COLUMNS`) is set when a recipe was processed under
`BACKFILL_VERSION`; selection skips those, so a stopped run resumes by running the same command, and a second
import changes nothing. A recipe without an answer in the file stays unmarked. One transaction per recipe. After
`--max-failures` failures in a row the run stops and exits 1.

### Report

Per recipe: status (`applied`, `dry_run`, `already_done`, `no_answer`, `stale`, `retry`, `failed`, `not_found`),
changed fields, servings before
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

## Changes from the plan

Review of the first version (PAR-077 7a blockers):

- **Answers are bound to the recipe.** `export` writes `manifest` per recipe: `{id, updated_at, digest}`, the digest
  a SHA-256 of the name, description, servings, yield, source schema, tags, steps, nutrition source and every
  ingredient row with its id and all columns. The answers file copies it into each answer. `import` reads and does
  its lookups first (the early check skips the lookups of a recipe that is already stale), then opens
  `BEGIN IMMEDIATE`, re-reads the recipe, recomputes the digest and writes only on an exact match; otherwise the
  result is `stale` and nothing is written. An answer without a manifest, or with another recipe's, is stale too.
  `--force` redoes finished recipes but never skips this check. A recipe written by the job changes its own digest,
  so a forced second run needs a new export. A stale result is reported and printed, not counted as a failure.
- **Lookup target.** For `table` / `open_food_facts` the live row decides. A row whose food `nutrition.match_food`
  resolves is looked up by that canonical food and the file's `food_en` is ignored. Any other row may use the file's
  `food_en` only when it is plain words (1-60 characters, letters of any script with their marks, single spaces,
  hyphens, apostrophes; no digits, URLs or other punctuation), checked before any network call; else the entry is
  dropped with a reason.
- **Answer shape and sizes.** An answer must be an object with at least one of `servings`, `keywords`, `facts`,
  `spelling`, with the right container types; otherwise the recipe fails and stays unmarked. Only string keywords reach
  `canonical_tags` (at most 50 considered). Bounds: 10000 recipes per file, 200 fact entries and 200 spelling entries
  per recipe, 50 dropped entries per recipe in the report.
- **Spelling is suggestion-only for every recipe**, and `--apply-spelling` is removed: no revision marker exists.
  A later migration that adds one (for example an `edited_at` set by every user edit path) can bring the flag back.
- **Dry run does not migrate.** `export` and `import --dry-run` open the database read-only
  (`file:...?mode=ro`, `db.connect_readonly`), require it to be migrated already (`db.is_migrated`, reads only) and
  exit 2 otherwise; a missing file is not created. A preview still makes Open Food Facts requests for entries whose
  food the local table does not know (no `--no-network`); it writes nothing locally.
- **Servings fill keeps the source's block.** After servings or facts change, the nutrition writer runs whenever an
  estimate or the source's own nutrition block exists, so an imported block with no servings stays per serving
  (492 kcal) and its total follows the new servings; manual nutrition is kept; with neither, stored nutrition is left.
- **Private files.** `write_private_json`: a new `O_CREAT|O_EXCL|O_NOFOLLOW` 0600 temp file beside the target, fsync,
  `os.replace`, removed on failure. Used for the export and the report.
- The CLI exits 1 when the run stopped or any recipe failed.

Second review (PAR-077 7a hardening):

- **Only the validated lookup leaves the server.** Every nutrition recompute (the preview's estimate and the
  writer after servings or facts change) runs inside `nutrition.local_only()`. A recipe whose row name is no plain
  words (or whose file `food_en` was rejected) no longer sends that name to Open Food Facts when only its servings
  are filled: rows without facts are costed from the local table. The per-row lookup in validation is the only
  path that may send a query.
- **A lookup that could not be made is not a miss.** `chef_tools._lookup` already tells a real miss (`not found`,
  cached) from a spent budget, a network error or a timeout (`budget spent or lookup failed`, not cached); a
  `ToolRun` past its deadline answers `out of time`. After waiting up to 90 s for the budget, a still retryable
  lookup leaves the whole recipe unmarked (`backfill_version` unset), writes nothing for it and reports `retry`;
  a real miss still drops the entry and applies the rest. `retry` counts toward the `--max-failures` streak, so a
  network outage stops the run, and any `retry` makes the CLI exit 1 with a "run the same command again" note.
- Tests block every socket (`connect`, `create_connection`, `getaddrinfo`) and fake Open Food Facts at
  `url_safety.safe_get`, so a query that would leave the server is recorded instead.
