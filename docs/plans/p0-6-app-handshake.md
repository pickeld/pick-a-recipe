PLAN (approved):
Implement P0-6 as one server-only PR: unauthenticated GET /api/app/handshake, available before sign-in or first-run setup. No bridge messages, api_level stays 1. Older servers already return JSON 404 (catch-all), which future apps treat as "server too old".

1. Load compatibility metadata once. In ui/app.py (near FRONTEND_DIST, line ~65) resolve CONTRACTS_DIR from __file__ (repo_root/contracts), not the cwd. Bridge max = api_level from contracts/bridge-contract.json; min from new contracts/app-compat.json `{"bridge_api_min": 1, "min_app_build": {"ios": 0, "android": 0}}` (integers, the format scripts/version_code.py produces). path_config_version = full sha256 hex of raw contracts/parity.yaml bytes, computed once. Missing/invalid required contract files fail at startup.
2. _web_build(): resolve index.html from the CURRENT FRONTEND_DIST on each call (tests override it after import). Cache only real 16-char sha256 prefixes keyed by index path + stat signature (mtime_ns, size) so a rebuild invalidates. Return uncached "dev" if index missing (incl. vanishing between stat and read). Don't mask other I/O errors; don't inspect assets.
3. api_app_handshake() immediately after the /api/auth/status route (~ui/app.py:1960-1975). Return exactly {schema:1, web_build, bridge_api:{min,max}, min_app_build:{ios,android}, path_config_version, features:{local_auth: LOCAL_AUTH, oidc: oidc_client is not None, mobile_auth: mobile_auth.mobile_auth_enabled(), push_relay:false, unifiedpush:false}}. Never call push.is_available(). Cache-Control: no-store. No auth/setup gate, no CORS, no throttle, no release tag/server version.
4. UA logging: compile the literal source of APP_UA_PATTERN from ui/frontend/src/lib/native/app-mode.ts:6 with re.ASCII, use .search(). On match log platform, build, bridge (as strings) at DEBUG via setup_logger('app-handshake') (helpers.py:208). Missing/malformed UA → no log, no effect. Never log the raw UA.
5. Add contracts/fixtures/handshake.v1.json (example response). AGENTS.md: minimum-server policy under Compatibility (servers without /api/app/handshake are "too old"; apps show a native screen; it was introduced in the first release containing this PR). /api/app/* is already in Mobile impact — verify. CI: in .github/workflows/ci.yml container smoke step (~line 165), after /healthz succeeds, `curl -fsS` the handshake and parse JSON to require a nonempty path_config_version. Dockerfile already copies contracts/.

VERIFICATION — add tests/test_app_handshake.py using tests/app_harness.py (fresh subprocess per auth mode; explicitly clear JWT_SECRET_KEY for the unset case — the harness does not strip it):
- Anonymous JSON 200 before and after first local admin exists; exactly `Cache-Control: no-store`; no Access-Control-Allow-Origin. Recursive key + exact type compare vs fixture (no extras; bool vs int distinguished). schema==1; compat values match source contracts; path_config_version == independent sha256 of raw yaml.
- web_build: override FRONTEND_DIST after import. Missing index → "dev"; creating it → exact hash; asset-only edit → unchanged; rewriting index at same path → new hash; switching to second dist → its hash; removing index → "dev".
- features: local mode; fully configured OIDC (no discovery network request — check how existing OIDC tests avoid it); OIDC missing config; JWT unset. Push flags false everywhere; guard push.is_available() is not called (monkeypatch to raise).
- UA: Python pattern text byte-identical to the TS literal (read the .ts file as text). iOS and dotted Android builds in unanchored UAs; absent/malformed tokens incl. non-ASCII digits and missing word boundary. assertLogs on the route logger at DEBUG: includes the 3 fields, excludes unique markers placed in the UA prefix/suffix; invalid UAs still 200 and no record. (Set LOG_LEVEL=debug in the subprocess env.)
- tests/test_parity_contract.py (~line 481): assert 1 <= bridge_api_min <= api_level as real ints; min_app_build has exactly ios/android nonnegative ints.
Keep the PR under ~600 lines. No native, frontend, bridge-generator or catch-all changes.

## Changes from the plan

- `_web_build()` opens `index.html` and keys the cache on `os.fstat` of the open file rather than `os.stat` followed by a read, so there is no window between the stat and the read. A missing or vanished file still returns an uncached `"dev"`, and only the most recent entry is kept.
- The non-ASCII digit cases are checked against `app.APP_UA_PATTERN` directly, not through the route: Werkzeug decodes headers as latin-1, so Unicode decimal digits cannot reach the handler. The ASCII malformed cases, an empty UA and a missing header all go through the route under `assertNoLogs`.
- The OIDC case relies on Authlib loading discovery lazily, as the existing OIDC tests do. The test also makes `oidc_client.load_server_metadata` and `socket.socket.connect` raise once the app is imported.
- The parity test additionally requires `app-compat.json` to hold exactly `bridge_api_min` and `min_app_build`.
- No Dockerfile change: `COPY . .` already ships `contracts/`, which `.dockerignore` does not exclude.

### Review fixes (coordinator, 2026-12-02)
- AGENTS.md: the oldest supported server is a floor raised under the time rule; three "incompatible" cases (404, bridge max below the app's lowest level, app build below min_app_build); adding keys is not breaking and apps ignore unknown keys; unknown `schema` = incompatible.
- Tests: Origin header on anonymous requests plus an OPTIONS preflight, both without Access-Control-Allow-Origin; the UA log record must be exactly DEBUG; UAs use daily build codes (#92), with a dotted build kept as a pattern case; removed a local-mode network test that could not fail.
- ui/app.py: separate error for a bad bridge-contract api_level; web_build cache key includes inode and ctime.
- CI: a failed handshake check prints the container log.
- Rebased onto origin/main e18198d.
