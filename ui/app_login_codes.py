"""One-time codes that finish app sign-in over PKCE.

The OIDC callback mints a code bound to the account and the app's S256
challenge and sends it to the app over its deep link. The app redeems it once,
with the matching verifier, at POST /api/mobile/auth/token. A code that leaks
from the deep link is useless without the verifier, which never left the app.

Only the SHA-256 of a code is stored. Times are Unix seconds.
"""

import hashlib
import secrets
import sqlite3
import time

from database import get_db

CODE_TTL_SECONDS = 60


def _hash(code: str) -> str:
    return hashlib.sha256(code.encode('utf-8')).hexdigest()


def ensure_schema(conn: sqlite3.Connection) -> None:
    conn.executescript('''
        CREATE TABLE IF NOT EXISTS mobile_app_login_codes (
            code_hash TEXT PRIMARY KEY NOT NULL,
            user_id INTEGER NOT NULL,
            username TEXT NOT NULL,
            code_challenge TEXT NOT NULL,
            created_at INTEGER NOT NULL,
            expires_at INTEGER NOT NULL,
            used_at INTEGER
        );
        CREATE INDEX IF NOT EXISTS idx_mobile_app_login_codes_expiry
            ON mobile_app_login_codes (expires_at);
    ''')
    conn.commit()


def issue(*, user_id: int, username: str, code_challenge: str) -> str:
    """Store a fresh code for this account and challenge and return it."""
    code = secrets.token_urlsafe(32)
    now = int(time.time())
    with get_db() as conn:
        conn.execute(
            '''INSERT INTO mobile_app_login_codes
                   (code_hash, user_id, username, code_challenge, created_at, expires_at)
               VALUES (?, ?, ?, ?, ?, ?)''',
            (_hash(code), user_id, username, code_challenge, now, now + CODE_TTL_SECONDS),
        )
        conn.commit()
    return code


def redeem(code: str) -> sqlite3.Row | None:
    """Spend a live code; None if unknown, expired or already spent.

    The spend is committed before the row is returned, so a caller that then
    rejects the verifier has still used the code up.
    """
    now = int(time.time())
    with get_db() as conn:
        row = conn.execute(
            '''UPDATE mobile_app_login_codes SET used_at = ?
               WHERE code_hash = ? AND used_at IS NULL AND expires_at > ?
               RETURNING user_id, username, code_challenge''',
            (now, _hash(code), now),
        ).fetchone()
        conn.commit()
    return row


def prune() -> int:
    """Delete codes past expiry, spent or not."""
    with get_db() as conn:
        count = conn.execute(
            'DELETE FROM mobile_app_login_codes WHERE expires_at <= ?',
            (int(time.time()),),
        ).rowcount
        conn.commit()
    return count
