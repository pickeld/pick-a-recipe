# P0-12 PR 1b — External links

Stacked on PR 1 (`feat/p0-12a1-platform-facade`, plan in `p0-12a-platform-facade.md`), which split this out after review.

**Contract.** `browser.open` with `{url}` (api_level stays 1, not yet shipped). Native opens the link outside the WebView and replies `{ok: true}` once it is presenting.

**Facade.** `platform.openExternal(url)` accepts only http(s), sends `browser.open`, and resolves on a matching `{ok: true}`. Anything else (no `browser` component, no bridge, the 5 s timeout, a refusal, or the browser itself) rejects with `openFailed`. It never calls `window.open`: in the app, Android's WebView (`supportMultipleWindows = false`) would load the link in the signed-in WebView itself, and iOS returns `null`, so the only advice left would be "allow pop-ups", which an app cannot do. Browser pages have no caller; they keep a plain `target="_blank"` anchor.

**`ExternalLink`.** A `target="_blank" rel="noopener noreferrer"` anchor. In app mode a plain click on a resolved http(s) href calls `platform.openExternal`; modified clicks and other schemes (`mailto:` and so on) pass through untouched. If the open fails, it copies the link and says "Link copied. Open it in your browser." (`platform.linkCopied`), or "The link could not open." (`platform.openFailed`) if the copy fails too. Both strings are in en and he.

**Call sites.** Every external `_blank` anchor: recipe and shared-recipe source links, the two settings hints (Open Food Facts, yt-dlp cookies), the task modal's source URL, and the AI provider and AI task key links.

**Tests.** Node: http(s) only; native `ok` opens and a refusal is `openFailed`; app mode with components declared but no `browser`, a silent shell, and the browser all reject without calling `window.open`. Playwright app mode: the recipe's source link sends `browser.open` with the URL, and the page neither navigates nor opens a popup.

**PR note (for the PR body later):** future shells implement `browser.open`; `mobile-impact:none` until a shell ships.
