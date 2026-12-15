# P0-2: mobile-impact gate

Implement P0-2 in **one PR**: a required `Mobile impact` check with two independent rules. An app-facing change needs both native directories or an approved label; a bridge contract change must follow the version policy regardless of labels.

## Gate design

Add scripts/mobile_impact.py, using the CLI conventions in scripts/version_code.py. Keep `ANDROID_DIR = "mobile/android-next"` until P1-11 and `SHIPPED_API_LEVEL = 0` until the first native release PR.

| Function | Contract |
|---|---|
| `collect(repo: Path, base: str, head: str) -> Evidence` | Reads Git objects and diffs, not working-tree files. Returns changed paths, app route/helper hits, bridge errors, and analysis errors as tuples of strings. |
| `app_spans(source: bytes, side: str) -> tuple[AppSpan, ...]` | Parses module-level sync and async functions. Each span has inclusive start/end lines and a route or helper name. Raises an actionable error for invalid Python or a non-literal `app.route` rule. |
| `app_hits(before: bytes \| None, after: bytes \| None, patch: bytes) -> tuple[str, ...]` | Maps old and new hunk ranges to their respective spans. Returns deduplicated route/helper names; `None` means the file did not exist on that side. |
| `parse_contract(raw: bytes, side: str) -> tuple[int, str]` | Reads a JSON object with a positive integer `api_level` (not a Boolean) and object-valued `components` and `events`. Returns the level and canonical JSON with only `api_level` removed. |
| `bridge_errors(before: bytes \| None, after: bytes \| None, *, shipped_api_level: int) -> tuple[str, ...]` | Reports missing/invalid contracts and version violations. Runs on every PR, even when no path triggers the native-file rule. |
| `evaluate(evidence: Evidence, labels: Collection[str]) -> ImpactResult` | Returns triggering files/routes/helpers, native directories touched, the label used if any, and errors. The result passes only when errors are empty. |
| `read_labels(path: Path \| None) -> frozenset[str]`, `render_summary(result: ImpactResult) -> str`, `main(argv: Sequence[str] \| None = None) -> int` | Reads the paginated API response (`None` means no labels for local runs), renders escaped summary text, and exposes `--base`, `--head`, and optional `--labels-file`. Writes `$GITHUB_STEP_SUMMARY` when set, prints actionable failures to stderr, and exits nonzero on failure. |

Use a NUL-delimited name/status diff with `--no-renames` so additions, deletions, and both sides of renames count. Trigger on `contracts/**` except the exact path `contracts/parity.yaml`, `ui/frontend/src/lib/native/**`, `ui/frontend/src/lib/platform.ts`, `ui/mobile_auth.py`, and `ui/push.py`. Match native evidence under `mobile/ios/` and `mobile/android-next/` by directory boundary; the Flutter `mobile/android/` does not count.

For ui/app.py, use `git diff -U0 --inter-hunk-context=0 --no-renames` and parse hunk headers. Match literal `app.route` rules against `^/api/(mobile|app)(/|$)` or `^/auth/app-session(/|$)`. Also match names starting with `_mobile` and the explicit `APP_FACING_HELPERS` list: `_bearer_identity`, `_bearer_identity_safe`, `_mobile_deep_link_schemes`, `_mobile_idp_error`, `_mobile_oidc_callback`, `_token_response`, `_posted_refresh_token`. Start spans at the earliest decorator or `def`; end at `end_lineno`. Match the old range against the base AST and the new range against the head AST, skipping zero-length ranges. This catches deleted routes and decorator-only edits without flagging adjacent web code. Fail closed if changed source cannot be classified; a mode-only diff with identical source is not a route edit.

For contracts/bridge-contract.json, compare parsed content excluding `api_level`. No second schema walker: additions, removals, renames, nested `properties` or `items` edits, type changes, enum removals, and requiredness changes all differ in the canonical content. Ignore whitespace and object-key order; treat array order as a change. Leave full schema validation to scripts/gen-bridge.mjs. Always reject deletion, invalid JSON, decreases, and jumps greater than one. If the **base** level is at or below `SHIPPED_API_LEVEL` and the content changes, require exactly `+1`. An open level can stay unchanged for any content edit. A level-only `+1` is allowed.

