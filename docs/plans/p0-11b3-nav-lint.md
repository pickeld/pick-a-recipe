# P0-11b PR3 — Enforce the seam in Web UI CI

The repo lints with oxlint 1.79.0 (no `no-restricted-syntax`). Apply the new rules only to `src`. Use this .oxlintrc.json (keep existing plugins/rules):

```json
{
  "$schema": "./node_modules/oxlint/configuration_schema.json",
  "plugins": ["react", "typescript", "oxc"],
  "rules": {
    "react/rules-of-hooks": "error",
    "react/only-export-components": ["warn", { "allowConstantExport": true }]
  },
  "overrides": [
    {
      "files": ["src/**"],
      "rules": {
        "no-restricted-imports": ["error", { "paths": [
          { "name": "react-router-dom", "importNames": ["Link", "NavLink", "useNavigate"], "message": "Use AppLink / appNavigate (lib/native/navigation)" },
          { "name": "react-router", "importNames": ["Link", "NavLink", "useNavigate"], "message": "Use AppLink / appNavigate (lib/native/navigation)" }
        ] }],
        "no-restricted-properties": ["error",
          { "object": "window", "property": "location", "message": "Use the navigation seam." },
          { "object": "window", "property": "history", "message": "Use the navigation seam." },
          { "object": "window", "property": "fetch", "message": "Use the API client." },
          { "object": "window", "property": "navigator", "message": "Use the platform facade." }
        ],
        "no-restricted-globals": ["error", "fetch", "navigator", "location", "history"]
      }
    },
    {
      "files": ["src/lib/native/**", "src/lib/platform.ts", "src/components/app-link.tsx", "src/components/native-navigation-host.tsx", "src/lib/api.ts", "src/main.tsx"],
      "rules": { "no-restricted-imports": "off", "no-restricted-properties": "off", "no-restricted-globals": "off" }
    },
    {
      "files": ["src/i18n.ts", "src/pages/login-page.tsx", "src/pages/shopping-page.tsx"],
      "rules": { "no-restricted-globals": ["error", "fetch", "location", "history"] }
    },
    {
      "files": ["src/lib/push.ts", "src/lib/timer-store.ts", "src/pages/cook-mode-page.tsx", "src/pages/planner-page.tsx", "src/pages/recipe-page.tsx"],
      "rules": { "no-restricted-globals": ["error", "fetch", "location", "history"] }
    }
  ]
}
```
(JSON has no comments: document in FRONTEND_SPEC.md that the third override is **permanent** — language detection, the iOS Safari install check and `navigator.onLine` are not platform capabilities — and the fourth is **TODO(P0-12)**: P0-12 deletes entries as it moves clipboard/wakeLock/vibrate/push into lib/platform.ts. Both relax only bare `navigator`.) Check override precedence actually works in 1.79.0 (later overrides win); adjust the structure if not, and say so.

Inline `// oxlint-disable-next-line <rule> -- <reason>` (JSX: `{/* oxlint-disable-next-line … */}`) right above: recipe-page.tsx `window.location.origin` (share URL; TODO(P0-12)); login-page.tsx full reload after sign-in and setup-page.tsx full reloads/redirects (permanent: a fresh cookie needs a document load; those routes are native_auth/external in parity.yaml); app-sidebar.tsx `NavLink` import (permanent: the sidebar is browser-only, AppShell omits it in app mode). Find the exact current line numbers yourself (grep) — they've moved since the plan.

Change package.json `"lint": "oxlint"` → `"lint": "oxlint --report-unused-disable-directives"`.

**Root href guard**: add `ui/frontend/src/lib/native/no-root-href.test.ts` (node --test; tsconfig.test.json already includes src/lib/native/*.test.ts — verify). Resolve `src` from `import.meta.url`, enumerate `**/*.tsx`, parse each with the `typescript` package already in devDependencies, visit opening and self-closing intrinsic `a` elements only, inspect only their `href`: reject a single-leading-slash string or template head (`href="/x"`, `href={"/x"}`, ``href={`/library/${id}`}``); ignore `//`, fragments, external URLs, dynamic values and component props (e.g. JobCard's `href`). Report sorted `file:line` + destination. Allow exactly app-sidebar.tsx `/logout` and login-page.tsx `/auth/login` (by relative file + exact destination, with server-auth reasons); fail on stale or duplicate allow-list entries.

**Step 6 — shared e2e helpers**: `e2e/nav-pr1/fixtures.ts` and `e2e/nav-pr2/fixtures.ts` both define visit/proposal/toast helpers (`expectProposal`/`expectLinkProposal`/`openToastAction`/`visits` vs `proposesOnce`/`clicksAppLink`/`toastAction`/`visits`). Move one set (PR1's, which has the hardened toast helper) into `e2e/fixtures.ts` and make both spec dirs use it; keep all specs passing.

## Changes from the plan

- Override precedence works as written in oxlint 1.79.0: later overrides win. Dropping any one relaxing override brings back errors in every file it lists, so the structure is unchanged. `src/lib/platform.ts` does not exist yet; its entry waits for P0-12.
- The lint script uses `--report-unused-disable-directives-severity=error`, not `--report-unused-disable-directives`. The plain flag reports a stale directive as a warning and lint still exits 0, so a stale disable would pass CI.
- No JSX disable comment was needed. The `NavLink` ban fires on the import only, so app-sidebar.tsx has one disable above its import line. Six disables in all: one in app-sidebar.tsx, one in login-page.tsx, one in recipe-page.tsx and three in setup-page.tsx.
- The guard also flags `href={'/x'}` and no-substitution templates (``href={`/x`}``). It ignores a template whose head is empty (``href={`${base}/x`}``), a bare `href`, member tags such as `<Foo.a>`, and other intrinsic elements such as `<area>`. A self-test on inline source pins these cases.
- "Duplicate allow-list entries" means two entries with the same file and destination. An allowed destination may appear more than once in its file.
- The shared e2e helpers are imported from `e2e/fixtures.ts` directly; the per-directory fixtures no longer re-export them. PR2's toast cases name the toast by its message ("Added 2 items", "Added 2 items from the plan") and pass `count = 1`, because PR1's `openToastAction` waits for an exact number of mounted toasts. The app-mode toast cases wait for that message instead of the action button before they check the request body.

### After review

- The property ban also covers `globalThis.*` and `self.*` (location, history,
  fetch, navigator) and `document.location`; a probe file with all four forms
  fails lint, the real tree stays clean.
- The root-href scan sees through parentheses, `as`/`satisfies`/`!`, `'/x' + id`
  and both ternary arms.
- FRONTEND_SPEC lists what is allowed on purpose (`<Navigate>`,
  `setSearchParams`), what lint does not catch, the `typeof fetch` type-position
  workaround, that computed server URLs aren't checked, and that P0-12 must
  delete its TODO override entries in the same PR (overrides are not
  stale-checked).
