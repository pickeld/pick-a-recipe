"""An account's app sign-ins, one per refresh-token family, for admins.

Only a family's live tip is listed, so a rotation updates a device's last
activity in place. Nothing here selects a jti or derives a token.
"""

import sqlite3
import time

from database import families_revoked, get_db

# A row counts for an account only while `users` still has that id under that
# username, so a recreated account never sees its predecessor's sign-ins.
_OWNED = '''FROM mobile_refresh_tokens AS t
            JOIN users AS u ON u.id = t.user_id AND u.username = t.username
            WHERE t.username = ? AND t.user_id = ?'''


def list_families(username: str, user_id: int) -> list[dict]:
    """The account's signed-in devices, newest sign-in first."""
    with get_db() as conn:
        rows = conn.execute(
            f'''SELECT t.family_id, t.device_label, t.platform, t.created_at,
                       t.issued_at, t.expires_at
                {_OWNED}
                  AND t.used_at IS NULL AND t.revoked_at IS NULL
                  AND t.expires_at > ?
                ORDER BY t.created_at DESC, t.family_id''',
            (username, user_id, int(time.time())),
        ).fetchall()
    return [{
        'id': row['family_id'],
        'label': row['device_label'],
        'platform': row['platform'],
        'signed_in_at': row['created_at'],
        'last_active_at': row['issued_at'],
        'expires_at': row['expires_at'],
    } for row in rows]


def family_exists_for(family_id: str, *, username: str, user_id: int,
                      conn: sqlite3.Connection) -> bool:
    """True if any stored row of the family belongs to the account, live or not."""
    return conn.execute(
        f'SELECT 1 {_OWNED} AND t.family_id = ? LIMIT 1',
        (username, user_id, family_id),
    ).fetchone() is not None


def revoke_family(family_id: str, *, username: str, user_id: int) -> int | None:
    """End one of the account's families.

    None if the account has no such family, 0 if it was already revoked,
    otherwise how many rows were stamped. Spent rows are stamped too, as in
    mobile_auth's own family revocation.
    """
    with get_db() as conn:
        conn.execute('BEGIN IMMEDIATE')
        try:
            if not family_exists_for(family_id, username=username,
                                     user_id=user_id, conn=conn):
                conn.rollback()
                return None
            count = conn.execute(
                '''UPDATE mobile_refresh_tokens SET revoked_at = ?
                   WHERE family_id = ? AND username = ? AND user_id = ?
                     AND revoked_at IS NULL''',
                (int(time.time()), family_id, username, user_id),
            ).rowcount
            conn.commit()
        except Exception:
            conn.rollback()
            raise
    families_revoked([family_id])
    return count
