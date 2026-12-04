"""Rate limit for /api/health?probe=1.

A probe makes the server call yt-dlp's upstream and the AI provider, so even
an admin may start at most one every PER_ADMIN_SECONDS, and all admins
together at most GLOBAL_LIMIT per GLOBAL_WINDOW seconds. State is in memory,
per process, which is enough for one gunicorn/Flask worker per container.
"""

import threading
import time
from collections import deque

PER_ADMIN_SECONDS = 10.0
GLOBAL_LIMIT = 6
GLOBAL_WINDOW = 60.0

_lock = threading.Lock()
_last_by_admin: dict[str, float] = {}
_recent: deque[float] = deque()


def acquire(admin: str) -> float:
    """0.0 and count the probe when allowed; else the seconds to wait."""
    with _lock:
        now = time.monotonic()
        while _recent and now - _recent[0] >= GLOBAL_WINDOW:
            _recent.popleft()
        for key, at in list(_last_by_admin.items()):
            if now - at >= PER_ADMIN_SECONDS:
                del _last_by_admin[key]
        wait = 0.0
        last = _last_by_admin.get(admin)
        if last is not None:
            wait = PER_ADMIN_SECONDS - (now - last)
        if len(_recent) >= GLOBAL_LIMIT:
            wait = max(wait, GLOBAL_WINDOW - (now - _recent[0]))
        if wait > 0:
            return wait
        _last_by_admin[admin] = now
        _recent.append(now)
        return 0.0


def reset() -> None:
    """Tests only."""
    with _lock:
        _last_by_admin.clear()
        _recent.clear()
