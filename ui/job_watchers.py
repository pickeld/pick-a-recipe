"""Sockets watching another account's job, re-checked before every emit.

A socket joins job_<id> once subscribe_job has checked who it is. The job's
owner also gets every event through user_<owner>, so job_<id> carries events
to other accounts only for an admin watching someone else's job. That
admin's role can end while the socket stays open: an OIDC role a day past its
last sign-in, a removal from the admin group, a demotion by another admin.
So each emit to a job room first takes out the watchers that are no longer
admins (`prune`).

The registry is per process, like Socket.IO's own rooms: the server runs as
one process in threading mode with no message queue.
"""

import threading
from typing import Callable, Dict

_lock = threading.Lock()
_watchers: Dict[str, Dict[str, str]] = {}  # room -> {sid: username}


def watch(room: str, sid: str, username: str) -> None:
    with _lock:
        _watchers.setdefault(room, {})[sid] = username


def unwatch(room: str, sid: str) -> None:
    with _lock:
        members = _watchers.get(room)
        if members is None:
            return
        members.pop(sid, None)
        if not members:
            del _watchers[room]


def forget_sid(sid: str) -> None:
    """Drop a disconnected socket from every room it watched."""
    with _lock:
        for room in list(_watchers):
            members = _watchers[room]
            members.pop(sid, None)
            if not members:
                del _watchers[room]


def prune(room: str, still_admin: Callable[[str], bool],
          leave: Callable[[str, str], None]) -> None:
    """Remove from `room` every watcher whose account is no longer an admin.

    Fails closed: a role lookup that raises counts as not an admin.
    """
    with _lock:
        members = dict(_watchers.get(room, {}))
    verdicts: Dict[str, bool] = {}
    for sid, username in members.items():
        if username not in verdicts:
            try:
                verdicts[username] = bool(still_admin(username))
            except Exception:
                verdicts[username] = False
        if verdicts[username]:
            continue
        try:
            leave(sid, room)
        finally:
            unwatch(room, sid)
