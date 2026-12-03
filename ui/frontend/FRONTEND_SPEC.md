# Frontend Spec — Pick-a-Recipe React SPA

Single source of truth for everyone working in `ui/frontend`. Read this before touching code.

## Stack

- **Vite + React 19 + TypeScript** (strict, `erasableSyntaxOnly`, no unused locals/params)
- **Tailwind CSS v4** (`@import "tailwindcss"` in `src/index.css`; NO tailwind.config file)
- **shadcn/ui**, style `radix-nova` (Lucide icons, Geist font). Components live in `src/components/ui/*` — installed via CLI, never hand-edited
- **TanStack Query** (`@tanstack/react-query`) for all server state; **socket events invalidate queries**
- **React Router v7** (`BrowserRouter`) — `src/App.tsx` declares the routes; `contracts/parity.yaml` at the repo root says how the native apps present each one, and `tests/test_parity_contract.py` keeps the two in step
- **sonner** toasts (`toast.success/error` from `'sonner'`)
- **socket.io-client** singleton via `@/lib/socket`

## Hard conventions

1. **Named exports only** for pages/components you author (`export function HomePage()`).
2. **No default exports**, no `React.FC`, no forwardRef (shadcn primitives already handle refs).
3. **No type suppression**: never `as any`, `@ts-ignore`, `@ts-expect-error`.
4. **No comments** unless truly load-bearing (type-system workarounds, non-obvious protocol details).
5. **Dark mode first**: respect tokens via Tailwind classes (`bg-card`, `text-muted-foreground`, …). Never hardcode hex colors. Light mode must look right too.
6. **All colors/spacing via design tokens.** Radius via `rounded-lg/xl` etc.
7. Data fetching through `api.*` from `@/lib/api`. Never raw `fetch`.
8. Real-time through `useSocketEvent` / `useJobRoom` from `@/lib/socket`.
9. Query invalidation over manual cache mutation. On socket events, call `queryClient.invalidateQueries({queryKey: [...]})`.
10. Navigation through the app seam: `AppLink` (`@/components/app-link`) for links, `appNavigate` (`@/lib/native/navigation`) in handlers. In the native apps these propose a visit to the shell instead of moving the WebView.
11. In the native apps every tab is its own WebView, and each one gets every socket event. A toast for a socket event goes to the app's `toast.show` under a stable key when `hasNativeToast()` (`@/lib/platform`), with sonner otherwise; a dialog a socket event opens waits for `usePageVisible()` (`@/hooks/use-page-visible`).
12. **Modal routes** (`presentation: modal` in `contracts/parity.yaml`, e.g. `/library/:recipeId/edit`) are a child path of the screen they open over. Open one with `<AppLink to=… state={over(location)}>` (`@/lib/modal-route`) and wrap its page in `RouteDialog` (`@/components/route-dialog`). The browser shows it as a dialog over that screen (App.tsx declares it again in the second `Routes` block), a direct load shows it as a page, and the app shows the page in a native sheet. Closing proposes a `pop` in the app from bridge level 2 (a replace with the parent below it), which dismisses the sheet; ADR 0001 section 5, "Modal routes", has the native rule.

## Navigation seam lint

`npm run lint` enforces convention 10 over `src` (`.oxlintrc.json` overrides; later overrides win):

- **Banned everywhere**: `Link`, `NavLink` and `useNavigate` from `react-router-dom` / `react-router`; `location`, `history`, `fetch` and `navigator` on `window`, `globalThis` and `self`, and `document.location`; bare `fetch`, `navigator`, `location`, `history`. A local binding of the same name (`const location = useLocation()`) is fine. In a type position write `typeof window.fetch` or use the `Navigator` interface: bare `typeof fetch` is flagged.
- **Allowed on purpose**: `<Navigate>` (redirects, with `replace`) and `useSearchParams`/`setSearchParams` (same-screen query rewrites) are not visits. A `<Navigate>` that is a real move to another screen should be `appNavigate` instead; lint does not catch it.
- **Not caught** (reviews must): aliases such as `const w = window; w.location`, `top`/`parent`/`frames.location`, `document.defaultView.location`, `Reflect.get(window, 'location')`, `window.open('/x')`, and dynamic `import()`/`require` of the router packages.
- **Exempt (the seam itself)**: `src/lib/native/**`, `src/lib/platform.ts`, `app-link.tsx`, `native-navigation-host.tsx`, `src/lib/api.ts`, `src/main.tsx`.
- **Bare `navigator`, permanent**: `src/i18n.ts`, `login-page.tsx`, `shopping-page.tsx`. Language detection, the iOS Safari install check and `navigator.onLine` are not platform capabilities.
- **Bare `navigator`, TODO(P0-12)**: `src/lib/push.ts`. P0-12 removes the entry when it moves push into `src/lib/platform.ts`.

