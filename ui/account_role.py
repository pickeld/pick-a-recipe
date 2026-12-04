"""Whether an account administers the instance right now.

The one rule every sign-in path applies: cookie sessions, app-handed-off
WebView sessions and Bearer tokens all read the role from the users row
through `is_admin`, never from a cookie or a token.

Local mode: `users.is_admin` is the role, set by an admin in this app.

OIDC mode: the identity provider is the authority, and the row only records
what it said at the last sign-in (`upsert_oidc_user` writes `is_admin` and
`role_checked_at`). That record is trusted for ROLE_TTL_SECONDS. After that
the account counts as a plain user until its next OIDC sign-in re-reads the
groups, so someone removed from OIDC_ADMIN_GROUP who never signs in again
loses admin within a day rather than keeping it while a cookie or an app
sign-in family lives.
"""

import time
from typing import Any, Mapping, Optional

ROLE_TTL_SECONDS = 24 * 60 * 60

# Fails closed: until the app says otherwise, a role needs a fresh IdP check.
_idp_managed = True


def configure(*, idp_managed: bool) -> None:
    """Set by app.py from AUTH_MODE: True for OIDC, False for local accounts."""
    global _idp_managed
    _idp_managed = bool(idp_managed)


def idp_managed() -> bool:
    return _idp_managed


def is_admin(row: Optional[Mapping[str, Any]], *, now: Optional[float] = None) -> bool:
    """True when the account `row` is an admin under the current auth mode."""
    if row is None or not row['is_admin']:
        return False
    if not _idp_managed:
        return True
    try:
        checked = row['role_checked_at']
    except (KeyError, IndexError):
        return False
    if checked is None:
        return False
    now = time.time() if now is None else now
    return now - checked < ROLE_TTL_SECONDS
