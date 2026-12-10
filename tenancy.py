"""Which household's data the running code is working on.

A normal install has one household and never touches this: every function
answers with the default paths. A deployment that serves several households
(see ui/extensions.py, the `tenant.resolve` hook) runs each request, job and
thread inside `use(<tenant id>)`, and the kitchen (recipes, shopping, meal
plan, pantry, images) then reads and writes only that tenant's own files under
`$DATA_DIR/tenants/<id>/`.

Fail closed: once `set_strict(True)` is called, kitchen code that runs outside
any `use(...)` raises `TenantRequired` instead of falling back to the default
data, so a thread that forgot to carry its tenant cannot read another
household's recipes. `use(None)` is the explicit way to say "the default data"
(the operator's own).
"""

from __future__ import annotations

import contextvars
import os
import re
from contextlib import contextmanager
from typing import Iterator

from config import DATA_DIR

_UNSET = object()
_current: contextvars.ContextVar = contextvars.ContextVar('par_tenant', default=_UNSET)
_strict = False

# Ids become directory names: no separators, no dots, bounded length.
_ID = re.compile(r'^[A-Za-z0-9_-]{1,64}$')


class TenantRequired(RuntimeError):
    """Kitchen data was asked for with no tenant chosen, in a multi-tenant deployment."""


def valid_id(tenant_id: object) -> bool:
    return isinstance(tenant_id, str) and bool(_ID.match(tenant_id))


def set_strict(flag: bool) -> None:
    global _strict
    _strict = bool(flag)


def is_strict() -> bool:
    return _strict


def current() -> str | None:
    """The tenant id in effect, or None for the default data."""
    value = _current.get()
    if value is _UNSET:
        if _strict:
            raise TenantRequired('no tenant is set for this work')
        return None
    return value


@contextmanager
def use(tenant_id: str | None) -> Iterator[None]:
    """Run the block against `tenant_id`'s data; None means the default data."""
    if tenant_id is not None and not valid_id(tenant_id):
        raise ValueError(f'invalid tenant id {tenant_id!r}')
    token = _current.set(tenant_id)
    try:
        yield
    finally:
        _current.reset(token)


def enter(tenant_id: str | None) -> contextvars.Token:
    """Like `use`, for code that cannot wrap a block (a request's start and end)."""
    if tenant_id is not None and not valid_id(tenant_id):
        raise ValueError(f'invalid tenant id {tenant_id!r}')
    return _current.set(tenant_id)


def leave(token: contextvars.Token) -> None:
    _current.reset(token)


def tenant_dir(tenant_id: str) -> str:
    return os.path.join(DATA_DIR, 'tenants', tenant_id)


def kitchen_db_file(tenant_id: str) -> str:
    return os.path.join(tenant_dir(tenant_id), 'kitchen.db')


def images_dir(tenant_id: str) -> str:
    return os.path.join(tenant_dir(tenant_id), 'images')
