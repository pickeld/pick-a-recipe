# P0-11b PR2 — Recipe, Cook Mode, Planner, and Shopping

Keep existing destinations, history behaviour and click handlers; every migrated visit is the default `advance` in app mode; no `replace`, no router state, no contract change. Seam: `AppLink` (src/components/app-link.tsx) and `appNavigate(path, {replace})` (src/lib/native/navigation.ts). Estimate 220–340 changed lines.

| Call site (origin/main 2ccdc92) | Change |
|---|---|
| recipe-page.tsx | `:225` toast callback → `() => appNavigate('/shopping')`; `:259` → `<AppLink to="/library">`; `:263` → ``<AppLink to={`/library/${recipe.id}/cook?servings=${target}`}>`` (keep both `Button asChild`). `:516` → `appNavigate('/library')` after delete and invalidation. Don't change share or export anchors. |
| cook-mode-page.tsx | `:89` Escape → ``appNavigate(`/library/${recipeId}`)``; effect deps become `[dir, go, recipeId]` (registration/cleanup unchanged). `:108` → ``appNavigate(`/library/${recipe.id}`)`` after mark-cooked succeeds. `:129` exit and `:153` finished Back → slotted AppLinks to the same detail path, without adding `?servings=`. |
| planner-page.tsx | `:64` recipe-entry link → AppLink; keep `onPointerDown={(e) => e.stopPropagation()}` so following the link doesn't start a drag. `:324` toast callback → `() => appNavigate('/shopping')`. |
| shopping-page.tsx | `:275` empty-state link → `<AppLink to="/planner">`. |

**Fixtures and cases** in `e2e/nav-pr2/` (`app-mode.spec.ts`, `browser.spec.ts`, a local fixture module extending e2e/fixtures.ts; nested files are discovered by the existing testMatch globs). Seed a typed recipe detail with `share_links`, a base serving count, ingredients and a step with `ingredient_refs`/`timers`; use GET /api/kitchen/recipes/:id for detail and cook. Add GET /api/kitchen/plan with an entry in the requested week, GET /api/kitchen/shopping/lists and GET /api/kitchen/shopping with a valid empty payload. Stub POST /api/kitchen/recipes/:id/cooked, DELETE /api/kitchen/recipes/:id, POST /api/kitchen/shopping/generate (distinguish the planner date-range and recipe-id bodies). Check the real endpoint paths in src/lib/kitchen.ts.

Test all ten call sites in app mode: Recipe's Library link, Cook link with exact `?servings=`, shopping toast and confirmed delete; Cook's exit icon, Escape, finished Back and mark-cooked; Planner's recipe link and shopping toast; Shopping's empty-state Planner link. Drive Cook to the finished screen with the real step control. For shopping generation, the mutation alone proposes no visit; clicking the toast does. Each app-mode case: capture the settled source URL and proposal count, do one action, assert exactly one new `app/visitProposed` with exact `{path, action: 'advance'}` and an unchanged URL; for declarative cases also assert `data-app-link`. Browser mirrors: Cook entry/exit and history, a shopping toast, confirmed delete; Cook's detail request sees the serving value and exit pushes the detail URL; empty bridge recorder.

## Changes from the plan

- The fixtures are plain objects, not typed against `src/lib/kitchen.ts`. `tsconfig.test.json` (nodenext, no `@/` paths) cannot load that module, and adding the alias pulls in `api.ts` and its extensionless imports. The shapes follow `Recipe`, `PlanResponse` and `ShoppingPayload`, and the pages render them.
- The recipe stub returns the same body for any `servings`. App mode checks the Cook link with the base count (`?servings=4`). The browser case raises it to 5 with the real stepper and checks the link, the cook page's detail request and the URL.
- The seeded recipe has one step, so the real step control is the Finish button.
- The local fixture also stubs GET /api/kitchen/collections, so the recipe page doesn't log a 404. An auto `calls` fixture records kitchen requests, so cases can assert request bodies (both generate bodies, `{servings}` on cooked, one DELETE). Shopping lists come from the base fixture's empty `lists`.
- The planner stub dates its entry on the requested `start`, so it lands in the visible week.
- Toast actions are located inside Sonner's notifications region, because the browser sidebar also has a "Shopping list" button.
- The browser history check exits Cook to the detail URL, then goes back twice: first to the cook URL, then to the original detail.
- Against origin/main's pages, all 11 app-mode cases fail and the 3 browser mirrors pass.
- `npx playwright install --with-deps` could not install system packages in the sandbox (sudo needs a password). The Chromium headless shell was already cached, so the suite ran.

### After review

- The browser servings case counts only the requests cook mode makes (the
  detail page refetches with `?servings=5` on its own, which made the old
  assertion pass even if cook mode ignored the parameter).
- New app-mode cases pin the order: a held DELETE proposes nothing until the
  server answers, and a failed mark-cooked shows its error and proposes
  nothing. Both fail if `appNavigate` moves above the `await`.
- The planner generate case asserts the whole list of request bodies, so a
  duplicate generate call fails.
- Follow-ups, not in this PR: share the nav-pr1 / nav-pr2 e2e helpers in
  e2e/fixtures.ts (P0-11b PR3); Escape that closes cook mode's ingredients
  sheet also leaves cook mode (pre-existing on main: `onKey` should return on
  `e.defaultPrevented`).
