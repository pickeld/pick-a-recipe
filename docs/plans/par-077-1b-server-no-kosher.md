# PAR-077 1b: the server drops kosher

## Goal

"Drop any kosher mentions, this is not just a Jewish app." PR 1a removed kosher
from the web app. This PR, stacked on 1a, removes it from the server: the
category module, its columns, payload fields, the filter, the route and the
event kosher check.

## Files

- Deleted: `kitchen/kosher.py`, `tests/test_kosher.py`.
- `kitchen/recipes.py`: no classification on save or read, no `kosher` in recipe
  and list payloads, no `kosher_value` filter, no `set_kosher`.
- `kitchen/recipes_api.py`: `?kosher=` is no longer read (ignored); the
  `PUT /recipes/<id>/kosher` route is gone (404/405).
- `kitchen/smart.py`: `kosher` leaves `DEFAULTS`; `REMOVED_KEYS` lets
  `validate_filter` accept and drop it.
- `kitchen/mealplan.py`: no `kosher` field on entries.
- `kitchen/events.py`: no `kosher_check`, no per-dish `kosher`, no preset `expect`.
  Presets, courses and notes stay.
- `kitchen/db.py`: migration 4 and `REMOVED_COLUMNS`; the two columns leave `ADDED_COLUMNS`.
- `kitchen/foods.py`, `kitchen/souschef.py`: comments only. `foods.MEAT/DAIRY/...` stay (diet filters).
- `nutrition.py` keeps the ingredient alias "kosher salt".

## Decisions

- A submitted filter with a `kosher` key (old cached PWAs) is accepted and the key dropped; other unknown keys are still refused.
- Migration 4 deletes the `kosher_rules` meta row. The columns are dropped by a
  conditional step after `_add_missing_columns`, see below.
- The e2e legacy mocks (`e2e/events/shared.ts`) stay: they prove the page ignores fields from old servers and caches.
- Mobile impact: none of the touched files are on AGENTS.md's list; no effect on either app (the apps wrap the web, and the web already ignores these fields). `contracts/` is unchanged.

## Tests

- `tests/test_kitchen.py`: migration 4 on a database with the columns and a `kosher_rules` row (other data kept); a fresh database has no columns.
- `tests/test_events.py`: no `kosher`, `kosher_check`, `expect` in event payloads; recipe and list payloads have no `kosher`; `?kosher=` ignored; `PUT .../kosher` is 404/405. Migration tests now follow `len(MIGRATIONS)`.
- `tests/test_smart_collections.py`: submitted `kosher` key dropped; stored rule still lists everything.

## Changes from the plan

- The brief asked for `ALTER TABLE ... DROP COLUMN` inside the numbered migration. A migration is a plain SQL script that runs before `_add_missing_columns`, and a fresh database never has the columns, so the DROP would fail there. Migration 4 only deletes the meta row; `_drop_removed_columns` (driven by `REMOVED_COLUMNS`, run after `_add_missing_columns` on every boot) drops the columns when present. SQLite here is 3.54.1; the Dockerfile uses `python:3.11-slim`, whose SQLite is above 3.35. No index or view references the columns.

After review:
- `_drop_removed_columns` runs in one `BEGIN IMMEDIATE` transaction: a second process booting at
  the same time waits instead of dropping the same column, and a drop that SQLite refuses (an index,
  trigger or view on the column, or SQLite older than 3.35) rolls back both drops and stops the boot
  with a message naming the fix. Tests: four processes booting together, and an index on a retired
  column.
- Not changed: two processes applying the same numbered migration at once can still collide on
  `kitchen_schema_version`. That race predates this PR (migrations 1-3 have it too), and the server
  runs as one process (`python ui/app.py`).
- The legacy smart-collection test seeds the old JSON directly instead of going through
  `create_collection`, which now strips the key.
