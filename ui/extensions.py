"""Extension loader: lets a separate package add behaviour without forking.

A deployment lists importable modules in `PAR_EXTENSIONS` (comma separated).
Each module must define `init_app(app, hooks)`. `app` is the Flask app, to
register blueprints on; `hooks` is the shared `Hooks` registry, to subscribe
callbacks. `app.extensions['par']` is a `Services` object with the few calls
an extension needs from the app (`sign_in`). With the variable unset nothing is imported and every hook point is
a no-op, so a self-hosted install behaves exactly as without this file.

The public project ships no extension. Anything that needs this (accounts,
billing, tenancy) lives outside this repository.

A listed module that cannot be imported, or has no `init_app`, stops startup.
Skipping it would leave a deployment running without the limits it relies on.
"""

import importlib
import logging
import os
from collections.abc import Callable
from typing import Any

logger = logging.getLogger(__name__)

# Hook points the app calls (keyword payloads):
#   job.admit(user, url, kind)          before a job is created; kind is 'url' or
#                                       'upload' (url is None before an upload
#                                       arrives). Raise JobRefused to refuse.
#   job.measured(job_id, user, kind, seconds)
#                                       once the length is known and before the
#                                       costly work; kind is 'video' or 'page',
#                                       seconds None when unknown (always for a
#                                       page). Raise JobRefused to fail the job.
#   tenant.resolve(username)            which tenant a signed-in account's data
#                                       belongs to: return an id (letters,
#                                       digits, - and _, up to 64) or None for
#                                       the default data. Any callback for this
#                                       hook makes the kitchen fail closed (see
#                                       tenancy.py). Use `first`, not `emit`.
#   job.ended(job_id, status)           a job reached completed, failed,
#                                       cancelled or expired. May fire more than
#                                       once for one job: handle it idempotently.

ENV_VAR = 'PAR_EXTENSIONS'


class ExtensionError(RuntimeError):
    """A configured extension could not be loaded."""


class JobRefused(Exception):
    """Raised by a `job.admit` or `job.measured` callback to refuse an import.

    `message` is shown to the person; `code` is what a client branches on.
    """

    def __init__(self, message: str, *, code: str = 'refused', status: int = 402,
                 retry_after: int | None = None) -> None:
        super().__init__(message)
        self.message, self.code, self.status, self.retry_after = message, code, status, retry_after


class Hooks:
    """Named callback lists. Hook points call `emit`, `notify` or `first`.

    Names are plain strings owned by the code that calls them, so a hook point
    can be added without touching this class. Callbacks run in registration
    order. An exception from a callback propagates to the hook point, which
    decides whether it is fatal.
    """

    def __init__(self) -> None:
        self._callbacks: dict[str, list[Callable[..., Any]]] = {}

    def on(self, name: str, callback: Callable[..., Any]) -> None:
        if not callable(callback):
            raise TypeError(f'hook {name!r}: callback is not callable')
        self._callbacks.setdefault(name, []).append(callback)

    def has(self, name: str) -> bool:
        return bool(self._callbacks.get(name))

    def emit(self, name: str, **payload: Any) -> None:
        """Call every callback for `name` with the payload as keywords."""
        for callback in list(self._callbacks.get(name, ())):
            callback(**payload)

    def notify(self, name: str, **payload: Any) -> None:
        """Like `emit`, for events that report something already done.

        A callback that raises is logged and the rest still run: the caller is
        in the middle of finishing a job and must not fail because of it.
        """
        for callback in list(self._callbacks.get(name, ())):
            try:
                callback(**payload)
            except Exception:
                logger.exception('extension hook %s failed', name)

    def first(self, name: str, **payload: Any) -> Any:
        """Return the first answer that is not None, or None.

        Later callbacks do not run once one answers, so an answer is a veto.
        """
        for callback in list(self._callbacks.get(name, ())):
            answer = callback(**payload)
            if answer is not None:
                return answer
        return None


hooks = Hooks()


class Services:
    """What the app lends an extension, at `app.extensions['par']`.

    Kept to the few calls an extension cannot make without reaching into the
    app's private functions, so those can change without breaking it.
    """

    def __init__(self, *, sign_in: Callable[..., dict]) -> None:
        self.sign_in = sign_in
        # What an extension adds that clients should know about, reported by
        # /api/auth/status. `email_auth`: it serves the email code sign-in at
        # /cloud/auth/request and /cloud/auth/verify (the login page shows it).
        self.features: dict[str, bool] = {}


def configured_modules(raw: str | None = None) -> list[str]:
    """Module names from `PAR_EXTENSIONS`, in order, without blanks or repeats."""
    if raw is None:
        raw = os.environ.get(ENV_VAR, '')
    names: list[str] = []
    for part in raw.split(','):
        name = part.strip()
        if name and name not in names:
            names.append(name)
    return names


def load_extensions(app, registry: Hooks | None = None, modules: list[str] | None = None) -> list[str]:
    """Import each configured module and call its `init_app(app, hooks)`.

    Returns the names loaded. Call it once, after the app's own routes and
    before the SPA catch-all route, so an extension's routes win over the
    catch-all while the app's explicit routes keep precedence.
    """
    registry = hooks if registry is None else registry
    names = configured_modules() if modules is None else modules
    loaded: list[str] = []
    for name in names:
        try:
            module = importlib.import_module(name)
        except Exception as exc:
            raise ExtensionError(f'{ENV_VAR}: cannot import {name!r}: {exc}') from exc
        init = getattr(module, 'init_app', None)
        if not callable(init):
            raise ExtensionError(f'{ENV_VAR}: {name!r} has no init_app(app, hooks)')
        init(app, registry)
        loaded.append(name)
        logger.info('extension loaded: %s', name)
    return loaded
