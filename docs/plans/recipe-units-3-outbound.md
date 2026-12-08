# Plan: Recipe units setting (3 PRs), GitHub issue #397

This branch builds PR 3 (uploads and downloads). PR 1 and PR 2 are built on
other branches.

Build the three PRs in parallel from origin/main; merge 1 -> 2 -> 3. Keep the recipe as written in the library, pending approvals, and history. Apply unit choices only when building a display response or an outbound copy. Downloads and uploads use the ACCOUNT setting, not the recipe page's temporary override.

## PR 1: Account setting and display default (~400-500 lines)
- Server: in ui/database.py (~line 160), add `users.recipe_units TEXT NOT NULL DEFAULT 'original'` to new databases and via `_add_column` AFTER the legacy users-table rebuild. Existing accounts default to `original`; restarts and OIDC upserts preserve the choice. PR 1 owns `get_user_recipe_units(username: str | None) -> str` and `set_user_recipe_units(username: str, value: str) -> bool`. The getter returns `original` for a missing account, not for a database error; the setter validates against `SYSTEMS` (kitchen/convert.py) and returns False if the account disappeared.
- API: in ui/app.py (~2654), add `recipe_units` to `api_me` and add authenticated `patch_me()`. `PATCH /api/me` accepts exactly {"recipe_units": "original"|"metric"|"us"} and returns 200 {"recipe_units": ...}. Reject invalid bodies, extra keys and invalid values with 400, unauthenticated requests with 401. Resolve the account from authentication, never the body. Don't call `api_me()` from PATCH: GET consumes one-shot session state.
- Web: add `SessionUser.recipe_units` in ui/frontend/src/types.ts (~353), `api.setRecipeUnits(units: UnitSystem): Promise<{ recipe_units: UnitSystem }>` in ui/frontend/src/lib/api.ts (~334), and a `RecipeUnitsCard` in ui/frontend/src/components/settings (copy NotificationsCard: a personal card saved on change, outside the admin draft). Mount it in both branches of SettingsPage (settings-page.tsx ~251). Save on change, disable while saving, update ['session'] and clear the device override only on success; show a localized failure otherwise. Add `settings.units` to ui/frontend/src/locales/en.ts and he.ts; reuse `recipe.unitSystems`.
- HARD, account switching and offline: move `useUnitPreference()` from RecipePage (recipe-page.tsx ~35) to `hooks/use-unit-preference.ts`; use it from there and from CookModePage (cook-mode-page.tsx ~135). Precedence: this account's device override (including explicit `original`) -> account default -> `original`. Ignore the legacy unscoped `kitchen-units` key (no reliable owner). Use the existing offline scope (ui/frontend/src/hooks/use-offline-scope.ts) for the last confirmed default and device override, not the full session. Don't freeze the default in a state initializer before session data arrives.
- Coverage: `test_recipe_units_migration_preserves_users`, `test_recipe_units_patch_is_self_only_and_validated`; Playwright `account default reaches recipe and cook mode without changing on toggle`, `failed save preserves the previous choice`, `offline reopen keeps the last confirmed units`. Run `python -m pytest tests/test_db_legacy_migration.py tests/test_user_admin.py -q` and, from ui/frontend, `npx playwright test e2e/recipe-units.spec.ts e2e/offline-scope/browser.spec.ts` (create the spec files that don't exist; follow the repo's existing e2e fixtures that stub GET /api/me).

## PR 2: Display temperatures and translations (~350-450 lines)
- PR 2 owns `convert_temperatures(text: str, system: str) -> str` in kitchen/convert.py, plus `convert_recipe_text(data: dict, system: str) -> dict` for the shared recipe/translation response shape. Apply it in `recipes.get_recipe` (kitchen/recipes.py ~911) to description, step text/headings, and ingredient notes/headings. Keep raw lines, quantities, timers, references, and video offsets unchanged. No migration or response shape change.
- HARD, matching and rounding: require both an explicit temperature marker and an identifiable scale: `350°F`, `350 degrees F`, `350 Fahrenheit`, `180 מעלות צלזיוס` qualify; bare `350 F`, `180 מעלות`, and `2 cups flour` do not. Support signed/decimal values and shared-suffix ranges with `-`, `–`, `to`, or `עד`. Round converted endpoints to the nearest 5, ties away from zero: `350–375°F` -> `175–190°C`; `180°C` -> `355°F`. Leave already-target values and explicitly dual-labeled equivalents alone. Preserve surrounding Hebrew and punctuation.
- HARD, translation overlay: in `souschef_api.get_translation` (kitchen/souschef_api.py ~228), accept the same `?units=` and project the stored translation AFTER reading it. Use the same Python converter so there aren't two grammars. In ui/frontend/src/lib/kitchen.ts (~511) and RecipePage's translation block, request and cache by (recipeId, lang, renderedRecipe.units), including during placeholder renders. Leave translation POST/storage unchanged; invalidate language variants and fetch the projection rather than seeding it with the original POST response. Keep `applyTranslation` (ui/frontend/src/lib/translation.ts) as an overlay. Public share and editor remain original; Sous Chef's existing explicit `?units=` still follows cook mode.
- Coverage: `test_temperature_ranges_and_ambiguous_text`, `test_recipe_units_changes_only_display_text`, `test_translation_units_preserve_stored_words`; Playwright `switching units keeps the active translation and updates its temperatures`. Run `python -m pytest tests/test_kitchen_temperatures.py tests/test_kitchen_quantities.py tests/test_translate.py -q` and `npx playwright test e2e/translated-temperatures.spec.ts` from ui/frontend.

