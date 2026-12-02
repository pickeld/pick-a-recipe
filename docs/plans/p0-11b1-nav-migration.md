# P0-11b PR1 — Library, Cook Log, Import, Jobs, Home, Tasks, and SousChef

Both migration PRs keep existing destinations, history behaviour, and click handlers. All migrated visits have the default `advance` action in app mode; none requests `replace` or passes router state. Keep `<Navigate>` for redirects and `useSearchParams`/`setSearchParams` for same-screen query handling. No `AppNavLink`, route, or bridge contract change. Estimate 420–550 changed lines, mostly fixtures and Playwright. Remove the replaced router imports and hook declarations; retain unrelated router hooks. Seam: `AppLink` (src/components/app-link.tsx) and `appNavigate(path, {replace})` (src/lib/native/navigation.ts ~:61).

| Call site (origin/main 2ccdc92) | Change |
|---|---|
| library-page.tsx | `:181` → `<AppLink to="/cook-log">`; `:184` → `<AppLink to="/import">` (keep both `Button asChild`). `:291` → ``appNavigate(`/library/${recipe.id}`)`` after create succeeds. Leave the existing recipe-card AppLink, export anchor, and `:139` setSearchParams alone. |
| cook-log-page.tsx | `:86` → ``<AppLink to={`/library/${r.recipe_id}`}>``; `:107` → same with `e.recipe_id`. Keep styles and `dir`. |
| import-page.tsx | `:62` → ``if (r.ids.length === 1) appNavigate(`/library/${r.ids[0]}`)`` (immediate after commit, not a toast). `:101` → AppLink to the duplicate inside `Badge asChild`. `:247` → appNavigate to the duplicate only when the toast's Open action is clicked. `:250` → ``appNavigate(`/jobs/${job.job_id}`)`` after job creation. Keep: the pipeline starts even when a duplicate toast is offered. |
| job-page.tsx | `:149` → ``appNavigate(`/jobs/${data.job_id}`)``; retry callback deps `[job]`. Delete the `:163–166` render-time navigate branch (App.tsx:56 mounts this only with `:jobId`; `/jobs` hits the wildcard redirect). `:172`, `:178`, `:199` → AppLink to `/`, `/tasks`, `/`. Keep the 404 UI. |
| components/job-card.tsx | `:154` → `<AppLink to={href}>`; keep the documented `href?: string` prop and callers. |
| home-page.tsx | `:44–53`: read `[searchParams] = useSearchParams()` once; keep `session?.shared_url ?? searchParams.get('url') ?? searchParams.get('text') ?? ''` and `auto_start === true` or `auto` in `['1','true','yes']`; preserve the input initializer and one-shot submission guard. `:383`, `:393` → `<AppLink to="/tasks">`. |
| tasks-page.tsx | `:1038` → ``appNavigate(`/jobs/${data.job_id}`)`` after retry; deps `[]`. Keep URL/history ID args, errors, toasts. |
| components/souschef/souschef-chat.tsx | `:33` → AppLink to the candidate; pass the dismissal callback through `AssistantTurn` to picked and extra cards. `:311` → appNavigate to the saved recipe with the same callback, only after save succeeds. |

**SousChef dismissal.** Add an optional `onVisitProposed?: () => void` prop to AppLink and option to `appNavigate`. Invoke it only when `proposeVisit` returns `true`; in AppLink, after `preventDefault()`, and strip it from props forwarded to React Router. In components/souschef/souschef-bubble.tsx (~:17), pass a callback that calls `setOpen(false)` on phones. Keep the pathname-based browser dismissal, desktop behaviour, and conversation state. Not a plain onClick (runs even when the click is modified/cancelled/not accepted). Don't make the panel transient or dismiss unrelated overlays. Add a node test in src/lib/native/navigation.test.ts that the appNavigate callback fires only for a successful post, not browser or transport fallback.