| Bridge and analysis | App-facing triggers | Both native dirs touched | Approved label | Result |
|---|---|---|---|---|
| Error | Any | Any | Any | **Fail**; nothing bypasses these errors |
| Clean | None | Any | Any | Pass; no label used |
| Clean | Yes | Yes | Any | Pass; no label used |
| Clean | Yes | No | `mobile-impact:none` or `mobile-impact:server-only` | Pass; record the label used |
| Clean | Yes | No | Absent or unrelated | **Fail**; report the missing native directories and label options |

If both approved labels are present, use a fixed order for reporting. Build the summary even on a policy failure so triggering files and routes remain visible. `parity.yaml` never contributes a trigger, but it does not exempt other changes in the same PR.

## Workflow and contributor text

Add .github/workflows/mobile-impact.yml as a separate workflow. Use the event's merge commit. Fetch labels live on every run, including re-runs. A failed checkout or label fetch fails the job.

```yaml
name: Mobile impact

on:
  pull_request:
    branches: [main]
    types: [opened, synchronize, reopened, labeled, unlabeled]

permissions:
  contents: read
  pull-requests: read

concurrency:
  group: mobile-impact-${{ github.event.pull_request.number }}
  cancel-in-progress: true

jobs:
  mobile-impact:
    name: Mobile impact
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
        with:
          ref: ${{ github.sha }}
          fetch-depth: 2
          persist-credentials: false
      - uses: actions/setup-python@v5
        with:
          python-version: '3.11'
      - name: Fetch current PR labels
        env:
          GITHUB_TOKEN: ${{ github.token }}
          REPO: ${{ github.repository }}
          PR: ${{ github.event.pull_request.number }}
        run: gh api "repos/$REPO/issues/$PR/labels" --paginate --slurp > "$RUNNER_TEMP/mobile-impact-labels.json"
      - name: Check mobile impact
        run: |
          git rev-parse --verify HEAD^2 >/dev/null
          python scripts/mobile_impact.py --base HEAD^1 --head HEAD \
            --labels-file "$RUNNER_TEMP/mobile-impact-labels.json"
```

No `pull_request_target`, path filtering, dependencies, or template parsing.

Add .github/pull_request_template.md:

```markdown
## Summary
<!-- What changed and why? -->

## App impact
<!-- Choose the best fit. -->
- [ ] None
- [ ] Path-config only
- [ ] Bridge change
- [ ] App release needed

**iOS and Android impact:** <!-- Describe both, or explain why neither needs a source change. -->

- [ ] Tested in app-mode
- [ ] he/RTL checked
<!-- If a check does not apply, explain why. -->
```

In AGENTS.md, update the **Mobile impact** list to exclude `contracts/parity.yaml` and explicitly name `ui/mobile_auth.py`, `ui/push.py`, and the app-facing helpers in `ui/app.py`. Add:

> The `Mobile impact` check requires triggered PRs to touch both `mobile/ios/` and `mobile/android-next/` (until P1-11), or carry `mobile-impact:none` or `mobile-impact:server-only`. Explain the impact on both apps in the PR. Until both native directories exist, a triggering PR needs an applicable label unless it adds both native sides. Labels never bypass the bridge version check.

In **Compatibility**, replace the unconditional bump sentence while preserving the `since` guidance. Keep the release-marker wording in its own paragraph:

> While a bridge level is open, its contract can change without a bump. Once the base level has shipped, any bridge contract change requires exactly `+1`. The level never decreases or advances by more than one per PR.
>
> `SHIPPED_API_LEVEL` in `scripts/mobile_impact.py` tracks the highest level spoken by a released native build. Level 1 stays open until the first native release PR raises the marker.

## Tests

Add tests/test_mobile_impact.py, following the temporary Git repo pattern in tests/test_next_version.py.