## PR 3: Uploads and downloads (~500-600 lines)
- HARD, one conversion, two output shapes: PR 3 owns `schema_export_copy(schema: dict, system: str) -> dict` and `library_export_copy(recipe: dict, system: str) -> dict` in new kitchen/export_units.py. Read original quantities with `split_quantity_unit` and strict parsing; reuse `convert_amount`. Convert both range endpoints into the SAME unit, chosen from the lower endpoint. Round g/ml >= 10 to whole numbers, otherwise up to two decimals; leave a row unchanged if the result would round to zero. Leave spoons (including Hebrew), counts, pinches, unknowns, and unchanged amounts as written. Put `(2 1/4 cups)` first in the note, preserving existing notes and original spelling where recoverable. Rebuild structured quantity/unit/raw and the flat Schema.org line together. Keep full ranges in JSON/Cooklang and in outbound raw text; Mealie and Tandoor retain their existing numeric low-end behavior. Apply PR 2's temperature converter to outbound text on the copies only; preserve nested instruction structure.
- Uploads: own uploaders.py (~74): add keyword-only `username: str | None = None` to `upload_recipe_to_targets` and `units: str = "original"` to `upload_to_target`. Resolve the preference once at send time for external destinations, give each a fresh copy, and leave the Library branch untouched. Thread the job owner through pipeline.py (~525)'s URL, web, and extraction functions and `app.process_video_job`, including the uploaded-video wrapper's existing keyword forwarding. `resume_upload_job` uses the pending/job owner, not the approver; `reupload_recipe` uses the authenticated sender after the existing history write check. Ownerless CLI/legacy jobs remain original. mealie.py (~152) and tandoor.py (~42) keep their payload builders; assert the actual wire fields.
- Downloads: own the export functions in kitchen/recipes_api.py (~308): `recipe_to_schema(recipe_id: str, *, units: str = "original") -> dict`, and `recipe_to_cooklang(data: dict, *, units: str = "original") -> str` (kitchen/cooklang.py ~282). Look up the requesting account once per request, including Export all. Set `private, no-store`; preserve attachment names and formats. No migration. Document the behavior in README.md.
- Coverage: `test_external_payload_keeps_original_amount_note`, `test_target_copies_leave_library_and_history_original`, `test_resume_uses_owner_units`, `test_reupload_uses_sender_units`, `test_json_and_bulk_exports_use_requesting_account`, `test_cooklang_converted_range_round_trips`. Run `python -m pytest tests/test_exporter_quantities.py tests/test_exporter_sections.py tests/test_mealie_name_clash.py tests/test_upload_targets.py tests/test_cooklang_export.py tests/test_kitchen_quantities.py tests/test_preview_waiter.py tests/test_video_upload.py -q`. If the diff exceeds ~600 lines, land 3a uploads + shared conversion, then 3b downloads.

## Integration
PR 1 owns the DB/account API and unit hook; PR 2 owns the converter, recipe read projection, and translation query; PR 3 owns outbound adapters. Shared-file edits stay in separate functions. No stubs committed: PR 3 builds its amount adapter and fixtures against explicit `system` values on its independent branch, then is rebased once onto origin/main after PRs 1 and 2 merge to wire the real getter (`database.get_user_recipe_units`) and converter (`kitchen.convert.convert_temperatures`). Both native apps receive the same PWA and server changes; no route, bridge, native source change needed, label mobile-impact:none.

## Changes from the plan

- The diff with tests is about 700 lines, so the branch has two commits: 3a
 (kitchen/export_units.py, uploads, the job owner) and 3b (downloads and
 README). Each is under 600 lines and can land as its own PR.
- `recipe_to_schema` lives in kitchen/recipes.py, not kitchen/recipes_api.py;
 it gained `units` there. The endpoints in recipes_api.py look the account up.
- Until PR 1 merges, `export_units.account_units` falls back to `original`
 when `database.get_user_recipe_units` cannot be imported, so the suite stays
 green on this branch. Wiring PR 1 means deleting that `try`/`except`.
 `_temperatures` imports `kitchen.convert.convert_temperatures` with no
 fallback; it is reached only for `metric` or `us`.
- An upload whose units lookup raises fails its external targets with that
 error; the Library still saves.
- Outbound text conversion covers the description and every instruction
 `text` (nested HowToSection items and plain strings included). Ingredient
 notes, step section names and HowToSection names are left as written.
- A converted row uses the canonical unit (`ml`, `g`, `kg`, `l`, `cup`, `oz`,
 `lb`) and writes a range as `low-high`.
- Tests: `test_cooklang_converted_range_round_trips` and the download tests are
 in tests/test_export_downloads.py; the rest are in tests/test_export_units.py.

### After review
- A converted flat line keeps text that only the raw line has ("milk, divided"), with the written amount added at the end.
- US pints, quarts and gallons stay as written in the `us` system (shared `convert_amount`, so the display path matches).
- A failed units lookup logs the detail and shows a fixed message.
- Known: a Schema.org recipe that has only flat `recipeIngredient` lines (no `recipeIngredients` rows) keeps its ingredient amounts as written; its description and steps still get temperatures converted. An admin re-uploading someone else's history entry sends it in the admin's units, as the README says.
