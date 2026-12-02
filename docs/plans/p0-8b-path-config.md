# P0-8 B — Compile, serve, and export

**Approach:** Compile all supported representations once at startup and use the same serializer for HTTP and bundled fallbacks. An invalid contract stops startup; a request never parses YAML or recompiles rules.

- **Compiler:** In ui/app_contract.py add `compile_path_config(parity: dict, level: int) -> dict` (the versionless document) and `build_path_configs(parity: dict, api_level: int) -> tuple[str, dict[int, tuple[bytes, str]]]` for the final representations. A `load_path_configs(parity_file: Path, api_level: int)` wrapper loads and validates the file, checks `since <= api_level`, and reports startup errors with the contract filename. Preserve YAML rule and tab order. Filter rules by `since <= level`; derive `settings.tabs` from visible web roots and all native roots. A web tab whose root is gated out is omitted for that level; other rules still follow their own `since`.
- **Version:** One deterministic UTF-8 JSON serialization: sorted object keys, two-space indentation, trailing newline. Hash the max-level document **without** `settings.version` for the opaque `path_config_version`. Put that same value in every served level's `settings.version`. Separately hash each level's **final response bytes** for its strong ETag. This avoids self-reference, makes mapping changes invalidate the handshake token, and stops YAML comments from doing so. The handshake keeps schema 1.
- **HTTP:** In ui/app.py (near `_load_app_compat()`, ~:75), load the cache for every level 1..api_level; reuse the shared bridge loader/validator and remove the raw-YAML hash. Add `api_app_path_config()` immediately after the handshake handler (`api_app_handshake`, ~:2190). No auth, setup gate, or CORS. Missing `bridge` → `bridge_api_min` (contracts/app-compat.json); explicit positive ASCII digits select a compiled level, clamped at the maximum. Reject empty, zero, signed, fractional, and non-ASCII values with JSON 400 `{"error": …}`. Strip leading zeros and compare digit lengths before `int()` so an oversized valid decimal clamps. Use `app.response_class(body, mimetype='application/json')`, `set_etag(etag)`, `Cache-Control: no-cache`, and `make_conditional(request)` for GET and HEAD.
- **Export and CI:** Add `scripts/export_path_config.py` with `main(argv: list[str] | None = None) -> int`. Write the exact max-level response bytes to `contracts/generated/path-config.json` and to `mobile/android-next/app/src/main/assets/json/path-configuration.json` and an iOS resources dir when those directories exist (neither exists on main; don't scaffold). `--check` is read-only and reports every missing or stale copy in an existing destination directory. A pytest test in the Server tests job checks the golden and optional copies. In the existing CI image smoke step in .github/workflows/ci.yml ("Start the app", which curls the handshake) add a curl for `/api/app/path-config?bridge=1` requiring HTTP 200, parseable JSON and a nonempty `rules` array. The Dockerfile already ships contracts/. In AGENTS.md document running the exporter and committing the golden after parity or mapping changes.

**Wire format:** `settings` = `schema: 1`, the served `bridge`, `version`, `tabs` entries `{id, root}` or `{id, native_root: true}`. `rules` start with `{"patterns": [".*"], "properties": {"context": "default", "presentation": "default", "pull_to_refresh_enabled": false}}`. For specific rules: `push` → context default/presentation default; `replace_root` → default/replace_root; `fullscreen` → context modal, presentation default, `modal_style: "full"`; `modal` → context modal, presentation default, `modal_style: "large"`, `uri: "hotwire://fragment/web/modal/sheet"`; `native_auth` and `external` → `presentation: "none"` (only `external` adds `open_externally: true`). Always emit `par_presentation` and the bool `pull_to_refresh_enabled`; emit non-null `tab` and `title_key`, and `read_only` only when true. No native screen IDs. Never emit null values. Each pattern: `(?i)^<compiled>/?(?:\?.*)?$`, `:param` → `[^/?]+`, `/` → `^//?(?:\?.*)?$`.

Three exact rule objects from today's contract, in source order:
```json
[
  {"patterns": ["(?i)^/login/?(?:\\?.*)?$"],
   "properties": {"par_presentation": "native_auth", "presentation": "none", "pull_to_refresh_enabled": false}},
  {"patterns": ["(?i)^/library/[^/?]+/cook/?(?:\\?.*)?$"],
   "properties": {"context": "modal", "modal_style": "full", "par_presentation": "fullscreen", "presentation": "default", "pull_to_refresh_enabled": false, "tab": "library", "title_key": "cook.title"}},
  {"patterns": ["(?i)^//?(?:\\?.*)?$"],
   "properties": {"context": "default", "par_presentation": "replace_root", "presentation": "replace_root", "pull_to_refresh_enabled": true, "tab": "extract", "title_key": "nav.extract"}}
]
```

**Tests** (new tests/test_app_path_config.py): byte-for-byte golden equality; optional-copy freshness and `--check` failure without writes; case, queries, optional slash, empty params, nonmatching prefixes/suffixes; a synthetic modal rule (none exists today). A synthetic multi-level contract tests the `since` boundary, gated tab roots, default vs explicitly older levels, clamping, shared version, distinct ETags. With tests/app_harness.py: anonymous pre-setup GET, no CORS, invalid bridge inputs, strong and weak ETag 304 with empty body, mismatched ETag → 200, HEAD, invalid-parity startup failure. In tests/test_app_handshake.py (~:151) independently recompute the version from the golden without `settings.version` and compare with the handshake; keep the existing shape and cache assertions. Also check every pattern compiles with Python `re` and that each sample path (fill each `:param`) matches exactly one non-base rule.

Size ~330–460 changed lines excluding the generated JSON. PR label `mobile-impact:server-only`, template "Path-config only".

## Changes from the plan

- The iOS copy goes to `mobile/ios/PickARecipe/Resources/path-configuration.json`; the plan left the directory open. Like the Android copy, it is written only once that directory exists.
- `scripts/export_path_config.py` also takes `--root` (default: the repository), so tests can check and write copies in a temporary tree.
- `ui/app_contract.py` also exports `path_regex(pattern)`, the pattern compiler the tests exercise directly.
- `load_path_configs` raises `ValueError` for every startup problem (YAML syntax, validation, `since` above `api_level`), each message naming the file.
- `_load_app_compat()` returns the handshake fields and the compiled configs as a pair. `ui/app.py` drops its own `CONTRACTS_DIR` and reads the paths from `app_contract`, so a bad `api_level` now fails startup with the shared validator's `ValueError` rather than a `RuntimeError`.
- The handshake's `path_config_version` changes value once, from the raw-YAML hash to the compiled-document hash. AGENTS.md now says it follows the compiled configuration, not comment-only edits.
- The multi-level HTTP test points `app_contract.BRIDGE_JSON`, `APP_COMPAT_JSON` and `PARITY_YAML` at temporary files before importing the app, so it covers the default level (`bridge_api_min` 2), an explicitly older level, and clamping through the real route.
- The JSON 400 for a bad `bridge` sets no `Cache-Control` header.
- Size: 616 changed lines excluding the generated JSON and this plan, above the ~330–460 estimate. Most of the excess is `tests/test_app_path_config.py` (367 lines), which covers the full test list above.

### After review

- An invalid `parity.yaml` no longer stops startup. Deploys to main do not wait for CI, so two green PRs that together break the file would take the site down. `_load_path_configs()` in ui/app.py logs one error naming the file and keeps serving; `GET /api/app/handshake` and `GET /api/app/path-config` then answer 503 `{"error": "app contract unavailable"}` with `Cache-Control: no-store`. CI still fails on such a file (tests/test_parity_contract.py, the golden test and the image smoke step's path-config curl). `_load_app_compat()` keeps stopping startup on a bad bridge-contract.json or app-compat.json: it no longer touches parity.yaml, and the path configs need its `api_level`. It now returns only the handshake fields; the version and configs are `APP_PATH_CONFIG_VERSION` and `APP_PATH_CONFIGS`.
- `path_config_version` hashes every level's versionless serialization, levels 1..api_level in order, so a change that only reaches a lower level (a rule's `since` moving from 2 to 1) changes it too. tests/test_app_handshake.py takes the expected version from `load_path_configs`.
- Patterns end in `/*` instead of `/?` (root: `(?i)^/+(?:\?.*)?$`), as React Router 7 accepts any number of trailing slashes. A test pins every pattern to plain literals, `[^/?]+` and the fixed head and tail, which Python `re`, ICU and `java.util.regex` read alike.
- The serializer no longer passes `ensure_ascii=False`; every body is ASCII.
- `APP_COPIES` pairs each copy with its app root (`mobile/android-next`, `mobile/ios`). The copy is required, and written with its parent directories, as soon as the app root exists.
- New `tab_root_errors(parity)`: a rule with a `tab` may not have a lower `since` than that tab's `replace_root` rule, or a level would place it on a tab it does not show. `build_path_configs` raises on it and `load_path_configs` reports it with the other contract errors. The synthetic test contract's `/lib/:id` moves to `since: 2` accordingly.
- The HTTP tests request `bridge=<api_level>` and compare each level with `build_path_configs()` output, so they survive an `api_level` bump; `test_levels_default_to_the_oldest_served` keeps covering the default.
- `load_path_configs` also accepts a `str` path, and ui/app.py drops its `pathlib` import.
