# P0-8 A — Extract and validate the contract

**Approach:** Make validation importable without Flask, so tests, startup, and export can use the same contract rules. Keep the React Router and locale scanners in the tests. This PR changes no runtime behavior.

| File | Changes |
|---|---|
| New `ui/app_contract.py` | Move `_UniqueKeyLoader`, `load_parity_yaml(text: str) -> object`, `load_bridge_json(text: str \| bytes) -> object`, `validate_parity(data: object) -> list[str]`, `validate_bridge_contract(data: object) -> None`, and `assert_since_within_api_level(rules: list[dict], api_level: int) -> None` (plus the constants they need, e.g. PRESENTATIONS, UNTITLED_PRESENTATIONS, REQUIRED_RULE_FIELDS, OPTIONAL_RULE_FIELDS, REQUIRED_COMPONENTS, REQUIRED_EVENTS) from tests/test_parity_contract.py. Return parity diagnostics rather than raising for bad shapes; preserve the existing bridge validation and assertion semantics. Find contracts relative to `__file__` (repo root = parent of ui/), like `CONTRACTS_DIR` in ui/app.py. Must import without Flask. |
| `contracts/parity.yaml` | Add and document (header comment) `native_root_tabs: [more]`. Require a unique list that is a subset of `tabs`; an empty list is valid. Each other tab needs exactly one literal `replace_root`; a native-root tab must have none. Replaces the hard-coded WEB_TABS/NATIVE_ROOT_TABS. |
| `tests/test_parity_contract.py` | Import the shared validators. Change `extract_route_patterns(source: str) -> list[tuple[str, int]]` to return each path and its 1-based declaration line. Keep bidirectional coverage; report missing entries as, for example, `/foo (App.tsx:40); edit contracts/parity.yaml`. Add `assert_routes_only_in_app(src_dir: Path) -> None`. |
| `scripts/mobile_impact.py`, `tests/test_mobile_impact.py`, AGENTS.md | Add the exact generated file `contracts/generated/path-config.json` to `EXEMPT` and `ui/app_contract.py` to `TRIGGER_FILES`; document both in AGENTS.md's Mobile impact list. Land these in A because the workflow evaluates the base branch's copy of the gate. |