Both `navigator` overrides relax only bare `navigator`. Override entries are not stale-checked: a P0-12 PR that moves code into the facade must delete the file's TODO entry in the same PR. Any other exception is an inline `// oxlint-disable-next-line <rule> -- <reason>` on the line above (JSX: `{/* … */}`). Lint fails on a disable that no longer suppresses anything.

`src/lib/native/no-root-href.test.ts` (`npm test`) rejects a root-relative `href` on a plain `<a>` (`href="/x"`, ``href={`/library/${id}`}``): it loads a document and bypasses the seam. It also sees through parentheses, `as`/`satisfies`, `'/x' + id` and both ternary arms, but not constants, spreads, `createElement` or `.ts` files. Its allow-list holds the literal server routes that need a full load (`/logout`, `/auth/login`); stale or duplicate entries fail it. Computed server URLs (`kitchen.exportUrl()`, `kitchen.libraryExportUrl()`) are dynamic and not checked.

## Contract gotchas (from ui/app.py — do not "fix" these)

- Socket transition events are **dynamic**: `job_running`, `job_awaiting_approval`, `job_uploading`, `job_completed`, `job_failed`, `job_cancelled`, `job_expired` — payloads `{job_id, status, previous_status, reason}`.
- Completion event is **`job_complete`** (not `job_completed`) with `{job_id, recipe, llm_tokens_used}`.
- Config values are **string booleans** (`"true"`/`"false"`) — coerce with `=== 'true'`.
- `recipe_data.recipeIngredients` = structured objects (plural key); `recipeIngredient` = flat strings (singular key). Both exist.
- Thumbnails: prefer base64 `thumbnail_data` / `image_data` fields (`data:image/jpeg;base64,...` prefix needed when rendering). `thumbnail_path` is unreliable after restarts.
- `job.queue_position` present only while `queued`; `pending_upload_id` only while `awaiting_approval`.

## Behavior sources (port faithfully, restyle freely)

| New page | Port behavior from |
|---|---|
| `src/pages/login-page.tsx` | `ui/templates/login.html` |
| `src/pages/home-page.tsx` | `ui/templates/index.html` + `ui/static/js/main.js` |
| `src/pages/job-page.tsx` | `ui/templates/job.html` + `ui/static/js/job-page.js` |
| `src/pages/tasks-page.tsx` | `ui/templates/tasks.html` + `ui/static/js/tasks.js` |
| `src/pages/settings-page.tsx` | `ui/templates/settings.html` (+ its inline script) |

Read those files before implementing. Preserve every user-visible capability (batch input limits of 50, polling fallbacks, confirm flows, admin-only controls, share-target auto-start via `sessionStorage` handoff, PWA install prompt on login page).

## Shared components (owned by the home-page task)

- `src/components/job-card.tsx` → `<JobCard job={Job} onCancel={(id)=>void} href?: string />`
  Pipeline stage tracker (7 stages: info→download→transcribe→visual→image→evaluate→upload), Progress bar, queue-position Badge, status Badge variants (queued=secondary, running=default, awaiting_approval=warning-ish outline amber, uploading=default, failed=destructive, cancelled/expired=outline muted, completed=success-ish emerald), error Alert when failed, cancel Button (destructive-outline) while cancellable, optional link to `/jobs/:id`.
- `src/components/recipe-view.tsx` → `<RecipeView recipe={RecipeData} />`
  Name, description, meta row (yield/prep/cook/total from ISO-8601 durations), two-column ingredients (structured `recipeIngredients` fallback `recipeIngredient`) + numbered instructions (handle string | HowToStep | HowToSection), nutrition chips if present, category/cuisine/keyword badges.
- `src/components/image-picker.tsx` → `<ImagePicker images={CandidateImage[]} value={number} onChange={(i)=>void} />`
  Selectable candidate-image grid with best-image highlight ring.

Tasks/home pages MUST reuse these instead of re-implementing.

## UX bar (shadcn aesthetic)

- Cards with `CardHeader/CardContent`; forms with `Label`+`Input`; actions as `Button` variants; destructive confirmations via `AlertDialog` (never browser `confirm`); dropdown kebab menus via `DropdownMenu`; empty states with icon + muted text; loading via `Skeleton`.
- Responsive: usable at 375px. Sidebar collapses via built-in `SidebarTrigger`.
- Toast feedback on every mutating action (success + failure), including bulk ops summary counts.
