=== PLAN: daily release tags ===

## Request
Owner: "If there are more than 1 release a day we should name it and tag it as follows YY.mm.dd-<#NUM>". Owner decisions:
- Tags are daily, by UTC day, zero-padded: the first release of a day is vYY.MM.DD (v26.12.03). Later releases that same day are vYY.MM.DD-2, -3, ... (the suffix is the release's number that day; there is no -1).
- Keep the leading 'v'. Android versionName stays the tag without the 'v' (26.12.03-2).
- No SemVer return, no Docker version tags, no in-app version display.

## Background (research)
- Existing tags stay forever: SemVer v1.x (to v1.9.25); old monthly-counter tags v26.12.0 .. v26.12.5, all cut 2026-12-02. More old-format tags (v26.12.6, ...) may appear before this merges.
- Nothing outside the release workflows reads a release tag at runtime. One latent consumer: the native User-Agent `PickARecipeApp/<build>` parser in ui/frontend/src/lib/native/app-mode.ts (and copy in index.html) accepts only `\d+(\.\d+)*`; no app sends it yet. Decision: document <build> as the integer build code; no regex change.
- Sorting: new-format tags alone sort chronologically with sort -V and git v:refname, but mixed with the old tags they do not (sort -V: 03 == 3; git strverscmp: v26.12.0D < v26.12.0). So: the HIGHEST guard in next-version.sh would refuse v26.12.03/04/05 and can't see -N tags; the LAST_TAG fallback in release.yml (--sort=-v:refname) picks v26.12.5 over v26.12.03..09; RELEASED_IN naming is cosmetic; `git describe --abbrev=0 --match 'v[0-9]*'` is graph-based and unaffected; the old LAST_N regex would capture day tags. Never compare strings across formats.
- GitHub Latest: gh only sends make_latest when --latest is given; '26.12.03-2' looks like a semver prerelease. Pass --latest explicitly.
- Flutter: Android passes --build-name through unchanged (versionName '26.12.03-2' OK, aapt check OK). iOS strips non-[0-9.] chars ('26.12.03-2' -> '26.12.032', which is above the next day's '26.12.04'): the tag must never be passed as an iOS build-name.
- Apple: CFBundleVersion = up to three period-separated integers (the integer code works). CFBundleShortVersionString = up to three integers, digits and periods only; a second same-day App Store release needs a higher short version.
- release-apk.yml runs at the tag's own ref (release.yml dispatches with --ref TAG; `release: published` runs at the tag; a real manual run must start from the tag), so old tags rebuild with their own old scripts. Main's version_code.py matters for new tags and for dry runs from main.

## Implementation
1. scripts/version_code.py: parse tags and map build codes.
   - Daily tags full-match `v([0-9]{2})\.([0-9]{2})\.([0-9]{2})(?:-([2-9]|[1-9][0-9]))?` (re.ASCII). Validate the date with `datetime.date(2000 + YY, MM, DD)`; YY >= 26. Expose a parse function returning (date, ordinal) where the plain tag has ordinal 1 and `-N` has ordinal N.
   - Code = YY*1_000_000 + MM*10_000 + DD*100 + S, S = 0 for the plain tag, else the suffix. v26.12.03 -> 26120300, v26.12.03-2 -> 26120302, max v99.12.31-99 -> 99123199 (< Android's 2100000000; every daily code > every old code, max old 9912999).
   - Frozen legacy monthly tags: an explicit set LEGACY_MONTHLY_TAGS = {v26.12.0 .. v26.12.5, plus any further old-format tag on origin when you implement: run `git ls-remote --tags origin 'v26*'` and include every v26.M.N there}. Check this set BEFORE the daily parser; listed tags keep the old code YY*100000 + M*1000 + N. Unlisted old-shaped tags are refused (no guessing whether v26.12.10 is monthly #10 or Dec 10). SemVer tags are refused for codes.
   - Refuse: bad padding (v26.12.3 unless legacy, v26.1.03), impossible dates (v26.02.30, v27.02.29 non-leap; v28.02.29 is valid), -1, -02, -100, SemVer, leading/trailing junk, YY < 26. No trimming/normalising. Keep the CLI (`version_code.py -- TAG` prints the code, exit 1 + message on stderr otherwise).
   - Docstring: new format, formula, limits, the frozen legacy list and why, the 99-per-day cap, and iOS: the integer code is the planned CFBundleVersion; CFBundleShortVersionString is left to the future iOS release workflow, with the constraint stated (three numeric components, must rise for a second same-day App Store release, never pass the tag as Flutter's iOS build-name).

2. scripts/release_tags.py (new) + scripts/next-version.sh (thin wrapper that execs `python3 "$(dirname "$0")/release_tags.py" next`, keeping its name, cwd semantics and stdout contract so release.yml and callers don't change). release_tags.py imports the parser from version_code.py (same directory) and reads tags with `git tag --list 'v[0-9]*'` via subprocess in the current directory (a git error fails non-zero).
   - `next`: today = RELEASE_DATE=YY.MM.DD override (tests only; exact `[0-9]{2}\.[0-9]{2}\.[0-9]{2}`, valid date, YY >= 26, else fail; an empty-but-set value fails) or one UTC clock read (`datetime.now(timezone.utc).date()`). RELEASE_YM is gone.
     ```
     daily = parsed daily tags in the repo (legacy-listed tags excluded; malformed variants like -02, -1, impossible dates are ignored)
     if any daily date > today: fail, naming the highest daily tag (clock skew / wrong tags)
     taken = max ordinal among today's daily tags, default 0
     if a legacy-listed tag's name equals today's plain daily name: taken = max(taken, 1)   # day starts at -2 instead of reusing the name
     ordinal = taken + 1; if ordinal > 99: fail
     print vYY.MM.DD for ordinal 1, else vYY.MM.DD-<ordinal>
     ```
     max+1, not a count: a deleted interior tag is never reused. Old tags never block (v26.12.5 does not block v26.12.03).
   - `highest`: print the highest recognized tag in the repo by order (daily and legacy by code; historic SemVer v1.x.y ordered numerically by (major, minor, patch) and below all calendar tags); print nothing when none.
   - `containing SHA`: print the lowest recognized tag from `git tag --contains SHA` by the same order; nothing when none.
   - Errors go to stderr with the prefix `next-version:` for `next` (release.yml's error message says the reason is in the log).

3. .github/workflows/release.yml:
   - Keep `git describe --tags --abbrev=0 --match 'v[0-9]*'` exactly as is (graph-based, correct). Replace only its fallback `git tag --list 'v[0-9]*' --sort=-v:refname | head -1` with `python3 scripts/release_tags.py highest`.
   - Replace the RELEASED_IN lookup with `python3 scripts/release_tags.py containing "$SHA"` (the exact-commit check above it can stay as is).
   - Keep the next-version.sh + version_code.py calls as they are.
   - Add `--latest` to `gh release create`, with a short comment why.
   - Rewrite the header comment for the daily scheme (vYY.MM.DD, -2/-3 same day, UTC day, why the legacy monthly tags and v1.x still sort below, 99-per-day cap).
4. .github/workflows/release-apk.yml: update the header comment (formula), the `tag` input description example (e.g. v26.12.03), and the "not a calendar version" error text. Keep `${TAG#v}` as versionName, the integer versionCode and both aapt checks.
5. Docs:
   - AGENTS.md: 'Release versions (vYY.M.N)' -> '(vYY.MM.DD, then -2, -3 for later releases the same UTC day)'. In the bridge wire rule `PickARecipeApp/<build> (...)`, state that <build> is the integer build code (Android versionCode, iOS CFBundleVersion), never the release tag.
   - CHANGELOG.md line 3: say v26.12.0..v26.12.5 used the monthly vYY.M.N counter and releases after them are daily vYY.MM.DD[-N] (UTC).
   - .github/ISSUE_TEMPLATE/bug_report.yml: example/placeholder v26.12.0 -> v26.12.03.
   - build-and-push.sh usage example: update if it shows a calendar tag.

## Tests (python unittest style like the existing files; runnable with pytest)
tests/test_version_code.py (rewrite for the new scheme, keep the CLI tests):
- daily codes: plain, -2, -10, -99, next day, month/year rollover strictly increasing; max below 2100000000; every daily code above 9912999.
- legacy-listed tags keep their old codes (v26.12.0 -> 2612000, v26.12.5 -> 2612005).
- rejects: v26.12.3 (not legacy-listed... use one outside the set, e.g. v26.11.3), v26.1.03, v26.12.3x, v26.02.30, v27.02.29 (v28.02.29 accepted), -1, -02, -100, v1.9.25, v25.12.03, ' v26.12.03', 'v26.12.03 '.
tests/test_next_version.py (temp git repos, RELEASE_DATE override, keep the existing env isolation; also pop RELEASE_DATE from the inherited env):
- first daily tag after SemVer + legacy monthly tags: RELEASE_DATE=26.12.02 with v26.12.0..v26.12.5 present -> v26.12.02; then tagging it -> v26.12.02-2; then -> v26.12.02-3.
- old tags never block: v26.12.5 present, RELEASE_DATE=26.12.03 -> v26.12.03.
- counter uses the highest surviving ordinal: v26.12.03 and v26.12.03-3 present (-2 deleted) -> -4; only v26.12.03-2 present (plain deleted) -> -3; numeric not string order: -9 and -10 present -> -11.
- malformed variants ignored for counting: v26.12.03-02, v26.12.03-1, v26.12.3x present -> v26.12.03.
- refuses release 100 (-99 present).
- refuses clock rollback: v26.12.04 present, RELEASE_DATE=26.12.03 -> non-zero, stderr names v26.12.04.
- day/month/year rollover: v26.12.31-2 present, RELEASE_DATE=27.01.01 -> v27.01.01.
- invalid RELEASE_DATE values (26.12.3, 26.13.01, 26.02.30, 25.12.03, empty) fail.
- legacy name collision: inject a legacy-listed name that equals a daily name only if the set has one; otherwise test the rule via a monkeypatched set through the Python API if simple, else skip with a comment.
- every printed tag is accepted by version_code.py (cross-check, as the current tests do).
- `highest` and `containing`: mixed repo (v1.9.24, v1.9.25, v26.12.0..v26.12.5, v26.12.03, v26.12.03-2, plus junk like recovered-wip-x and v26.12.3x): highest -> v26.12.03-2; containing an older commit tagged v26.12.3 and contained in v26.12.03 -> v26.12.3; no tags -> empty output, exit 0.

## Commands
```
pip install -r requirements-dev.txt   # if pytest is missing
python -m pytest tests/test_next_version.py tests/test_version_code.py -q
bash -n scripts/next-version.sh
python -m pytest tests/ -q            # full suite, report unrelated failures separately
```
actionlint if installed (it isn't on this machine by default; don't spend long installing it). Check the edited YAML parses: `python3 -c "import yaml,sys;[yaml.safe_load(open(f)) for f in sys.argv[1:]]" .github/workflows/release.yml .github/workflows/release-apk.yml .github/ISSUE_TEMPLATE/bug_report.yml`.

## Risks
- Old-format tags issued between implementation and merge must be added to LEGACY_MONTHLY_TAGS before merge (the thread re-checks origin before the PR). An unlisted old tag v26.12.6..9 is harmless to `next` (never parses as daily) but has no code on main; an unlisted v26.12.10+ would parse as a daily tag and could trip the clock guard.
- `--latest` makes every new release Latest, which is the intent.

## Thread adjustments (from the orchestrating thread, override the plan above where they differ)
- Keep `git describe` unchanged; do not add `git tag --merged` logic or a `previous` command.
- One implementation branch: the pieces share interfaces (release_tags.py imports version_code.py; release.yml calls release_tags.py), so they are built together.
- A legacy tag that holds today's plain name makes the day start at -2 instead of failing the whole day.
=== END PLAN ===

## Changes from the plan

- LEGACY_MONTHLY_TAGS is exactly v26.12.0 .. v26.12.5: `git ls-remote --tags origin 'v26*'` showed no other old-format tag when this was implemented.
- `parse_daily` itself knows nothing about the legacy set. Its callers (`version_code` and `release_tags.py`) check the set first, as planned, so the parser stays a pure format check.
- The legacy-name rule in `next` applies only when the legacy tag is actually in the repo, not merely listed in the set. None of the six real legacy tags looks like a day, so the rule is tested through the Python API (`release_tags.next_tag`) with a patched set holding a made-up v26.12.10. A second test shows a listed tag does not trip the clock guard.
- `release_tags.py` recognizes SemVer only as `vMAJOR.MINOR.PATCH` with no leading zeros and MAJOR below 26, so `v1.10.0-rc1` and v26.12.6-style unlisted tags are not release tags for `highest` and `containing`.
- Errors from `highest` and `containing` (for example a bad SHA, which makes `git tag --contains` fail) use the prefix `release_tags:` and exit 1; a wrong command line exits 2 with a usage line.
- The `--latest` comment in release.yml says GitHub's legacy Latest rule goes by SemVer, rather than how gh sends `make_latest`.
- Extra tests beyond the plan: SemVer ordering in `highest` (v1.9.10 above v1.9.9), a git error failing `containing`, an unreleased commit giving empty `containing` output, and `RELEASE_DATE` values with a leading space or a four-digit year.
- pytest was not installed and the system Python is uv-managed (pip refuses), so the tests ran in a throwaway venv at /tmp/par-venv with requirements-dev.txt and pyyaml.