Reject YAML merge tags (`<<:`, tag:yaml.org,2002:merge) before PyYAML can flatten them, with a clear error; retain duplicate-key diagnostics and turn unhashable YAML keys into a marked loader error. For validation, type-check before membership lookups (presentation, title_key, tab may be lists/maps) and sort `repr` strings for mixed-type key diagnostics. Treat `/` as zero segments. Other routes contain nonempty literal segments matching `[A-Za-z0-9_-]+` or whole `:name` segments. `replace_root` patterns must not contain `:params`. After checking grammar, compare equal-length patterns segment by segment: they overlap if every pair has a parameter on either side or case-insensitively equal literals. Report both patterns. This catches `/library/new` vs `/library/:id` without falsely rejecting `/library/:id` vs `/library/:id/cook`. (Check today's parity.yaml passes; if a real pair overlaps, report it rather than silently changing rules.)

The route guard scans JS/TS sources under `ui/frontend/src`, reports file and line, and rejects `<Route>` outside `App.tsx`. Reject `useRoutes(`, `createBrowserRouter`, `createHashRouter`, `createMemoryRouter`, `createRoutesFromElements`, `RouterProvider`, `Route as X`, and namespace imports from either React Router package (`react-router`, `react-router-dom`) wherever they would bypass the scanner, including inside `App.tsx`. Reuse offset-preserving masking for comments and strings; keep the existing handling of JSX text comments. The frontend title test (ui/frontend/src/lib/route-titles.test.ts:12) reads only `rules`, so no frontend source change is needed.

**Tests:** Preserve live coverage, locale checks, bridge checks, and scanner cases. Add cases for malformed document and rule shapes; mixed top-level and rule keys; list/map values for presentation, title, and tab; missing fields; merge and unhashable YAML keys; invalid literal/param segments and parameterized roots; overlap by case, parameter name, and literal-versus-param; disjoint paths; and malformed, duplicate, or unknown native-root tabs. Test missing-route line numbers and each forbidden routing form, with harmless text and comments as controls. Verify the module triggers the mobile gate, the exact golden path is exempt, and other generated files or simultaneous triggers are not exempt. Also cover the previously untested validator error branches: unknown top-level key, tabs not a list or empty, empty rules, rules[i] not a mapping, missing fields, pattern not starting with `/`, empty title_key, replace_root without a tab, components not an object, a non-dict contract.

**Size and risk:** ~450–530 changed lines, counting both sides of the validator move. The main risk is overmatching in the source guard; keep it limited to the supported declarations rather than growing it into a TypeScript parser.

## Changes from the plan

- `native_root_tabs` is a required top-level key; a missing key is reported like a malformed one. Allowed top-level keys are `tabs`, `native_root_tabs` and `rules` (`TOP_LEVEL_KEYS`).
- `validate_parity` also returns, rather than raises, the diagnostic for a document that is not a mapping. It reports each problem once: a null `title_key` is checked only when the presentation is valid, and an exact duplicate pattern is reported as `duplicate pattern`, not also as an overlap.
- Parameter names follow `:[A-Za-z_][A-Za-z0-9_]*`.
- `ui/app_contract.py` also exports `CONTRACTS_DIR`, `PARITY_YAML`, `BRIDGE_JSON`, `APP_COMPAT_JSON`, `TOP_LEVEL_KEYS`, `LITERAL_SEGMENT` and `PARAM_SEGMENT`.
- Unhashable keys raise a `ConstructorError` with PyYAML's own wording, `found unhashable key`, and the key's mark. Merge keys raise `merge keys (<<) are not supported`. A quoted `"<<"` is an ordinary key.
- The route guard masks with a tolerant mode: an unterminated quote counts as text. Without it, an apostrophe in JSX text (`components/settings/users-card.tsx:132`) and quotes inside a regex literal (`lib/native/gen-bridge.test.ts:58`) stop the masker. The `App.tsx` route scan stays strict.
- The guard matches the router APIs as identifiers anywhere in code, so imports and aliases are caught too, not only `useRoutes(` calls. Namespace forms also cover `export * from`, `import()` and `require()` of either package, including subpaths such as `react-router/dom`.
- The existing text-comment rule applies in every scanned file. A `// <Route` or `/* <Route */` comment is reported with its file, even outside JSX.
- A missing route's line is the line of its `<Route` tag.
- Adding `native_root_tabs` to `parity.yaml` changes the bytes, so the handshake's `path_config_version` changes once. No code path changes.
- AGENTS.md's Parity section also names the route guard and `ui/app_contract.py`.

### After review

- `NATIVE_ROOT_SCREENS = frozenset({'more'})` in `ui/app_contract.py` lists the tabs the apps build a native root for. A `native_root_tabs` entry outside it is reported, so the gate-exempt `parity.yaml` cannot declare a native screen no app has. Rejected entries skip the per-tab root count.
- `validate_parity`, `assert_since_within_api_level` and the duplicate-key loader error print values through `_show()`, which falls back to `<int of N bits>` when `repr()` refuses an int over 4300 digits. YAML hex, binary and base-60 ints load at any length. A decimal int that long already fails inside PyYAML with a `ValueError`.
- In tolerant mode an unterminated `/*` is text, so `/\/*$/` in a regex literal no longer stops the route guard. Known limit, noted in `_mask`: a regex `/*` followed later by a real `*/` still blanks the code between them.
- Outside `App.tsx` a comment that mentions `<Route` fails with "A comment mentions <Route, which JSX may render as a live route; write Route without <". `App.tsx` keeps the `{/* ... */}` advice.
- Dynamic `import()` and `require()` of the router packages are also caught with template-literal quotes.
- The route guard skips `*.test.*` and `*.spec.*` files, which mount their own routers. A file that is not UTF-8 is reported with its name.
- Each problem is reported once: tabs are de-duplicated before the root count, a `replace_root` rule whose tab was rejected for its type is not also told it needs a tab, and a malformed `native_root_tabs` skips the root count. The shape tests assert the exact error lists.
- The `parity.yaml` header states the parameter-name rule and points at `NATIVE_ROOT_SCREENS`.
