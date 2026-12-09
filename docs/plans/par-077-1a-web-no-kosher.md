# PAR-077 1a: the web app drops kosher

## Goal
"Drop any kosher mentions, this is not just a Jewish app." This PR removes every
kosher feature and string from the web app (`ui/frontend`) only. The server
still sends `kosher` fields and keeps its routes until PR 1b, so the web stops
reading, sending and showing them. No Python, `kitchen/`, `contracts/` or
`mobile/` changes, so no effect on either app (server-delivered contract is
unchanged; the apps wrap the web UI and gain the removal with it).

## Files
- Deleted: `src/lib/kosher.ts`, `src/lib/kosher.test.ts`, `src/components/kitchen/kosher.tsx`.
- Pages: recipe (panel, mutation), library (badge, filter, `kosher` URL/API param, smart rule label), planner (warning), event (notices, dish badge, highlight).
- Libs: `events.ts` (notices, conflicts), `kitchen.ts` (types, `setKosher`, list param), `smart-collections.ts`.
- Locales `en.ts` and `he.ts`: `kosher` block, `smart.rules.kosher`, `events.conflict/unknownDishes/againstExpect/kosherHint`.
- Tests and e2e: `events`, `smart-collections` unit tests; `e2e/events`, `e2e/smart-collections`.

## Decisions
- `kitchen/smart.py` merges a filter over `DEFAULTS`, so a missing `kosher` key is accepted: `toSmartFilter` sends nothing kosher-related.
- A stored smart collection with `kosher` loads and the key is ignored; an old `?kosher=` library URL is ignored and dropped on the next filter write.
- The event preset `expect` field (the kosher tradition) is removed from the web types.
- The Pesach note text in `e2e/events/shared.ts` mirrors a backend preset and stays (1b).

## Tests
`npm run build`, `npm run lint`, `npm test`, `npx playwright test e2e/events e2e/smart-collections`, final grep.

## Changes from the plan
The final grep also matches the one `kosher: 'dairy'` in `smart-collections.test.ts`: the test that a stored rule the web no longer has is ignored needs the key.
