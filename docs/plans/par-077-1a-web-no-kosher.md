# PAR-077 1a: the web app drops kosher

## Goal
"Drop any kosher mentions, this is not just a Jewish app." This PR removes every
kosher feature and string from the web app (`ui/frontend`) only. The server
still sends `kosher` fields and keeps its routes until PR 1b, so the web stops
reading, sending and showing them. No Python, `kitchen/`, `contracts/` or
`mobile/` changes beyond the two noted below. Both apps receive the UI change
through their WebViews; no native code or contract changes are needed.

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
- The Pesach note text in `e2e/events/shared.ts` mirrors the backend preset (see Changes from the plan).

## Tests
`npm run build`, `npm run lint`, `npm test`, `npx playwright test e2e/events e2e/smart-collections`, final grep.

## Changes from the plan
The final grep also matches the one `kosher: 'dairy'` in `smart-collections.test.ts`: the test that a stored rule the web no longer has is ignored needs the key.

After review, two small server changes moved into this PR so it can ship alone:
- `kitchen/smart.py` no longer applies a stored `kosher` rule, to the list or to
  the count. Otherwise an old smart collection would show "no rules" while still
  hiding recipes. Test: `test_a_stored_kosher_rule_no_longer_narrows_the_collection`.
- The Pesach preset note (`kitchen/events.py`) no longer says "kosher":
  "Check chametz: no dish or ingredient may contain chametz." The e2e mirror follows.

The e2e mocks keep the server's old `kosher` and `kosher_check` fields, and new
browser cases check that an old `?kosher=` link is dropped and that a meat and
dairy menu shows no warning or badge.