**Fixtures and cases** in `e2e/nav-pr1/` (`app-mode.spec.ts`, `browser.spec.ts`, local fixture module extending e2e/fixtures.ts; the Playwright config's testMatch strings are recursive basename globs, so nested files are discovered without editing shared config). Method-aware routes:
- Library/Cook Log: GET /api/kitchen/{recipes, recipes/:id, tags, collections, cook-log, stats}; POST /api/kitchen/recipes. Cover the two Library toolbar links, create→detail, both Cook Log links, and the recipe-card click.
- Home/Jobs/Tasks: GET /api/{jobs, jobs/:id, history, tasks, recipes}; POST /api/jobs/retry. Seed a queued Home card, a successful history row for both Home Tasks links, a failed job and manageable failed Tasks row, and a 404 job. Cover the card, both Home Tasks links, both Job toolbar links, 404 Go home, both retry flows. `/jobs` redirects without proposing a visit. Browser: query prefill and exactly one auto-start POST.
- Import: GET /api/kitchen/import/sources; POST /api/kitchen/import/{schema,url,commit} and POST /api/jobs. Cover the duplicate badge, single-item commit, pipeline→job, and duplicate toast Open (assert the automatic job proposal first, then the recipe proposal from the toast). Zero/multiple imported ids don't auto-navigate.
- SousChef: GET /api/kitchen/souschef/diets; POST /api/kitchen/souschef/{suggest,invent,save-draft}. Candidate click and successful draft save each propose once, keep the URL, hide the full-screen panel, end with `overlayState {open:false}`. A modified click: no dismissal, no proposal.
Each app-mode case: capture the settled source URL and proposal count, do one action, assert exactly one new `app/visitProposed` with exact `{path, action: 'advance'}` and an unchanged URL; for declarative cases also assert `data-app-link` on the element (the capture interceptor could make a leftover `<Link>` pass). Browser mirrors: a slotted Library link with Back, a retry, Import's toast after the automatic job navigation; assert destination, Back/Forward, and an empty bridge recorder. Keep the original browser/app-mode specs unchanged.

## Changes from the plan

- `SousChefChat` takes the dismissal callback as an optional `onVisitProposed` prop, and the bubble passes `dismissOnPhone`, which calls `setOpen(false)` only on a phone viewport. The pathname-based dismissal stays as it was for the browser.
- In `AppLink`, `onVisitProposed` is a typed prop alongside the Link props and is destructured out before the rest reach React Router, as planned. It runs after `preventDefault()`, only when `proposeVisit` returned `true`.
- The fixture module is `e2e/nav-pr1/fixtures.ts`. It layers a method-aware `MockApi` over `e2e/fixtures.ts` through a second `context.route`, which runs first and falls back to the shared stubs for anything unmatched. It records request bodies, so the retry cases also check that Job sends `{url}` and Tasks sends `{url, history_id}`, and the auto-start case checks the one POST body.
- Pipeline→job is covered inside the duplicate-toast case (the automatic `/jobs/j7` proposal is asserted before the toast's `/library/r1` proposal) rather than as a separate no-duplicate case.
- Sonner stacks the "Sent to the extraction pipeline" toast over the duplicate toast, so the front toast intercepts the Open click. The tests hover the stack first (`openToastAction`) so it expands, as a user's pointer would.
- The modified-click case uses Ctrl/Meta+click on the picked card.
- Browser headings are matched at level 2, because the browser header repeats the page title as an `h1`.
- `npx playwright install --with-deps --only-shell chromium` failed in the sandbox (installing system packages needs root). `npx playwright install --only-shell chromium` succeeded and the suite ran against it.

### After review

- `openToastAction` waits for every toast to mount and retries the hover until
  the target toast reports `data-expanded="true"` (one flake in 150 runs before).
- Import clears its URL field before proposing the pipeline job, so a second
  tap on the still-mounted screen in app mode cannot resubmit the link.
- The Library create case asserts the editor dialog closes.
- Unused `sent` re-export dropped from the nav-pr1 fixtures.
- Notes: toasts raised just before a proposal stay in the source WebView
  (P0-12 owns the hidden-toast route); the phone-only SousChef dismissal and
  the modified-click positive path are not covered by e2e yet.