| Area | Cases |
|---|---|
| Paths and exemptions | One case each for a nested contract path, native bridge path, `platform.ts`, `mobile_auth.py`, and `push.py`. Both native dirs pass; only iOS, only Android-next, and a Flutter `mobile/android/` change in place of Android-next fail. Each approved label passes independently; an unrelated label fails. Parity-only and docs-only pass; parity mixed with another trigger still requires coverage. A rename away from a watched path still triggers. |
| Flask hunks | Add, remove, and edit app routes; include `/api/mobile`, `/api/app`, `/auth/app-session`, and a decorator-only edit. `/api/application` and unrelated handler edits do not trigger. Cover a zero-length hunk side, a listed helper, and a new `_mobile` helper. Assert all explicit helper names exist in the real source. Syntax errors and non-literal route rules fail closed, even with a label. |
| Bridge levels | Open edits without a bump pass. At a shipped level, each component/event addition, removal, or rename, nested component event removal, nested property removal through `properties` or `items`, type change, enum removal, and requiredness change fails at `+0` and passes at `+1`. Unchanged and formatting/key-order-only contracts pass at `+0`; level-only `+1` passes. Decreases and `+2` fail even while open. Deletion, invalid JSON, and invalid level values fail. Neither approved label nor both native changes bypasses a bridge failure. |
| CLI and summary | Build a real two-parent merge in a temp repo with an app-facing change on the base side and a route edit on the PR side. Assert `HEAD^1..HEAD` reports only PR-side triggers, exits nonzero without a label, and passes with a paginated label fixture. Assert the summary names the route and only reports a label when used. |

Run:

```bash
python -m pytest -q tests/test_mobile_impact.py
python -m pytest -q tests
```

Risks: the AST matcher assumes literal module-level `app.route` decorators; extend it if Flask registration changes. The check is a review guardrail, not an authorization boundary.

PR body / owner steps: App impact **none**: enforcement and contributor docs only. The owner creates `mobile-impact:none` and `mobile-impact:server-only`, then adds `Mobile impact` to required checks once the check has appeared on a PR.

## Changes from the plan

- Route decorators: besides `app.route`, the matcher treats the Flask
  shortcuts `app.get`, `app.post`, `app.put`, `app.patch` and `app.delete` as
  routes, and accepts the rule as a `rule=` keyword. Non-literal rules on any
  of them fail closed.
- `app_spans` returns only the app-facing spans; other functions are parsed
  (and their route rules checked) but not returned.
- Bridge: when the contract is byte-identical on both sides only the head is
  parsed; when it is missing at base (first introduction) only the head is
  validated. Deletion at head is always an error.
- AGENTS.md points to `APP_FACING_HELPERS` in `scripts/mobile_impact.py`
  instead of copying the helper names, so the list has one source. The
  "push notification payloads" bullet became `ui/push.py`.
- The CLI also prints the summary to stdout, for local runs.
- Tests add an array-reorder case to the bridge edits (array order counts as a
  change) and check the fixed label order when both labels are present.
- Size: about 730 changed lines excluding this plan file, above the ~600
  guideline; kept as one PR as the plan asks.

### After review

- The ui/app.py matcher now classifies every top-level statement, not only
  module-level functions: a route decorator on any object (`app`, a Blueprint)
  at any depth, `.route(...)(view)` and `.add_url_rule(...)` calls, and
  top-level constants named in `APP_FACING_HELPERS`. Non-decorator `.get()`
  calls (`session.get`, `requests.get`) are not routes.
- `APP_FACING_HELPERS` gains `_is_allowed_deep_link`, `_OAUTH_ERROR_CODES` and
  `_INVALID_REFRESH`; names starting with `_mobile` or `_MOBILE` count too.
- The workflow runs main's copy of the script (`git show HEAD^1:...`), so a PR
  cannot lower `SHIPPED_API_LEVEL`, widen the labels or relax the gate for
  itself. The PR's copy runs only while main has none (this PR).
- `git diff --name-status` entries other than A/D/M/T fail closed.
- Summary and stderr escape control characters (a newline in a path can't start
  a workflow command); `html.escape(quote=False)` keeps apostrophes readable.
- Tests: Flask shortcuts, `rule=`, add_url_rule, `route()(view)`, a route inside
  `if`, a Blueprint, a class body, non-literal rules on each, constants, a
  newly introduced contract, flat label lists, summary escaping.
- **Rollout (review blocker):** the daily yt-dlp bot pushes to main without a
  PR after dispatching ci.yml, so a required `Mobile impact` check would block
  it. Do not make the check required until a follow-up PR gives
  mobile-impact.yml a `workflow_dispatch` path (no labels, base = main) and has
  yt-dlp-update.yml dispatch and wait for it. This rollout workaround is now
  obsolete: Dependabot opens normal PRs for yt-dlp bumps. Never add a
  same-named job to ci.yml behind `if:`: a skipped required job counts as passing.
- Known gaps (documented, not enforced): mobile-only branches inside shared
  functions such as `auth_callback`, mobile tables in ui/database.py, and
  `notify_user` callers outside ui/push.py.
