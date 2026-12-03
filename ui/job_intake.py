"""Duplicate and rate guards for POST /api/jobs (PAR-068).

Idempotency: a client may send an ``Idempotency-Key`` header. A second request
from the same user with the same key, within _KEY_TTL, gets the first one's
answer instead of queueing the import again. The native share screen relies on
this: when the job was queued but the response was lost, its retry would
otherwise import the recipe twice. A request that arrives while the first is
still being handled waits for it rather than racing it.

Keys are scoped to the account's immutable id (users.account_uid), not its
username, so a username freed by a deletion and taken again cannot read the
old account's answers.

Rate: each user may queue at most _RATE_LIMIT jobs per _RATE_WINDOW through
this endpoint. Only queued jobs count (record_start), not refused or failed
requests, and not replays. The state is one entry per account that queued a
job in the last minute, so it is bounded by the number of accounts.

Held in memory, like login_throttle: this app runs as a single process, and a
restart forgetting keys or counters is acceptable.
"""

from __future__ import annotations

import re
import threading
import time
from collections import deque

_KEY_TTL = 600.0
_KEY_RE = re.compile(r'^[A-Za-z0-9_-]{8,128}$')
_MAX_KEYS = 10_000

_RATE_LIMIT = 30
_RATE_WINDOW = 60.0

_lock = threading.Lock()
# (user, key) -> [expires_at, response or None while in flight, Event]
_keys: dict[tuple[str, str], list] = {}
_starts: dict[str, deque] = {}


def valid_key(key: str) -> bool:
    return bool(_KEY_RE.match(key))


def _prune(now: float) -> None:
    """Called under _lock."""
    for slot, entry in list(_keys.items()):
        if entry[0] <= now and entry[1] is not None:
            del _keys[slot]
    for user, starts in list(_starts.items()):
        while starts and now - starts[0] >= _RATE_WINDOW:
            starts.popleft()
        if not starts:
            del _starts[user]


def claim(user: str, key: str, wait: float = 30.0) -> tuple[str, object]:
    """('new', None): handle it, then call finish() or release().
    ('replay', response): the earlier answer for this key.
    ('busy', None): the first request for this key is still running after `wait`.
    ('full', None): too many live keys to remember another; refuse the request
    rather than serve it without the replay guarantee.
    """
    slot = (user, key)
    with _lock:
        now = time.monotonic()
        _prune(now)
        entry = _keys.get(slot)
        if entry is None:
            if len(_keys) >= _MAX_KEYS:
                return 'full', None
            _keys[slot] = [now + _KEY_TTL, None, threading.Event()]
            return 'new', None
        if entry[1] is not None:
            return 'replay', entry[1]
        done = entry[2]
    if not done.wait(wait):
        return 'busy', None
    with _lock:
        entry = _keys.get(slot)
        if entry is not None and entry[1] is not None:
            return 'replay', entry[1]
    # The first request failed and released the key: this one goes ahead.
    return claim(user, key, wait=0)


def finish(user: str, key: str, response: object) -> None:
    """Remember the answer for a key claimed with claim()."""
    with _lock:
        entry = _keys.get((user, key))
        if entry is not None and entry[1] is None:
            entry[0] = time.monotonic() + _KEY_TTL
            entry[1] = response
            entry[2].set()


def release(user: str, key: str) -> None:
    """Forget a claimed key whose request did not queue a job, so a retry may."""
    with _lock:
        entry = _keys.get((user, key))
        if entry is not None and entry[1] is None:
            del _keys[(user, key)]
            entry[2].set()


def rate_retry_after(user: str) -> float:
    """0.0 when the user is under the limit; else seconds to wait. Counts nothing."""
    with _lock:
        now = time.monotonic()
        _prune(now)
        starts = _starts.get(user)
        if starts and len(starts) >= _RATE_LIMIT:
            return max(1.0, _RATE_WINDOW - (now - starts[0]))
        return 0.0


def record_start(user: str) -> None:
    """Count one queued job against the user's limit."""
    with _lock:
        _starts.setdefault(user, deque()).append(time.monotonic())


def reset() -> None:
    """Tests only."""
    with _lock:
        _keys.clear()
        _starts.clear()
