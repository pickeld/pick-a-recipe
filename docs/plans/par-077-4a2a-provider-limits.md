# PAR-077 step 4a2a: deadlines and request budgets at the I/O boundary (backend only)

Stacked on 4a1b2 (`par-077-4a1b2-facts-carry`). The next branches, 4a2b1 (`par-077-4a2b1-grounding-core`) and
4a2b2 (`par-077-4a2b2-grounding-wiring`), add the grounding call; photo and PDF imports wait for it synchronously, so its time limit has to hold at
every request, not only between steps. This branch is that plumbing. Without a deadline nothing changes: every
current caller keeps its behavior.

## Approach

1. `AiSession` takes a deadline (`time.monotonic()`): `complete_json(deadline=...)` and
   `run_tools(deadline=...)` (the latter existed for turns only).
   - No request starts after it, and each request may take only the time left: OpenAI, OpenAI-compatible and
     Anthropic clients get `with_options(timeout=<left>, max_retries=0)` per request (the SDK's own retries
     would outlast the timeout); Gemini, which has no per-client options, gets `http_options.timeout` in each
     request's config.
   - A structured answer that arrives after the deadline raises `DeadlineExceeded`; it is never returned, and
     a fallback model that gave it is neither kept on the session nor written back to settings.
   - Under a deadline the SDK's HTTP client follows no redirect (`AiSession._http_client`): a redirect is a
     second request the time left was never computed for, and it comes back as an error.
   - Transient retries (503, 429) stay, but a back-off that would end past the deadline raises
     `DeadlineExceeded` instead of sleeping, and no model fallback starts after it
     (`llm_resilience._call_with_transient_retry`, `call_with_model_fallback`).
2. Tool loops check the deadline before every tool dispatch, not only before each model turn. Calls not run are
   summed up in one last record (`{"error": "out of time", "not_run": N}`), like calls over `max_calls`. A turn
   that fails once the deadline has passed (an SDK timeout) ends the loop with the calls already made.
3. Lookups: `chef_tools.ToolRun` takes its caps (`max_calls`, `max_lookups`) and a deadline as arguments; a
   lookup carries the absolute deadline down to the HTTP request, and none starts after it.
4. Open Food Facts: `nutrition._search_open_food_facts(food, deadline=...)` passes the deadline to
   `url_safety.safe_get(deadline=...)`, which checks it again after the DNS resolution, sends nothing once it
   has passed (`requests.Timeout`) and clamps the request's timeout (at most Open Food Facts' own 8 s) to what
   remains. Exactly one GET per budgeted search: no adapter retries
   (`create_http_session(retries=0)`) and no redirects (`url_safety.safe_get(max_redirects=0)`). The budget
   (`_SearchBudget`, 10 a minute) counts searches, so anything more would be requests it never counted.

## Parity

Server-only. No `contracts/**`, bridge, `parity.yaml` or app-facing route changes, so no `mobile-impact`
trigger. Both apps are unaffected.

## Tests

`tests/test_provider_limits.py`, on a fake clock with fake SDK clients and the HTTP layer under `safe_get`
mocked to count GETs: no tool call starts after the deadline (12 lookups of 8 s, 60 s left: 8 run), no turn
starts after it, each turn and each structured request gets the time left with no SDK retries, a failed turn
at the deadline keeps the calls made, a lookup carries the deadline, an answer at 140 s against 90 s raises,
no request starts past the deadline, nothing changes without one, transient retries fit inside it, a late
fallback model is not persisted (helper and session), an OpenAI or OpenAI-compatible call through the real SDK
on a mock transport follows no 307, a GET after 2 s of DNS gets only the 3 s left and none is sent with 1 s
left, Gemini's HTTP timeout, and one GET per budgeted Open Food Facts search (redirect answered, 11 searches:
10 GETs) with the time left as its timeout.

## Changes from the plan

Split out of 4a2 (`par-077-4a2-ingredient-grounding`) for PR size, with these review findings:

- The deadline was checked only before each model turn: in a clock simulation nine lookups started after the
  60 s cutoff and a structured answer was accepted at 140 s. It is checked before every dispatch and request,
  passed as each request's timeout, and a late answer is rejected (points 1 and 2).
- Transient retries could sleep past the deadline; they fit inside it now (point 1).
- `safe_get` followed redirects for Open Food Facts, so 10 budgeted searches made 20 GETs. Redirects are off for
  that endpoint (point 4).

Third review:

- The GET was dispatched after DNS pinning with a timeout computed before it (1 s left, 2 s of DNS, still sent).
  The absolute deadline reaches `safe_get`, which rechecks it after resolution (point 4).
- An OpenAI-compatible SDK redirect sent a second request after the deadline. Redirects are off for
  deadline-bound provider calls (point 1).
- A fallback model that answered late was rejected but still persisted as the configured and session model.
  The deadline is checked before any of that (point 1).

Final check: Gemini still followed a redirect under a deadline, because its SDK built its own HTTP
client. The Gemini client now gets ours (redirects followed as before, except under a deadline),
tested with the real SDK against a 307 both ways.
