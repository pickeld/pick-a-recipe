"""
Database module for Pick-a-Recipe UI
Uses SQLite to store configuration, user data, jobs, and recipe history.
"""

import os
import json
import logging
import sqlite3
import time
import uuid
from datetime import datetime
from contextlib import contextmanager
from typing import Optional, List, Dict, Any, Callable, Iterable

import extensions

# Import defaults from config module to avoid duplication
from config import DEFAULT_CONFIG

# Database file path - use /app/data for Docker persistence, fallback to local
DATA_DIR = os.environ.get('DATA_DIR', os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'data'))
os.makedirs(DATA_DIR, exist_ok=True)
from config import DB_FILE


@contextmanager
def get_db():
    """Context manager for database connections."""
    conn = sqlite3.connect(DB_FILE)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
    finally:
        conn.close()


def _add_column(cursor, statement: str) -> None:
    """Run an ADD COLUMN migration; only "already there" counts as done.

    A busy or locked database must fail startup, not leave the column missing
    while every later query expects it.
    """
    try:
        cursor.execute(statement)
    except sqlite3.OperationalError as exc:
        if 'duplicate column' not in str(exc).lower():
            raise


def init_db():
    """Initialize the database with required tables."""
    with get_db() as conn:
        cursor = conn.cursor()

        # WAL improves concurrent read/write behavior for the worker pool,
        # heartbeat and sweeper threads sharing this file.
        cursor.execute('PRAGMA journal_mode=WAL')
        cursor.execute('PRAGMA busy_timeout=5000')
        
        # Create users table
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                username TEXT UNIQUE NOT NULL,
                oidc_sub TEXT UNIQUE,
                email TEXT,
                name TEXT,
                avatar_url TEXT,
                is_admin INTEGER DEFAULT 0,
                password_hash TEXT,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                recipe_units TEXT NOT NULL DEFAULT 'original'
            )
        ''')
        
        # Create config table (key-value store)
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS config (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        ''')
        
        # Create recipe_jobs table for tracking active analysis jobs
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS recipe_jobs (
                id TEXT PRIMARY KEY,
                url TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'pending',
                progress INTEGER DEFAULT 0,
                current_stage TEXT,
                stage_message TEXT,
                video_title TEXT,
                error_message TEXT,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        ''')
        
        # Create pending_uploads table for recipe confirmations
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS pending_uploads (
                id TEXT PRIMARY KEY,
                job_id TEXT NOT NULL,
                recipe_data TEXT NOT NULL,
                image_path TEXT,
                image_candidates TEXT,
                output_target TEXT,
                selected_image_index INTEGER DEFAULT 0,
                best_image_index INTEGER DEFAULT 0,
                status TEXT NOT NULL DEFAULT 'pending',
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                expires_at TIMESTAMP,
                FOREIGN KEY (job_id) REFERENCES recipe_jobs(id)
            )
        ''')
        
        # Create recipe_history table for completed recipes. Its user_id owner
        # column is added by _add_history_owner, for new and old databases alike.
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS recipe_history (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                job_id TEXT,
                url TEXT NOT NULL,
                video_title TEXT,
                recipe_name TEXT,
                recipe_data TEXT,
                thumbnail_path TEXT,
                thumbnail_data TEXT,
                status TEXT NOT NULL,
                error_message TEXT,
                output_target TEXT,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (job_id) REFERENCES recipe_jobs(id)
            )
        ''')
        
        conn.commit()

        _migrate_schema(conn)
        delete_expired_mobile_refresh_tokens()

        # Initialize default config values if not exist
        cursor.execute('SELECT COUNT(*) FROM config')
        if cursor.fetchone()[0] == 0:
            for key, value in DEFAULT_CONFIG.items():
                set_config_value(key, value)

        # Migrate retired Gemini model ids in existing databases.
        # gemini-2.0-flash(-lite) were removed from the API and return 404,
        # so rewrite them to the current default.
        cursor.execute(
            "UPDATE config SET value = ?, updated_at = CURRENT_TIMESTAMP "
            "WHERE key = 'gemini_model' AND value IN ('gemini-2.0-flash', 'gemini-2.0-flash-lite')",
            (DEFAULT_CONFIG['gemini_model'],)
        )
        prune_web_session_codes(cursor, int(time.time()))
        conn.commit()


def _migrate_schema(conn: sqlite3.Connection) -> None:
    """Apply incremental schema migrations for existing databases."""
    cursor = conn.cursor()

    # Local password accounts live alongside OIDC ones, so a user row may carry
    # a password_hash, an oidc_sub, or both. Nullable: OIDC users never get one.
    #
    # A previous migration dropped the whole users table on sight of this
    # column, from when local accounts were being retired in favour of
    # OIDC-only auth. It must not come back: _migrate_schema runs on every
    # boot, so it would wipe accounts on restart and orphan the user_id
    # ownership recorded against every job and upload.
    try:
        cursor.execute('ALTER TABLE users ADD COLUMN password_hash TEXT')
    except sqlite3.OperationalError:
        pass
    _rebuild_legacy_users_table(conn)
    _ensure_account_uids(conn)
    # When the identity provider last confirmed this account's role (epoch
    # seconds). NULL for local accounts and for OIDC rows from before the
    # column: under OIDC those count as non-admin until their next sign-in
    # (account_role.is_admin).
    _add_column(cursor, 'ALTER TABLE users ADD COLUMN role_checked_at INTEGER')
    # How the account wants recipe amounts shown. Added after the legacy
    # rebuild above, which recreates the table without it.
    _add_column(cursor, "ALTER TABLE users ADD COLUMN recipe_units TEXT NOT NULL DEFAULT 'original'")

    job_columns = {
        'retry_from_history_id': 'INTEGER',
        'llm_tokens_used': 'INTEGER DEFAULT 0',
        'queue_priority': 'INTEGER DEFAULT 0',
        'user_id': 'TEXT',
        'attempts': 'INTEGER DEFAULT 0',
        'next_run_at': 'TIMESTAMP',
        'lease_expires_at': 'TIMESTAMP',
        'state_changed_at': 'TIMESTAMP',
    }
    for col, typedef in job_columns.items():
        try:
            cursor.execute(f'ALTER TABLE recipe_jobs ADD COLUMN {col} {typedef}')
        except sqlite3.OperationalError:
            pass

    try:
        cursor.execute('ALTER TABLE pending_uploads ADD COLUMN user_id TEXT')
    except sqlite3.OperationalError:
        pass

    cursor.execute('''
        CREATE TABLE IF NOT EXISTS push_subscriptions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT NOT NULL,
            endpoint TEXT NOT NULL UNIQUE,
            p256dh TEXT NOT NULL,
            auth TEXT NOT NULL,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    ''')

    # The language a device asked for its notifications in; NULL is English.
    _add_column(cursor, 'ALTER TABLE push_subscriptions ADD COLUMN lang TEXT')
    # The app sign-in family that subscribed (NULL for a browser): its rows go when it is revoked.
    _add_column(cursor, 'ALTER TABLE push_subscriptions ADD COLUMN family_id TEXT')

    cursor.execute('''
        CREATE TABLE IF NOT EXISTS mobile_auth_nonces (
            nonce TEXT PRIMARY KEY,
            redirect_uri TEXT NOT NULL,
            expires_at TIMESTAMP NOT NULL,
            used_at TIMESTAMP
        )
    ''')
    # Nonces are marked used rather than deleted so a replayed state can be
    # told apart from one that was never issued.
    try:
        cursor.execute('ALTER TABLE mobile_auth_nonces ADD COLUMN used_at TIMESTAMP')
    except sqlite3.OperationalError:
        pass

    # One row per refresh token the app has been handed, chained by
    # replaced_by into a family per sign-in. user_id pins a family to the account
    # row it was opened for, so a later account with the same username cannot
    # use it. Times are Unix seconds. Tokens are re-derived from a row, never
    # stored. The partial unique index is what keeps a family to a single live
    # tip under concurrent rotation.
    cursor.executescript('''
        CREATE TABLE IF NOT EXISTS mobile_refresh_tokens (
            jti TEXT PRIMARY KEY NOT NULL,
            family_id TEXT NOT NULL,
            username TEXT NOT NULL,
            user_id INTEGER NOT NULL,
            device_label TEXT,
            platform TEXT NOT NULL CHECK (platform IN ('android', 'ios', 'other')),
            created_at INTEGER NOT NULL,
            issued_at INTEGER NOT NULL,
            expires_at INTEGER NOT NULL,
            used_at INTEGER,
            replaced_by TEXT,
            revoked_at INTEGER
        );
        CREATE INDEX IF NOT EXISTS idx_mobile_refresh_family
            ON mobile_refresh_tokens (family_id);
        CREATE INDEX IF NOT EXISTS idx_mobile_refresh_user
            ON mobile_refresh_tokens (username);
        CREATE INDEX IF NOT EXISTS idx_mobile_refresh_expiry
            ON mobile_refresh_tokens (expires_at);
        CREATE UNIQUE INDEX IF NOT EXISTS idx_mobile_refresh_tip
            ON mobile_refresh_tokens (family_id)
            WHERE used_at IS NULL AND revoked_at IS NULL;
    ''')

    # One-time codes the app trades for a WebView cookie session. Only the
    # code's sha256 is kept. Times are Unix seconds.
    cursor.executescript('''
        CREATE TABLE IF NOT EXISTS mobile_web_session_codes (
            code_hash TEXT PRIMARY KEY NOT NULL,
            family_id TEXT NOT NULL,
            user_id INTEGER NOT NULL,
            username TEXT NOT NULL,
            created_at INTEGER NOT NULL,
            expires_at INTEGER NOT NULL,
            used_at INTEGER
        );
        CREATE INDEX IF NOT EXISTS idx_mobile_web_code_expiry
            ON mobile_web_session_codes (expires_at);
        CREATE INDEX IF NOT EXISTS idx_mobile_web_code_family
            ON mobile_web_session_codes (family_id)
            WHERE used_at IS NULL;
    ''')

    # The app's S256 PKCE challenge. NULL only on rows saved before it was
    # required; the callback refuses those.
    try:
        cursor.execute('ALTER TABLE mobile_auth_nonces ADD COLUMN code_challenge TEXT')
    except sqlite3.OperationalError:
        pass

    # Failed imports an account closed on Home, so they stay closed on every
    # device. Keyed by username like the account's other rows (_OWNED_ROWS).
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS dismissed_failures (
            username TEXT NOT NULL,
            history_id INTEGER NOT NULL,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY (username, history_id)
        )
    ''')

    conn.commit()
    _add_history_owner(conn)


def _add_history_owner(conn: sqlite3.Connection) -> None:
    """Give recipe_history an owner column, attributed from the job that wrote it.

    The ALTER, backfill and cleanup run only while the column is absent. Rows
    left without an owner (their job was purged, or never had one) stay NULL on
    purpose: everyone may read them and only admins may manage them, so a later
    boot must never hand them to somebody. Fresh databases take this path too,
    which keeps them identical to upgraded ones.
    """
    cursor = conn.cursor()
    cursor.execute('BEGIN IMMEDIATE')
    try:
        columns = {row[1] for row in cursor.execute('PRAGMA table_info(recipe_history)')}
        if 'user_id' not in columns:
            cursor.execute('ALTER TABLE recipe_history ADD COLUMN user_id TEXT')
            # Before the cleanup below, whose EXISTS would otherwise scan the
            # whole table (inline thumbnails included) once per failed row.
            cursor.execute(
                'CREATE INDEX IF NOT EXISTS idx_recipe_history_owner_url '
                'ON recipe_history (user_id, url)'
            )
            cursor.execute('''
                UPDATE recipe_history SET user_id = (
                    SELECT j.user_id FROM recipe_jobs AS j
                    WHERE j.id = recipe_history.job_id
                )
                WHERE user_id IS NULL AND EXISTS (
                    SELECT 1 FROM recipe_jobs AS j
                    WHERE j.id = recipe_history.job_id AND j.user_id IS NOT NULL
                )
            ''')
            # Retries used to leave one failed row per attempt. Keep the newest
            # failure per owner and URL, then drop failures a later success by
            # the same owner superseded, as the write path does. Ownerless rows
            # are left as they are.
            cursor.execute('''
                DELETE FROM recipe_history
                WHERE status = 'failed' AND user_id IS NOT NULL AND id NOT IN (
                    SELECT MAX(id) FROM recipe_history
                    WHERE status = 'failed' AND user_id IS NOT NULL
                    GROUP BY user_id, url
                )
            ''')
            cursor.execute('''
                DELETE FROM recipe_history
                WHERE status = 'failed' AND user_id IS NOT NULL AND EXISTS (
                    SELECT 1 FROM recipe_history AS s
                    WHERE s.status = 'success'
                      AND s.user_id = recipe_history.user_id
                      AND s.url = recipe_history.url
                      AND s.id > recipe_history.id
                )
            ''')
        cursor.execute(
            'CREATE INDEX IF NOT EXISTS idx_recipe_history_owner_url '
            'ON recipe_history (user_id, url)'
        )
        # /api/recipes folds jobs into their history row by job_id.
        cursor.execute(
            'CREATE INDEX IF NOT EXISTS idx_recipe_history_job '
            'ON recipe_history (job_id)'
        )
        conn.commit()
    except Exception:
        conn.rollback()
        raise


_USERS_COLUMNS = (
    'id', 'username', 'oidc_sub', 'email', 'name', 'avatar_url',
    'is_admin', 'password_hash', 'created_at',
)


def _rebuild_legacy_users_table(conn: sqlite3.Connection) -> None:
    """Bring a users table from the pre-roles app up to the current shape.

    That table had (id, username, password_hash NOT NULL, created_at,
    oidc_email, display_name): no is_admin, no oidc_sub, and a NOT NULL
    password that SSO and admin-created rows cannot satisfy. ALTER TABLE can
    neither drop that constraint nor add a UNIQUE column, so the table is
    rebuilt. Rows keep their id and username, which is what job and upload
    ownership refers to.

    Every account of that era had full access, so they carry over as admins.
    Its password hashes were unsalted digests rather than Argon2id; those are
    dropped instead of kept, leaving the account without a password until an
    admin or first-run setup gives it one.
    """
    info = conn.execute('PRAGMA table_info(users)').fetchall()
    columns = {row[1]: row for row in info}
    password_not_null = bool(columns.get('password_hash', (0, 0, 0, 0))[3])
    if set(_USERS_COLUMNS) <= set(columns) and not password_not_null:
        return

    def pick(*names: str, default: str = 'NULL') -> str:
        for name in names:
            if name in columns:
                return name
        return default

    is_admin = pick('is_admin', default='1')
    email = pick('email', 'oidc_email')
    name = pick('name', 'display_name')
    created_at = pick('created_at', default='CURRENT_TIMESTAMP')
    password = (
        "CASE WHEN password_hash LIKE '$argon2%' THEN password_hash END"
        if 'password_hash' in columns else 'NULL'
    )

    cursor = conn.cursor()
    cursor.execute('DROP TABLE IF EXISTS users_rebuild')
    cursor.execute('''
        CREATE TABLE users_rebuild (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT UNIQUE NOT NULL,
            oidc_sub TEXT UNIQUE,
            email TEXT,
            name TEXT,
            avatar_url TEXT,
            is_admin INTEGER DEFAULT 0,
            password_hash TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    ''')
    cursor.execute(f'''
        INSERT INTO users_rebuild
            (id, username, oidc_sub, email, name, avatar_url,
             is_admin, password_hash, created_at)
        SELECT id, username, {pick('oidc_sub')}, {email}, {name},
               {pick('avatar_url')}, {is_admin}, {password}, {created_at}
        FROM users
    ''')
    cursor.execute('DROP TABLE users')
    cursor.execute('ALTER TABLE users_rebuild RENAME TO users')
    conn.commit()


def _ensure_account_uids(conn: sqlite3.Connection) -> None:
    """Give every account a random account_uid, now and on every insert.

    The apps keep a user's offline data across a re-sign-in only while the
    account they get back is the same one. users.id cannot say that: a
    restore to an older backup, or a fresh database on the same address,
    hands an id out again to someone else. A random value cannot repeat.
    """
    cursor = conn.cursor()
    _add_column(cursor, 'ALTER TABLE users ADD COLUMN account_uid TEXT')
    cursor.execute(
        'UPDATE users SET account_uid = lower(hex(randomblob(16))) '
        'WHERE account_uid IS NULL')
    cursor.execute(
        'CREATE UNIQUE INDEX IF NOT EXISTS idx_users_account_uid ON users (account_uid)')
    # Every way of creating an account gets one, without each INSERT naming it.
    cursor.execute('''
        CREATE TRIGGER IF NOT EXISTS users_account_uid AFTER INSERT ON users
        WHEN NEW.account_uid IS NULL
        BEGIN
            UPDATE users SET account_uid = lower(hex(randomblob(16))) WHERE id = NEW.id;
        END
    ''')
    conn.commit()


# ===== User Functions =====

def upsert_oidc_user(
    sub: str,
    username: str,
    *,
    email: Optional[str] = None,
    name: Optional[str] = None,
    avatar_url: Optional[str] = None,
    is_admin: bool = False,
) -> Dict[str, Any]:
    """Create or refresh the local cache record for a single-sign-on user.

    Users are identified by their stable OIDC subject (`sub`). On first login a
    unique username is derived from preferred_username/email; if taken by a
    different subject, a numeric suffix is appended. Admin flag mirrors group
    membership at login time, and role_checked_at records when, since that
    record is trusted only for account_role.ROLE_TTL_SECONDS.
    """
    checked_at = int(time.time())
    with get_db() as conn:
        cursor = conn.cursor()
        cursor.execute('SELECT * FROM users WHERE oidc_sub = ?', (sub,))
        row = cursor.fetchone()
        if row:
            cursor.execute(
                '''UPDATE users
                   SET email = ?, name = ?, avatar_url = ?, is_admin = ?,
                       role_checked_at = ?
                   WHERE id = ?''',
                (email, name, avatar_url, int(is_admin), checked_at, row['id']),
            )
            conn.commit()
            return get_user(row['username'])

        base = (username or sub)[:64]
        final_username = base
        n = 1
        while cursor.execute(
            'SELECT 1 FROM users WHERE username = ?', (final_username,)
        ).fetchone():
            final_username = f'{base}-{n}'
            n += 1

        cursor.execute(
            '''INSERT INTO users (username, oidc_sub, email, name, avatar_url, is_admin,
                                  role_checked_at)
               VALUES (?, ?, ?, ?, ?, ?, ?)''',
            (final_username, sub, email, name, avatar_url, int(is_admin), checked_at),
        )
        conn.commit()
        return get_user(final_username)


def demote_oidc_user(sub: str) -> None:
    """Record that the provider refused `sub` a sign-in: no admin rights from now.

    Group membership no longer grants access, so it grants no role either. The
    row stays; deleting accounts is a separate decision.
    """
    with get_db() as conn:
        conn.execute('UPDATE users SET is_admin = 0, role_checked_at = ? WHERE oidc_sub = ?',
                     (int(time.time()), sub))
        conn.commit()


def ensure_local_user(username: str, *, is_admin: bool = True) -> Dict[str, Any]:
    """Create or return a local account, without setting a password.

    Carries no OIDC subject, so enabling single sign-on later cannot collide with it:
    `upsert_oidc_user` only ever matches rows by `oidc_sub`. An account left
    without a password cannot be signed into; `set_user_password` completes it.
    """
    with get_db() as conn:
        cursor = conn.cursor()
        cursor.execute('SELECT * FROM users WHERE username = ?', (username,))
        row = cursor.fetchone()
        if row:
            if bool(row['is_admin']) != is_admin:
                cursor.execute(
                    'UPDATE users SET is_admin = ? WHERE id = ?',
                    (int(is_admin), row['id']),
                )
                conn.commit()
            return get_user(username)

        cursor.execute(
            '''INSERT INTO users (username, oidc_sub, email, name, avatar_url, is_admin)
               VALUES (?, NULL, NULL, ?, NULL, ?)''',
            (username, username, int(is_admin)),
        )
        conn.commit()
        return get_user(username)


def local_account_exists() -> bool:
    """True once any account has a password set.

    Drives first-run setup: while this is False in local mode, the instance has
    no way for anyone to sign in, so the setup page is open. Once it is True the
    setup page closes permanently.
    """
    with get_db() as conn:
        cursor = conn.cursor()
        cursor.execute(
            "SELECT 1 FROM users WHERE password_hash IS NOT NULL "
            "AND password_hash != '' LIMIT 1"
        )
        return cursor.fetchone() is not None


def sole_passwordless_username() -> Optional[str]:
    """Username of the only account, when it has no password yet.

    Identifies the implicit account that AUTH_MODE=none used to seed, so setup
    can offer its name. Job and upload ownership is recorded as the username
    string rather than the row id, so keeping that name is what keeps the
    history attached — renaming the row would orphan it. Returns None as soon
    as there is more than one account, since then there is nothing obvious to
    adopt.
    """
    with get_db() as conn:
        cursor = conn.cursor()
        cursor.execute('SELECT username, password_hash FROM users LIMIT 2')
        rows = cursor.fetchall()
        if len(rows) != 1 or rows[0]['password_hash']:
            return None
        return rows[0]['username']


def claim_first_local_admin(username: str, password_hash: str) -> Optional[Dict[str, Any]]:
    """Create the first password account, or adopt a passwordless one.

    Returns None if another request got there first. The guard and the write
    share one transaction and the check is re-run inside it, so two concurrent
    setup submissions cannot both succeed — whoever loses gets None rather than
    silently overwriting the winner's password.

    Adoption matters for instances upgrading from AUTH_MODE=none: that mode
    seeded a passwordless row, and every job and upload records ownership
    against its username. Reusing the row keeps that history attached to the
    account instead of orphaning it under a new name.
    """
    with get_db() as conn:
        cursor = conn.cursor()
        cursor.execute('BEGIN IMMEDIATE')
        cursor.execute(
            "SELECT 1 FROM users WHERE password_hash IS NOT NULL "
            "AND password_hash != '' LIMIT 1"
        )
        if cursor.fetchone() is not None:
            conn.rollback()
            return None

        cursor.execute('SELECT id FROM users WHERE username = ?', (username,))
        row = cursor.fetchone()
        if row:
            cursor.execute(
                'UPDATE users SET password_hash = ?, is_admin = 1 WHERE id = ?',
                (password_hash, row['id']),
            )
        else:
            cursor.execute(
                '''INSERT INTO users (username, oidc_sub, email, name, avatar_url,
                                      is_admin, password_hash)
                   VALUES (?, NULL, NULL, ?, NULL, 1, ?)''',
                (username, username, password_hash),
            )
        conn.commit()
        return get_user(username)


def set_user_password(username: str, password_hash: str, *,
                      revoke_app_sessions: bool = False,
                      keep_family: Optional[str] = None) -> bool:
    """Store a new password hash for an existing account.

    With `revoke_app_sessions`, the account's app sign-ins end in the same
    transaction, apart from `keep_family`. Off for the rehash on sign-in, where
    the password has not changed.
    """
    with get_db() as conn:
        cursor = conn.cursor()
        cursor.execute('BEGIN IMMEDIATE')
        cursor.execute(
            'UPDATE users SET password_hash = ? WHERE username = ?',
            (password_hash, username),
        )
        changed = cursor.rowcount > 0
        revoked: list[str] = []
        if changed and revoke_app_sessions:
            revoked = revoke_user_families(username, except_family=keep_family, conn=conn)
        conn.commit()
    families_revoked(revoked)
    return changed


def get_user(username: str) -> Optional[Dict[str, Any]]:
    """Get user record by username."""
    with get_db() as conn:
        cursor = conn.cursor()
        cursor.execute('SELECT * FROM users WHERE username = ?', (username,))
        row = cursor.fetchone()
        return dict(row) if row else None


def get_user_by_sub(sub: str) -> Optional[Dict[str, Any]]:
    """Get user record by OIDC subject claim."""
    with get_db() as conn:
        cursor = conn.cursor()
        cursor.execute('SELECT * FROM users WHERE oidc_sub = ?', (sub,))
        row = cursor.fetchone()
        return dict(row) if row else None


def get_user_recipe_units(username: Optional[str]) -> str:
    """The account's recipe unit system; 'original' if there is no such account.

    Database errors propagate: they must not read as a choice of 'original'.
    """
    if not username:
        return 'original'
    from kitchen.convert import SYSTEMS
    with get_db() as conn:
        row = conn.execute(
            'SELECT recipe_units FROM users WHERE username = ?', (username,)
        ).fetchone()
    value = row['recipe_units'] if row else None
    return value if value in SYSTEMS else 'original'


def set_user_recipe_units(username: str, value: str) -> bool:
    """Save the account's unit system. False if the value is unknown or the account is gone."""
    from kitchen.convert import SYSTEMS
    if value not in SYSTEMS:
        return False
    with get_db() as conn:
        cursor = conn.execute(
            'UPDATE users SET recipe_units = ? WHERE username = ?', (value, username))
        conn.commit()
        return cursor.rowcount > 0


# ===== User Administration =====

def list_users() -> List[Dict[str, Any]]:
    """Every account, oldest first, without the password hashes.

    Deliberately does not select password_hash: nothing outside authentication
    needs it, and leaving it out means it cannot be leaked by a caller that
    forgets to strip it.
    """
    with get_db() as conn:
        cursor = conn.cursor()
        cursor.execute('''
            SELECT username, email, name, avatar_url, is_admin, created_at,
                   oidc_sub IS NOT NULL AS is_oidc,
                   (password_hash IS NOT NULL AND password_hash != '') AS has_password
            FROM users
            ORDER BY created_at, id
        ''')
        return [dict(row) for row in cursor.fetchall()]


def count_admins() -> int:
    """How many accounts can administer the instance."""
    with get_db() as conn:
        cursor = conn.cursor()
        cursor.execute('SELECT COUNT(*) FROM users WHERE is_admin = 1')
        return cursor.fetchone()[0]


def create_local_user(username: str, password_hash: str, *,
                      is_admin: bool = False) -> Optional[Dict[str, Any]]:
    """Add a password account. None if the username is already taken.

    Relies on the UNIQUE constraint rather than a check-then-insert, so two
    concurrent creations cannot both succeed.
    """
    with get_db() as conn:
        cursor = conn.cursor()
        try:
            cursor.execute(
                '''INSERT INTO users (username, oidc_sub, email, name, avatar_url,
                                      is_admin, password_hash)
                   VALUES (?, NULL, NULL, ?, NULL, ?, ?)''',
                (username, username, int(is_admin), password_hash),
            )
        except sqlite3.IntegrityError:
            return None
        conn.commit()
        return get_user(username)


def set_user_admin(username: str, is_admin: bool) -> bool:
    """Grant or revoke admin rights. False if there is no such account."""
    with get_db() as conn:
        cursor = conn.cursor()
        cursor.execute(
            'UPDATE users SET is_admin = ? WHERE username = ?',
            (int(is_admin), username),
        )
        conn.commit()
        return cursor.rowcount > 0


class LastAdminError(Exception):
    """delete_user refused: the account is the instance's only admin."""


# Rows keyed by the account's username, deleted with it. Some tables are created
# by other modules (app_login_codes, kitchen/db.py) only once those run, so a
# table that does not exist yet is skipped rather than failing the deletion.
_OWNED_ROWS = (
    # Sign-in material: none of it may outlive the account.
    ('mobile_refresh_tokens', 'username'),
    ('mobile_web_session_codes', 'username'),
    ('mobile_app_login_codes', 'username'),
    ('push_subscriptions', 'username'),
    # Kitchen (kitchen/db.py, same database file): private per-user rows.
    ('user_recipe_meta', 'username'),   # favorites, ratings, private notes
    ('cook_log', 'username'),
    ('ics_tokens', 'username'),         # calendar feed token
    ('share_links', 'created_by'),      # public links the account made
    ('dismissed_failures', 'username'),  # failed imports closed on Home
)

# Shared rows that only record who made them. They stay, credited to nobody,
# so a later account with the same name is not shown as their author.
_AUTHORED_ROWS = (
    ('recipes', 'created_by'),
    ('collections', 'created_by'),
    ('meal_plan_entries', 'created_by'),
)


def delete_user(username: str, *, refuse_last_admin: bool = False) -> bool:
    """Remove an account and everything it owns. False if there is no such account.

    Ownership is recorded as the username string, not the row id, so leaving the
    rows behind would hand them to the next account created with the same name.
    Queued jobs, pending uploads and the account's own recipe_history entries go
    with it. Its history is deleted rather than set to NULL: an ownerless entry
    is readable by every account, so that would publish private history.
    Entries that were already ownerless, and recipes saved to the Library, stay.

    Its app sign-ins (refresh-token rows, one-time codes) are deleted, not just
    revoked: a refresh token presented later matches no row, and a later account
    with the same name cannot inherit one. Its kitchen rows (favorites, ratings,
    notes, cook log, calendar token, share links) go too. Library recipes,
    collections and meal-plan entries it created stay, with no author.

    With `refuse_last_admin`, raises LastAdminError instead when the account is
    the only admin. The check holds the same write lock as the delete, so two
    admins deleting themselves at once cannot both succeed.

    Kitchen tables live in the same SQLite file, so this is one transaction: a
    failure part-way rolls everything back and leaves the account as it was.
    """
    with get_db() as conn:
        cursor = conn.cursor()
        cursor.execute('BEGIN IMMEDIATE')
        try:
            row = cursor.execute('SELECT is_admin FROM users WHERE username = ?',
                                 (username,)).fetchone()
            if row is None:
                conn.rollback()
                return False
            if refuse_last_admin and row['is_admin'] and cursor.execute(
                    'SELECT COUNT(*) FROM users WHERE is_admin = 1').fetchone()[0] <= 1:
                raise LastAdminError(username)

            # Also by job, not just by user_id: an upload created before
            # ownership was recorded carries a NULL user_id, and leaving it
            # would point at a job that is about to disappear.
            cursor.execute(
                '''DELETE FROM pending_uploads
                   WHERE user_id = ?
                      OR job_id IN (SELECT id FROM recipe_jobs WHERE user_id = ?)''',
                (username, username),
            )
            cursor.execute('DELETE FROM recipe_history WHERE user_id = ?', (username,))
            cursor.execute('DELETE FROM recipe_jobs WHERE user_id = ?', (username,))
            tables = {name for (name,) in cursor.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'")}
            for table, column in _OWNED_ROWS:
                if table in tables:
                    cursor.execute(f'DELETE FROM {table} WHERE {column} = ?', (username,))
            for table, column in _AUTHORED_ROWS:
                if table in tables:
                    cursor.execute(f'UPDATE {table} SET {column} = NULL WHERE {column} = ?',
                                   (username,))
            cursor.execute('DELETE FROM users WHERE username = ?', (username,))
            conn.commit()
            return True
        except BaseException:
            conn.rollback()
            raise


# ===== Config Functions =====

def set_config_value(key: str, value: str) -> bool:
    """Set a single config value."""
    with get_db() as conn:
        cursor = conn.cursor()
        cursor.execute('''
            INSERT INTO config (key, value, updated_at) VALUES (?, ?, CURRENT_TIMESTAMP)
            ON CONFLICT(key) DO UPDATE SET value = ?, updated_at = CURRENT_TIMESTAMP
        ''', (key, str(value), str(value)))
        conn.commit()
        return True


def load_config() -> dict:
    """Load all configuration values."""
    config = DEFAULT_CONFIG.copy()
    with get_db() as conn:
        cursor = conn.cursor()
        cursor.execute('SELECT key, value FROM config')
        for row in cursor.fetchall():
            config[row['key']] = row['value']
    return config


def save_config(config: dict) -> bool:
    """Save all configuration values."""
    with get_db() as conn:
        cursor = conn.cursor()
        for key, value in config.items():
            cursor.execute('''
                INSERT INTO config (key, value, updated_at) VALUES (?, ?, CURRENT_TIMESTAMP)
                ON CONFLICT(key) DO UPDATE SET value = ?, updated_at = CURRENT_TIMESTAMP
            ''', (key, str(value), str(value)))
        conn.commit()
        return True


# ===== Job Functions =====

def _owner_filter(user_id: Optional[str], is_admin: bool,
                  column: str = 'user_id') -> tuple[str, list]:
    """Return (sql_fragment, params) restricting rows to an owner.

    Unscoped when user_id is None and is_admin is False (legacy behavior).
    Jobs with NULL user_id remain visible to their querying scope so legacy
    rows are never orphaned; pending_uploads uses strict equality.
    """
    if is_admin or not user_id:
        return '', []
    return f' AND ({column} IS NULL OR {column} = ?)', [user_id]


def create_job(url: str, *, retry_from_history_id: int | None = None,
               priority: int = 0, user_id: Optional[str] = None) -> str:
    """Create a new analysis job and return its ID."""
    job_id = str(uuid.uuid4())
    with get_db() as conn:
        cursor = conn.cursor()
        cursor.execute('''
            INSERT INTO recipe_jobs
            (id, url, status, progress, current_stage, stage_message,
             retry_from_history_id, queue_priority, user_id)
            VALUES (?, ?, 'queued', 0, 'queued', 'Waiting in queue...', ?, ?, ?)
        ''', (job_id, url, retry_from_history_id, priority, user_id))
        conn.commit()
    return job_id


def get_queue_position(job_id: str) -> int:
    """Return 1-based queue position (0 if processing or not queued)."""
    job = get_job(job_id)
    if not job or job.get('status') != 'queued':
        return 0
    with get_db() as conn:
        cursor = conn.cursor()
        cursor.execute('''
            SELECT COUNT(*) FROM recipe_jobs q
            WHERE q.status = 'queued'
            AND (
                q.queue_priority > ?
                OR (
                    q.queue_priority = ?
                    AND (q.created_at, q.rowid) < (
                        SELECT created_at, rowid FROM recipe_jobs WHERE id = ?
                    )
                )
            )
        ''', (job.get('queue_priority', 0), job.get('queue_priority', 0), job_id))
        ahead = cursor.fetchone()[0]
        return ahead + 1


def count_queued_jobs() -> int:
    with get_db() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT COUNT(*) FROM recipe_jobs WHERE status = 'queued'")
        return cursor.fetchone()[0]


def get_queued_jobs(*, user_id: Optional[str] = None,
                    is_admin: bool = False) -> List[Dict[str, Any]]:
    with get_db() as conn:
        cursor = conn.cursor()
        owner_sql, owner_params = _owner_filter(user_id, is_admin)
        cursor.execute(f'''
            SELECT * FROM recipe_jobs WHERE status = 'queued'{owner_sql}
            ORDER BY queue_priority DESC, created_at ASC, rowid ASC
        ''', owner_params)
        return [dict(row) for row in cursor.fetchall()]


def update_job_tokens(job_id: str, tokens: int) -> None:
    with get_db() as conn:
        cursor = conn.cursor()
        cursor.execute(
            'UPDATE recipe_jobs SET llm_tokens_used = ? WHERE id = ?',
            (tokens, job_id),
        )
        conn.commit()


def get_job(job_id: str, *, user_id: Optional[str] = None,
            is_admin: bool = False) -> Optional[Dict[str, Any]]:
    """Get a job by ID."""
    with get_db() as conn:
        cursor = conn.cursor()
        owner_sql, owner_params = _owner_filter(user_id, is_admin)
        cursor.execute(
            f'SELECT * FROM recipe_jobs WHERE id = ?{owner_sql}',
            [job_id] + owner_params,
        )
        row = cursor.fetchone()
        if row:
            return dict(row)
    return None


def get_active_jobs(*, user_id: Optional[str] = None,
                    is_admin: bool = False) -> List[Dict[str, Any]]:
    """Get all active (non-completed, non-failed, non-cancelled) jobs."""
    with get_db() as conn:
        cursor = conn.cursor()
        owner_sql, owner_params = _owner_filter(user_id, is_admin)
        cursor.execute(f'''
            SELECT * FROM recipe_jobs
            WHERE status NOT IN ('completed', 'failed', 'cancelled'){owner_sql}
            ORDER BY
                CASE WHEN status = 'queued' THEN 0 ELSE 1 END,
                queue_priority DESC,
                created_at ASC,
                rowid ASC
        ''', owner_params)
        jobs = [dict(row) for row in cursor.fetchall()]
        for job in jobs:
            if job.get('status') == 'queued':
                job['queue_position'] = get_queue_position(job['id'])
        return jobs


def get_all_jobs() -> List[Dict[str, Any]]:
    """Get all jobs."""
    with get_db() as conn:
        cursor = conn.cursor()
        cursor.execute('SELECT * FROM recipe_jobs ORDER BY created_at DESC')
        return [dict(row) for row in cursor.fetchall()]


def update_job_progress(job_id: str, status: str, progress: int,
                        current_stage: str, stage_message: str,
                        video_title: Optional[str] = None) -> bool:
    """Update job progress."""
    with get_db() as conn:
        cursor = conn.cursor()
        if video_title:
            cursor.execute('''
                UPDATE recipe_jobs
                SET status = ?, progress = ?, current_stage = ?, stage_message = ?,
                    video_title = ?, updated_at = CURRENT_TIMESTAMP
                WHERE id = ?
            ''', (status, progress, current_stage, stage_message, video_title, job_id))
        else:
            cursor.execute('''
                UPDATE recipe_jobs
                SET status = ?, progress = ?, current_stage = ?, stage_message = ?,
                    updated_at = CURRENT_TIMESTAMP
                WHERE id = ?
            ''', (status, progress, current_stage, stage_message, job_id))
        conn.commit()
        return cursor.rowcount > 0


def _job_ended(job_id: str, status: str) -> None:
    """Tell extensions a job reached a terminal state (see extensions.py)."""
    extensions.hooks.notify('job.ended', job_id=job_id, status=status)


def fail_job(job_id: str, error_message: str) -> bool:
    """Mark a job as failed."""
    with get_db() as conn:
        cursor = conn.cursor()
        cursor.execute('''
            UPDATE recipe_jobs
            SET status = 'failed', error_message = ?, updated_at = CURRENT_TIMESTAMP
            WHERE id = ?
        ''', (error_message, job_id))
        conn.commit()
        changed = cursor.rowcount > 0
    if changed:
        _job_ended(job_id, 'failed')
    return changed


def cancel_job(job_id: str) -> bool:
    """Mark a job as cancelled."""
    with get_db() as conn:
        cursor = conn.cursor()
        cursor.execute('''
            UPDATE recipe_jobs
            SET status = 'cancelled', updated_at = CURRENT_TIMESTAMP
            WHERE id = ?
        ''', (job_id,))
        conn.commit()
        changed = cursor.rowcount > 0
    if changed:
        _job_ended(job_id, 'cancelled')
    return changed


def complete_job(job_id: str) -> bool:
    """Mark a job as completed."""
    with get_db() as conn:
        cursor = conn.cursor()
        cursor.execute('''
            UPDATE recipe_jobs
            SET status = 'completed', progress = 100, updated_at = CURRENT_TIMESTAMP
            WHERE id = ?
        ''', (job_id,))
        conn.commit()
        changed = cursor.rowcount > 0
    if changed:
        _job_ended(job_id, 'completed')
    return changed


def delete_job(job_id: str) -> bool:
    """Delete a job record."""
    with get_db() as conn:
        cursor = conn.cursor()
        cursor.execute('DELETE FROM recipe_jobs WHERE id = ?', (job_id,))
        conn.commit()
        return cursor.rowcount > 0


# ===== History Functions =====

_HISTORY_OWNER_COLUMNS = frozenset({'user_id', 'rh.user_id'})


def _history_owner_filter(user_id: Optional[str], is_admin: bool, *,
                          mode: str, column: str = 'user_id') -> tuple[str, list]:
    """Return (sql_fragment, params) limiting recipe_history to what a caller may touch.

    History is per user. Admins see and manage every row. Anyone else reads
    their own rows and the ownerless (NULL) legacy rows, and manages only their
    own. A missing identity matches nothing, admin flag or not: it must never
    widen the scope the way _owner_filter's legacy unscoped mode does.
    """
    if column not in _HISTORY_OWNER_COLUMNS:
        raise ValueError(f'unexpected owner column: {column!r}')
    if mode not in ('read', 'write'):
        raise ValueError(f'unexpected mode: {mode!r}')
    if not user_id:
        return ' AND 0', []
    if is_admin:
        return '', []
    if mode == 'read':
        return f' AND ({column} = ? OR {column} IS NULL)', [user_id]
    return f' AND {column} = ?', [user_id]


def _drop_superseded_history(cursor, rows, *, keep_job: str) -> None:
    """Delete superseded history rows and their finished jobs.

    The same rule as _delete_history_rows: a row's job goes with it only when
    it has the row's owner and has finished, or the Tasks page would list the
    orphaned job as its own failed task. The job being written is kept, and so
    is any job another history row still points at.
    """
    ids = sorted({r['id'] for r in rows})
    if not ids:
        return
    cursor.execute(
        f"DELETE FROM recipe_history WHERE id IN ({','.join('?' for _ in ids)})", ids)
    cursor.execute(
        f"DELETE FROM dismissed_failures WHERE history_id IN ({','.join('?' for _ in ids)})",
        ids)
    finished = ','.join('?' for _ in _FINISHED_JOB_STATES)
    cursor.executemany(
        'DELETE FROM recipe_jobs WHERE id = ? AND id != ? AND user_id IS ?'
        f' AND status IN ({finished})'
        ' AND NOT EXISTS (SELECT 1 FROM recipe_history WHERE job_id = recipe_jobs.id)',
        [(r['job_id'], keep_job, r['user_id']) + _FINISHED_JOB_STATES
         for r in {r['id']: r for r in rows}.values() if r['job_id']],
    )


def create_history_entry(job_id: str, url: str, video_title: Optional[str],
                         recipe_name: Optional[str], recipe_data: Optional[Dict],
                         thumbnail_path: Optional[str], thumbnail_data: Optional[str],
                         status: str, error_message: Optional[str] = None,
                         output_target: Optional[str] = None, *,
                         user_id: Optional[str]) -> Optional[int]:
    """Create a history entry for a completed/failed recipe extraction.

    user_id must be the job's stored owner. The row is written only while that
    job still exists with that owner, so a job deleted in the meantime (with
    its account, say) leaves nothing behind; that returns None.

    Maintains a per-owner, per-URL cleanliness invariant at write time:
    - a success entry removes the same owner's older failed entries for the URL
      (a retry that landed supersedes the attempts that didn't);
    - a failed entry replaces the same owner's previous failure for the URL
      (only the latest error is worth keeping);
    - a success also removes the failed entry the job was retried from, when
      that entry is the job owner's or the owner is an admin. That is how an
      admin's retry clears someone else's failure or a legacy (ownerless) one.
    Other ownerless rows are never removed here. A removed entry takes its
    finished job with it (_drop_superseded_history).
    """
    with get_db() as conn:
        cursor = conn.cursor()
        recipe_json = json.dumps(recipe_data) if recipe_data else None
        cursor.execute('''
            INSERT INTO recipe_history
            (job_id, url, video_title, recipe_name, recipe_data, thumbnail_path,
             thumbnail_data, status, error_message, output_target, user_id)
            SELECT ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?
            WHERE EXISTS (SELECT 1 FROM recipe_jobs WHERE id = ? AND user_id IS ?)
        ''', (job_id, url, video_title, recipe_name, recipe_json, thumbnail_path,
              thumbnail_data, status, error_message, output_target, user_id,
              job_id, user_id))
        if cursor.rowcount == 0:
            conn.rollback()
            return None
        new_id = cursor.lastrowid

        superseded = []
        if status in ('success', 'failed') and user_id is not None:
            superseded += cursor.execute(
                "SELECT id, job_id, user_id FROM recipe_history "
                "WHERE url = ? AND user_id = ? AND status = 'failed' AND id != ?",
                (url, user_id, new_id),
            ).fetchall()
        if status == 'success':
            superseded += cursor.execute('''
                SELECT id, job_id, user_id FROM recipe_history
                WHERE status = 'failed'
                  AND id = (SELECT retry_from_history_id FROM recipe_jobs WHERE id = ?)
                  AND (user_id IS ? OR EXISTS (
                      SELECT 1 FROM users WHERE username = ? AND is_admin = 1))
            ''', (job_id, user_id, user_id)).fetchall()
        _drop_superseded_history(cursor, superseded, keep_job=job_id)
        conn.commit()
        return new_id


_NOT_DISMISSED_SQL = (
    ' AND NOT EXISTS (SELECT 1 FROM dismissed_failures d'
    ' WHERE d.history_id = recipe_history.id AND d.username = ?)'
)


def dismiss_failed_history(history_id: int, *, user_id: Optional[str],
                           is_admin: bool) -> int:
    """Close a failed import on Home for this account, and every copy of its error.

    The same problem often fails several imports and Home shows each text once,
    so closing it covers every failed entry the caller can read with the same
    error message. Nothing is deleted: the entries stay in history and Tasks.
    Returns how many entries were dismissed, 0 when the entry is missing, not
    readable by the caller, or not a failure (same answer for all three).
    """
    if not user_id:
        return 0
    with get_db() as conn:
        cursor = conn.cursor()
        owner_sql, params = _history_owner_filter(user_id, is_admin, mode='read')
        row = cursor.execute(
            "SELECT error_message FROM recipe_history WHERE id = ? AND status = 'failed'"
            + owner_sql, [history_id] + params).fetchone()
        if row is None:
            return 0
        message = (row['error_message'] or '').strip()
        if message:
            owner_sql, params = _history_owner_filter(user_id, is_admin, mode='read')
            ids = [r['id'] for r in cursor.execute(
                "SELECT id FROM recipe_history WHERE status = 'failed'"
                " AND TRIM(error_message) = ?" + owner_sql, [message] + params)]
        else:
            ids = [history_id]
        cursor.executemany(
            'INSERT OR IGNORE INTO dismissed_failures (username, history_id) VALUES (?, ?)',
            [(user_id, hid) for hid in ids])
        conn.commit()
        return len(ids)


def get_history(limit: int = 50, offset: int = 0,
                status_filter: Optional[str] = None,
                search: Optional[str] = None, *,
                user_id: Optional[str], is_admin: bool,
                hide_dismissed: bool = False) -> List[Dict[str, Any]]:
    """Get the recipe history the caller may read, with optional filtering.

    ``hide_dismissed`` leaves out the failures this caller closed on Home.
    """
    with get_db() as conn:
        cursor = conn.cursor()
        owner_sql, params = _history_owner_filter(user_id, is_admin, mode='read')
        query = 'SELECT * FROM recipe_history WHERE 1=1' + owner_sql
        if hide_dismissed:
            query += _NOT_DISMISSED_SQL
            params.append(user_id)
        
        if status_filter:
            query += ' AND status = ?'
            params.append(status_filter)
        
        if search:
            query += ' AND (recipe_name LIKE ? OR video_title LIKE ? OR url LIKE ?)'
            search_pattern = f'%{search}%'
            params.extend([search_pattern, search_pattern, search_pattern])
        
        query += ' ORDER BY created_at DESC LIMIT ? OFFSET ?'
        params.extend([limit, offset])
        
        cursor.execute(query, params)
        results = []
        for row in cursor.fetchall():
            item = dict(row)
            # Parse recipe_data JSON if present
            if item.get('recipe_data'):
                try:
                    item['recipe_data'] = json.loads(item['recipe_data'])
                except json.JSONDecodeError:
                    pass
            results.append(item)
        return results


def get_history_entry(history_id: int, *, user_id: Optional[str], is_admin: bool,
                      mode: str) -> Optional[Dict[str, Any]]:
    """Get a single history entry by ID, if the caller may read or manage it (mode)."""
    with get_db() as conn:
        cursor = conn.cursor()
        owner_sql, owner_params = _history_owner_filter(user_id, is_admin, mode=mode)
        cursor.execute(
            f'SELECT * FROM recipe_history WHERE id = ?{owner_sql}',
            [history_id] + owner_params,
        )
        row = cursor.fetchone()
        if row:
            item = dict(row)
            # Parse recipe_data JSON if present
            if item.get('recipe_data'):
                try:
                    item['recipe_data'] = json.loads(item['recipe_data'])
                except json.JSONDecodeError:
                    pass
            return item
    return None


def get_history_count(status_filter: Optional[str] = None,
                      search: Optional[str] = None, *,
                      user_id: Optional[str], is_admin: bool,
                      hide_dismissed: bool = False) -> int:
    """Count the history entries the caller may read, with optional filtering."""
    with get_db() as conn:
        cursor = conn.cursor()
        owner_sql, params = _history_owner_filter(user_id, is_admin, mode='read')
        query = 'SELECT COUNT(*) FROM recipe_history WHERE 1=1' + owner_sql
        if hide_dismissed:
            query += _NOT_DISMISSED_SQL
            params.append(user_id)
        
        if status_filter:
            query += ' AND status = ?'
            params.append(status_filter)
        
        if search:
            query += ' AND (recipe_name LIKE ? OR video_title LIKE ? OR url LIKE ?)'
            search_pattern = f'%{search}%'
            params.extend([search_pattern, search_pattern, search_pattern])
        
        cursor.execute(query, params)
        return cursor.fetchone()[0]


# Job states after which nothing writes to the job row again (job_manager's
# TERMINAL_STATES). A history entry takes its job with it only from these.
_FINISHED_JOB_STATES = ('completed', 'failed', 'cancelled', 'expired')


class HistoryJobActiveError(Exception):
    """The entry's job is still queued or running, so the entry is kept."""


def _delete_history_rows(history_ids: List[int], *, user_id: Optional[str],
                         is_admin: bool) -> tuple[int, int]:
    """Delete the listed entries the caller may manage, with their finished jobs.

    The Tasks page lists jobs next to history, so a failed entry whose job row
    survived came back as that job after a reload. The job goes in the same
    transaction, but only when it belongs to the entry's owner (the entry's
    write scope is the authority) and has finished. An entry whose job is
    still queued, running, waiting for approval or uploading is kept: the job
    would write over a deleted row, and it is cancelled from its own row.

    Returns (entries deleted, entries kept because their job is active).
    """
    if not history_ids:
        return 0, 0
    owner_sql, owner_params = _history_owner_filter(
        user_id, is_admin, mode='write', column='rh.user_id')
    marks = ','.join('?' for _ in history_ids)
    finished = ','.join('?' for _ in _FINISHED_JOB_STATES)
    with get_db() as conn:
        cursor = conn.cursor()
        # Write lock first, so no job changes state between the check and the
        # deletes.
        cursor.execute('BEGIN IMMEDIATE')
        try:
            rows = cursor.execute(
                f'SELECT rh.id, rj.id AS job_id, rj.status AS job_status'
                f' FROM recipe_history rh LEFT JOIN recipe_jobs rj'
                f' ON rj.id = rh.job_id AND rj.user_id IS rh.user_id'
                f' WHERE rh.id IN ({marks}){owner_sql}',
                list(history_ids) + owner_params,
            ).fetchall()
            active = {r['id'] for r in rows
                      if r['job_id'] and r['job_status'] not in _FINISHED_JOB_STATES}
            doomed = [r['id'] for r in rows if r['id'] not in active]
            jobs = sorted({r['job_id'] for r in rows
                           if r['job_id'] and r['id'] not in active})
            if doomed:
                cursor.execute(
                    f"DELETE FROM recipe_history WHERE id IN ({','.join('?' for _ in doomed)})",
                    doomed,
                )
                cursor.execute(
                    f"DELETE FROM dismissed_failures"
                    f" WHERE history_id IN ({','.join('?' for _ in doomed)})",
                    doomed,
                )
            if jobs:
                cursor.execute(
                    f"DELETE FROM recipe_jobs WHERE id IN ({','.join('?' for _ in jobs)})"
                    f' AND status IN ({finished})',
                    jobs + list(_FINISHED_JOB_STATES),
                )
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
    return len(doomed), len(active)


def delete_history_entry(history_id: int, *, user_id: Optional[str],
                         is_admin: bool) -> bool:
    """Delete a history entry the caller may manage, and its finished job.

    False if there was no such entry. Raises HistoryJobActiveError, deleting
    nothing, while the entry's job is still active.
    """
    deleted, active = _delete_history_rows([history_id], user_id=user_id,
                                           is_admin=is_admin)
    if active:
        raise HistoryJobActiveError(history_id)
    return deleted > 0


def delete_history_entries_bulk(history_ids: List[int], *, user_id: Optional[str],
                                is_admin: bool) -> int:
    """Delete the listed entries the caller may manage, with their finished jobs.

    Entries the caller may not manage, and entries whose job is still active,
    are skipped. Returns how many entries were actually deleted.
    """
    return _delete_history_rows(history_ids, user_id=user_id, is_admin=is_admin)[0]


def _combined_filters(status_filter: Optional[str], search: Optional[str], *,
                      user_id: Optional[str], is_admin: bool) -> tuple[str, list, str, list]:
    """WHERE clauses for both halves of the combined history-and-jobs view.

    Shared by the listing and its count so the total always matches the pages.
    History uses the read scope. Jobs keep their usual visibility (own and
    ownerless) but a missing identity sees none, and a job is folded into its
    history entry only when the caller can see that entry.
    """
    history_sql, history_params = _history_owner_filter(
        user_id, is_admin, mode='read', column='rh.user_id')
    if user_id:
        job_owner_sql, job_owner_params = _owner_filter(user_id, is_admin, column='rj.user_id')
    else:
        job_owner_sql, job_owner_params = ' AND 0', []

    jobs_sql = (
        " AND rj.status NOT IN ('completed', 'failed')" + job_owner_sql
        + ' AND NOT EXISTS (SELECT 1 FROM recipe_history rh'
        + ' WHERE rh.job_id = rj.id' + history_sql + ')'
    )
    jobs_params = job_owner_params + history_params
    history_params = list(history_params)

    if status_filter == 'success':
        history_sql += ' AND rh.status = ?'
        history_params.append('success')
        jobs_sql += ' AND 0'
    elif status_filter == 'failed':
        history_sql += ' AND rh.status = ?'
        history_params.append('failed')
        jobs_sql += ' AND rj.status = ?'
        jobs_params.append('failed')
    elif status_filter == 'cancelled':
        history_sql += ' AND 0'
        jobs_sql += ' AND rj.status = ?'
        jobs_params.append('cancelled')
    elif status_filter == 'pending':
        history_sql += ' AND 0'
        jobs_sql += ' AND rj.status IN (?, ?)'
        jobs_params.extend(['pending', 'queued'])
    elif status_filter == 'processing':
        history_sql += ' AND 0'
        jobs_sql += ' AND rj.status NOT IN (?, ?, ?, ?)'
        jobs_params.extend(['completed', 'failed', 'cancelled', 'pending'])

    if search:
        pattern = f'%{search}%'
        history_sql += ' AND (rh.recipe_name LIKE ? OR rh.video_title LIKE ? OR rh.url LIKE ?)'
        history_params.extend([pattern, pattern, pattern])
        jobs_sql += ' AND (rj.video_title LIKE ? OR rj.url LIKE ?)'
        jobs_params.extend([pattern, pattern])

    return history_sql, history_params, jobs_sql, jobs_params


def get_combined_history_and_jobs(limit: int = 50, offset: int = 0,
                                   status_filter: Optional[str] = None,
                                   search: Optional[str] = None, *,
                                   user_id: Optional[str],
                                   is_admin: bool) -> List[Dict[str, Any]]:
    """Get combined view of recipe history and active/cancelled jobs.

    This provides a unified view showing:
    - Completed/failed recipes from recipe_history the caller may read
    - In-progress jobs from recipe_jobs
    - Cancelled jobs from recipe_jobs

    Rows carry their owner as user_id so the caller can work out what it may
    manage; it is not meant to reach a client.
    """
    history_sql, history_params, jobs_sql, jobs_params = _combined_filters(
        status_filter, search, user_id=user_id, is_admin=is_admin)
    with get_db() as conn:
        cursor = conn.cursor()
        cursor.execute(f'''
            SELECT * FROM (
                SELECT
                    'history' as source_type,
                    rh.id,
                    rh.job_id,
                    rh.url,
                    rh.video_title,
                    rh.recipe_name,
                    rh.recipe_data,
                    rh.thumbnail_path,
                    rh.thumbnail_data,
                    rh.status,
                    rh.error_message,
                    rh.output_target,
                    rh.created_at,
                    NULL as progress,
                    NULL as current_stage,
                    NULL as stage_message,
                    rh.created_at as updated_at,
                    rh.user_id
                FROM recipe_history rh
                WHERE 1=1{history_sql}
                UNION ALL
                SELECT
                    'job' as source_type,
                    NULL as id,
                    rj.id as job_id,
                    rj.url,
                    rj.video_title,
                    NULL as recipe_name,
                    NULL as recipe_data,
                    NULL as thumbnail_path,
                    NULL as thumbnail_data,
                    rj.status,
                    rj.error_message,
                    NULL as output_target,
                    rj.created_at,
                    rj.progress,
                    rj.current_stage,
                    rj.stage_message,
                    rj.updated_at,
                    rj.user_id
                FROM recipe_jobs rj
                WHERE 1=1{jobs_sql}
            ) combined
            ORDER BY
                CASE
                    WHEN status IN ('pending', 'processing', 'info', 'download', 'transcribe',
                                    'visual', 'image', 'evaluate', 'preview', 'upload') THEN 0
                    WHEN status = 'cancelled' THEN 1
                    ELSE 2
                END,
                updated_at DESC
            LIMIT ? OFFSET ?
        ''', history_params + jobs_params + [limit, offset])

        results = []
        for row in cursor.fetchall():
            item = dict(row)
            # Parse recipe_data JSON if present
            if item.get('recipe_data'):
                try:
                    item['recipe_data'] = json.loads(item['recipe_data'])
                except json.JSONDecodeError:
                    pass
            results.append(item)
        return results


def get_combined_history_and_jobs_count(status_filter: Optional[str] = None,
                                         search: Optional[str] = None, *,
                                         user_id: Optional[str],
                                         is_admin: bool) -> int:
    """Count what get_combined_history_and_jobs would list for the caller."""
    history_sql, history_params, jobs_sql, jobs_params = _combined_filters(
        status_filter, search, user_id=user_id, is_admin=is_admin)
    with get_db() as conn:
        cursor = conn.cursor()
        cursor.execute(
            f'SELECT (SELECT COUNT(*) FROM recipe_history rh WHERE 1=1{history_sql})'
            f' + (SELECT COUNT(*) FROM recipe_jobs rj WHERE 1=1{jobs_sql})',
            history_params + jobs_params,
        )
        return cursor.fetchone()[0]


def delete_job_entry(job_id: str) -> bool:
    """Delete a job entry."""
    with get_db() as conn:
        cursor = conn.cursor()
        cursor.execute('DELETE FROM recipe_jobs WHERE id = ?', (job_id,))
        conn.commit()
        return cursor.rowcount > 0


def delete_jobs_bulk(job_ids: List[str]) -> int:
    """Delete multiple job entries. Returns count of deleted entries."""
    if not job_ids:
        return 0
    with get_db() as conn:
        cursor = conn.cursor()
        placeholders = ','.join(['?' for _ in job_ids])
        cursor.execute(f'DELETE FROM recipe_jobs WHERE id IN ({placeholders})', job_ids)
        conn.commit()
        return cursor.rowcount


def cleanup_old_jobs(hours: int = 24) -> int:
    """Clean up jobs older than specified hours that are completed/failed/cancelled."""
    with get_db() as conn:
        cursor = conn.cursor()
        cursor.execute('''
            DELETE FROM recipe_jobs
            WHERE status IN ('completed', 'failed', 'cancelled')
            AND updated_at < datetime('now', ? || ' hours')
        ''', (f'-{hours}',))
        conn.commit()
        return cursor.rowcount


def find_stranded_approvals() -> List[str]:
    """Awaiting-approval jobs whose approval row resolved without them.

    Catches jobs stranded between the sweeper's two writes (upload row
    flipped to expired, job state not yet updated) or any similar teardown.

    A ``confirmed`` row is not stranded: the user already approved it and the
    upload worker has not claimed the job yet. Treating that as expired
    cancelled the upload and left nothing in Mealie.
    """
    with get_db() as conn:
        cursor = conn.cursor()
        cursor.execute('''
            SELECT rj.id FROM recipe_jobs rj
            WHERE rj.status = 'awaiting_approval'
            AND NOT EXISTS (
                SELECT 1 FROM pending_uploads pu
                WHERE pu.job_id = rj.id
                  AND pu.status IN ('pending', 'confirmed')
            )
        ''')
        return [r['id'] for r in cursor.fetchall()]


def extend_leases(job_ids: List[str], *, minutes: int = 10) -> int:
    """Heartbeat: push the liveness lease forward for live workers."""
    if not job_ids:
        return 0
    marks = ','.join('?' for _ in job_ids)
    with get_db() as conn:
        cursor = conn.cursor()
        cursor.execute(f'''
            UPDATE recipe_jobs SET lease_expires_at = datetime('now', ?)
            WHERE id IN ({marks})
            AND status IN ('running', 'uploading')
        ''', [f'+{int(minutes)} minutes', *job_ids])
        conn.commit()
        return cursor.rowcount


def sweep_stale_leases(*, max_attempts: int = 3,
                       backoff_base_seconds: int = 60) -> Dict[str, int]:
    """Requeue running jobs whose worker lease lapsed; fail repeat losers."""
    requeued = given_up = 0
    gave_up_ids: list[str] = []
    with get_db() as conn:
        cursor = conn.cursor()
        cursor.execute('''
            SELECT id, attempts FROM recipe_jobs
            WHERE status = 'running'
            AND lease_expires_at IS NOT NULL
            AND lease_expires_at < datetime('now')
        ''')
        stale = cursor.fetchall()
        for row in stale:
            attempts = (row['attempts'] or 0) + 1
            if attempts <= max_attempts:
                delay = backoff_base_seconds * (2 ** (attempts - 1))
                cursor.execute('''
                    UPDATE recipe_jobs SET
                        status = 'queued',
                        attempts = ?,
                        next_run_at = datetime('now', ?),
                        lease_expires_at = NULL,
                        progress = 0,
                        stage_message = 'Recovered; waiting to retry',
                        error_message = 'Worker lease lost - retry scheduled',
                        updated_at = CURRENT_TIMESTAMP
                    WHERE id = ?
                ''', (attempts, f'+{delay} seconds', row['id']))
                requeued += 1
            else:
                cursor.execute('''
                    UPDATE recipe_jobs SET
                        status = 'failed',
                        attempts = ?,
                        lease_expires_at = NULL,
                        error_message = 'Worker lost repeatedly; giving up',
                        state_changed_at = CURRENT_TIMESTAMP,
                        updated_at = CURRENT_TIMESTAMP
                    WHERE id = ?
                ''', (attempts, row['id']))
                given_up += 1
                gave_up_ids.append(row['id'])
        conn.commit()
    for job_id in gave_up_ids:
        _job_ended(job_id, 'failed')
    return {'requeued': requeued, 'failed': given_up}


def expire_due_approvals() -> List[str]:
    """Approvals are not limited by time.

    A recipe stays in ``awaiting_approval`` until someone confirms or rejects
    it. Kept so the sweeper can still call one function for this pass.
    """
    return []


def list_jobs_by_states(states: List[str], *, user_id: Optional[str] = None,
                        is_admin: bool = False, limit: int = 100,
                        offset: int = 0,
                        updated_since_hours: Optional[int] = None) -> List[Dict[str, Any]]:
    """Unified task listing across explicit status values."""
    if not states:
        return []
    placeholders = ','.join('?' for _ in states)
    owner_sql, owner_params = _owner_filter(user_id, is_admin)
    since_sql, since_param = '', []
    if updated_since_hours is not None:
        since_sql = (" AND updated_at >= datetime('now', ?) ")
        since_param = [f'-{int(updated_since_hours)} hours']
    with get_db() as conn:
        cursor = conn.cursor()
        cursor.execute(f'''
            SELECT * FROM recipe_jobs
            WHERE status IN ({placeholders}){owner_sql}{since_sql}
            ORDER BY
                CASE WHEN status = 'queued' THEN 0 ELSE 1 END,
                queue_priority DESC, created_at ASC, rowid ASC
            LIMIT ? OFFSET ?
        ''', [*states, *owner_params, *since_param, limit, offset])
        jobs = [dict(row) for row in cursor.fetchall()]

    waiting_ids = [j['id'] for j in jobs if j['status'] == 'awaiting_approval']
    uploads_by_job: Dict[str, Dict[str, Any]] = {}
    if waiting_ids:
        marks = ','.join('?' for _ in waiting_ids)
        with get_db() as conn:
            cursor = conn.cursor()
            cursor.execute(
                f'SELECT id, job_id, expires_at FROM pending_uploads '
                f"WHERE job_id IN ({marks}) AND status = 'pending'",
                waiting_ids,
            )
            uploads_by_job = {r['job_id']: dict(r) for r in cursor.fetchall()}

    for job in jobs:
        if job['status'] == 'queued':
            job['queue_position'] = get_queue_position(job['id'])
        if job['status'] == 'awaiting_approval' and job['id'] in uploads_by_job:
            up = uploads_by_job[job['id']]
            job['pending_upload_id'] = up['id']
            job['approval_expires_at'] = up['expires_at']
    return jobs


def count_jobs_by_states(*, user_id: Optional[str] = None,
                         is_admin: bool = False) -> Dict[str, int]:
    """Status -> count map, owner-scoped."""
    owner_sql, owner_params = _owner_filter(user_id, is_admin)
    with get_db() as conn:
        cursor = conn.cursor()
        cursor.execute(
            f'SELECT status, COUNT(*) AS n FROM recipe_jobs '
            f'WHERE 1=1{owner_sql} GROUP BY status',
            owner_params,
        )
        return {row['status']: row['n'] for row in cursor.fetchall()}


def update_job_priority(job_id: str, priority: int, *,
                        user_id: Optional[str] = None,
                        is_admin: bool = False) -> bool:
    """Reorder a still-queued job."""
    owner_sql, owner_params = _owner_filter(user_id, is_admin)
    with get_db() as conn:
        cursor = conn.cursor()
        cursor.execute(
            "UPDATE recipe_jobs SET queue_priority = ?, "
            "updated_at = CURRENT_TIMESTAMP "
            "WHERE id = ? AND status = 'queued'" + owner_sql,
            [priority, job_id, *owner_params],
        )
        conn.commit()
        return cursor.rowcount > 0


# ===== Pending Upload Functions =====

def create_pending_upload(upload_id: str, job_id: str, recipe_data: Dict,
                          image_path: Optional[str], image_candidates: List[str],
                          output_target: str, best_image_index: int = 0,
                          timeout_minutes: int | None = None,
                          user_id: Optional[str] = None, *,
                          require_job: bool = False) -> bool:
    """Create a pending upload waiting for confirmation.

    There is no approval deadline. ``timeout_minutes`` is accepted so existing
    callers keep working, and it is not stored.

    With ``require_job``, the row is written only while the job still exists
    with ``user_id`` as its owner, and False comes back otherwise. A job whose
    account was deleted mid-extraction then leaves nothing behind; an upload
    with no owner would be readable by every account.
    """
    del timeout_minutes
    with get_db() as conn:
        cursor = conn.cursor()
        recipe_json = json.dumps(recipe_data)
        candidates_json = json.dumps(image_candidates) if image_candidates else None
        params = (upload_id, job_id, recipe_json, image_path, candidates_json,
                  output_target, best_image_index, best_image_index, user_id)
        guard = ''
        if require_job:
            guard = ' WHERE EXISTS (SELECT 1 FROM recipe_jobs WHERE id = ? AND user_id IS ?)'
            params += (job_id, user_id)
        cursor.execute('''
            INSERT INTO pending_uploads
            (id, job_id, recipe_data, image_path, image_candidates, output_target,
             selected_image_index, best_image_index, status, expires_at, user_id)
            SELECT ?, ?, ?, ?, ?, ?, ?, ?, 'pending', NULL, ?''' + guard, params)
        conn.commit()
        return cursor.rowcount > 0


def get_pending_upload(upload_id: str, *, user_id: Optional[str] = None,
                       is_admin: bool = False) -> Optional[Dict[str, Any]]:
    """Get a pending upload by ID."""
    with get_db() as conn:
        cursor = conn.cursor()
        owner_sql, owner_params = _owner_filter(user_id, is_admin,
                                                column='pu.user_id')
        cursor.execute(
            f'SELECT * FROM pending_uploads pu WHERE pu.id = ?{owner_sql}',
            [upload_id] + owner_params,
        )
        row = cursor.fetchone()
        if row:
            item = dict(row)
            # Parse JSON fields
            if item.get('recipe_data'):
                try:
                    item['recipe_data'] = json.loads(item['recipe_data'])
                except json.JSONDecodeError:
                    pass
            if item.get('image_candidates'):
                try:
                    item['image_candidates'] = json.loads(item['image_candidates'])
                except json.JSONDecodeError:
                    item['image_candidates'] = []
            return item
    return None


def get_pending_upload_by_job(job_id: str) -> Optional[Dict[str, Any]]:
    """Get the most recent pending upload record for a job."""
    with get_db() as conn:
        cursor = conn.cursor()
        cursor.execute(
            'SELECT * FROM pending_uploads WHERE job_id = ? '
            'ORDER BY created_at DESC, rowid DESC LIMIT 1',
            (job_id,),
        )
        row = cursor.fetchone()
        if row:
            item = dict(row)
            if item.get('recipe_data'):
                try:
                    item['recipe_data'] = json.loads(item['recipe_data'])
                except json.JSONDecodeError:
                    pass
            if item.get('image_candidates'):
                try:
                    item['image_candidates'] = json.loads(item['image_candidates'])
                except json.JSONDecodeError:
                    item['image_candidates'] = []
            return item
    return None


def get_pending_uploads(*, user_id: Optional[str] = None,
                        is_admin: bool = False) -> List[Dict[str, Any]]:
    """Get all pending uploads that haven't expired."""
    with get_db() as conn:
        cursor = conn.cursor()
        owner_sql, owner_params = _owner_filter(user_id, is_admin,
                                                column='pu.user_id')
        cursor.execute(f'''
            SELECT pu.*, rj.url, rj.video_title
            FROM pending_uploads pu
            LEFT JOIN recipe_jobs rj ON pu.job_id = rj.id
            WHERE pu.status = 'pending'{owner_sql}
            ORDER BY pu.created_at DESC
        ''', owner_params)
        results = []
        for row in cursor.fetchall():
            item = dict(row)
            # Parse JSON fields
            if item.get('recipe_data'):
                try:
                    item['recipe_data'] = json.loads(item['recipe_data'])
                except json.JSONDecodeError:
                    pass
            if item.get('image_candidates'):
                try:
                    item['image_candidates'] = json.loads(item['image_candidates'])
                except json.JSONDecodeError:
                    item['image_candidates'] = []
            results.append(item)
        return results


def update_pending_upload_recipe(upload_id: str, recipe_data: Dict) -> bool:
    """Replace recipe JSON for a still-pending confirmation."""
    with get_db() as conn:
        cursor = conn.cursor()
        cursor.execute(
            '''
            UPDATE pending_uploads
            SET recipe_data = ?
            WHERE id = ? AND status = 'pending'
            ''',
            (json.dumps(recipe_data), upload_id),
        )
        conn.commit()
        return cursor.rowcount > 0


MAX_IMAGE_CANDIDATES = 24


def add_pending_upload_candidate(upload_id: str, path: str) -> Optional[int]:
    """Append an image to a still-pending upload's choices; its index, or None.

    None when the upload is no longer pending or already holds
    MAX_IMAGE_CANDIDATES images. An upload with a single image and no
    candidate list (a web page import) gets that image as choice 0 first, so
    the index the review dialog already shows for it stays valid.
    """
    with get_db() as conn:
        cursor = conn.cursor()
        cursor.execute('BEGIN IMMEDIATE')
        row = cursor.execute(
            "SELECT image_path, image_candidates FROM pending_uploads "
            "WHERE id = ? AND status = 'pending'", (upload_id,)).fetchone()
        if row is None:
            conn.rollback()
            return None
        try:
            candidates = json.loads(row['image_candidates'] or '[]') or []
        except (TypeError, ValueError):
            candidates = []
        if not candidates and row['image_path']:
            candidates = [row['image_path']]
        if len(candidates) >= MAX_IMAGE_CANDIDATES:
            conn.rollback()
            return None
        candidates.append(path)
        cursor.execute("UPDATE pending_uploads SET image_candidates = ? WHERE id = ?",
                       (json.dumps(candidates), upload_id))
        conn.commit()
        return len(candidates) - 1


def confirm_pending_upload(upload_id: str, selected_image_index: Optional[int] = None) -> bool:
    """Mark a pending upload as confirmed."""
    with get_db() as conn:
        cursor = conn.cursor()
        if selected_image_index is not None:
            cursor.execute('''
                UPDATE pending_uploads
                SET status = 'confirmed', selected_image_index = ?
                WHERE id = ? AND status = 'pending'
            ''', (selected_image_index, upload_id))
        else:
            cursor.execute('''
                UPDATE pending_uploads
                SET status = 'confirmed'
                WHERE id = ? AND status = 'pending'
            ''', (upload_id,))
        conn.commit()
        return cursor.rowcount > 0


def cancel_pending_upload(upload_id: str) -> bool:
    """Mark a pending upload as cancelled."""
    with get_db() as conn:
        cursor = conn.cursor()
        cursor.execute('''
            UPDATE pending_uploads
            SET status = 'cancelled'
            WHERE id = ? AND status = 'pending'
        ''', (upload_id,))
        conn.commit()
        return cursor.rowcount > 0


def delete_pending_upload(upload_id: str) -> bool:
    """Delete a pending upload record."""
    with get_db() as conn:
        cursor = conn.cursor()
        cursor.execute('DELETE FROM pending_uploads WHERE id = ?', (upload_id,))
        conn.commit()
        return cursor.rowcount > 0


def cleanup_expired_pending_uploads() -> int:
    """Approvals are not expired on a timer. Returns 0."""
    return 0


class FamilyEnded(Exception):
    """The app sign-in family behind a push subscribe ended before the row was saved."""


# A sign-in family is live while it has an unspent, unrevoked, unexpired tip
# (the same test mobile_auth applies). `{fam}` is the SQL expression for its id.
_LIVE_FAMILY_SQL = (
    'EXISTS (SELECT 1 FROM mobile_refresh_tokens AS t '
    'WHERE t.family_id = {fam} AND t.used_at IS NULL '
    'AND t.revoked_at IS NULL AND t.expires_at > ?)'
)


def save_push_subscription(
    username: str, endpoint: str, p256dh: str, auth_key: str, lang: Optional[str] = None,
    family_id: Optional[str] = None,
) -> Optional[bool]:
    """Store a subscription. True when saved, None when another user holds it, False on error.

    The endpoint comes from the client, so it is no proof of ownership: an
    existing row moves to another user only when the posted keys match the
    stored ones. The auth secret is known only to the subscribing browser and
    this server, so matching keys mean the caller has that browser's
    subscription. Otherwise the row stays put, and its owner keeps receiving.
    `family_id` is the app sign-in family behind the request, if any: revoking
    that family deletes the row (delete_family_push_subscriptions).

    Raises FamilyEnded when `family_id` is no longer live. The request
    authenticated earlier, in its own read; a revocation that committed since
    has already deleted the family's rows, so saving now would bring one back
    for a signed-out device. The check and the insert share one write
    transaction, which a revocation cannot interleave with.
    """
    try:
        with get_db() as conn:
            cursor = conn.cursor()
            cursor.execute('BEGIN IMMEDIATE')
            if family_id is not None and cursor.execute(
                    'SELECT ' + _LIVE_FAMILY_SQL.format(fam='?'),
                    (family_id, int(time.time()))).fetchone()[0] == 0:
                conn.rollback()
                raise FamilyEnded(family_id)
            cursor.execute('''
                INSERT INTO push_subscriptions (username, endpoint, p256dh, auth, lang, family_id)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(endpoint) DO UPDATE SET
                    username = excluded.username,
                    p256dh = excluded.p256dh,
                    auth = excluded.auth,
                    lang = excluded.lang,
                    family_id = excluded.family_id
                WHERE push_subscriptions.username = excluded.username
                   OR (push_subscriptions.p256dh = excluded.p256dh
                       AND push_subscriptions.auth = excluded.auth)
            ''', (username, endpoint, p256dh, auth_key, lang, family_id))
            conn.commit()
            return True if cursor.rowcount > 0 else None
    except sqlite3.Error:
        return False


def set_push_subscription_language(username: str, endpoint: str, lang: Optional[str]) -> bool:
    """Change a device's notification language; only its owner can, and nothing moves."""
    with get_db() as conn:
        cursor = conn.cursor()
        cursor.execute(
            'UPDATE push_subscriptions SET lang = ? WHERE endpoint = ? AND username = ?',
            (lang, endpoint, username),
        )
        conn.commit()
        return cursor.rowcount > 0


def get_push_subscriptions(username: str) -> List[Dict[str, Any]]:
    with get_db() as conn:
        cursor = conn.cursor()
        cursor.execute(
            'SELECT endpoint, p256dh, auth, lang FROM push_subscriptions WHERE username = ?',
            (username,),
        )
        return [dict(row) for row in cursor.fetchall()]


def delete_push_subscription(endpoint: str, username: Optional[str] = None) -> bool:
    """Remove a push subscription, optionally scoped to its owner.

    Endpoints arrive from the client, so the HTTP path must always pass a
    username -- without it any signed-in user could unsubscribe someone else's
    device by quoting their endpoint. The unscoped form is for server-side
    pruning, where the endpoint was read out of this table to begin with.
    """
    with get_db() as conn:
        cursor = conn.cursor()
        if username is None:
            cursor.execute(
                'DELETE FROM push_subscriptions WHERE endpoint = ?',
                (endpoint,),
            )
        else:
            cursor.execute(
                'DELETE FROM push_subscriptions WHERE endpoint = ? AND username = ?',
                (endpoint, username),
            )
        conn.commit()
        return cursor.rowcount > 0


# ===== Mobile Auth Nonces (single-use OIDC state for the Android app) =====

def delete_expired_mobile_nonces(replay_grace_hours: int = 24) -> None:
    """Prune nonces well past expiry.

    Spent nonces are kept for `replay_grace_hours` beyond their expiry so that
    `mobile_nonce_exists` can still recognise a replay rather than silently
    treating it as an unknown state.
    """
    with get_db() as conn:
        conn.execute(
            "DELETE FROM mobile_auth_nonces WHERE expires_at <= datetime('now', ?)",
            (f'-{int(replay_grace_hours)} hours',),
        )
        conn.commit()


def save_mobile_nonce(nonce: str, redirect_uri: str, ttl_minutes: int = 10, *,
                      code_challenge: str | None) -> bool:
    try:
        with get_db() as conn:
            conn.execute(
                '''INSERT INTO mobile_auth_nonces
                       (nonce, redirect_uri, expires_at, code_challenge)
                   VALUES (?, ?, datetime('now', ?), ?)''',
                (nonce, redirect_uri, f'+{int(ttl_minutes)} minutes', code_challenge),
            )
            conn.commit()
            return True
    except sqlite3.Error:
        return False


def consume_mobile_nonce(nonce: str) -> Dict[str, Any] | None:
    """Atomically claim a live, unused nonce; None if unknown/expired/spent.

    The single UPDATE ... RETURNING is what makes the nonce single-use: two
    concurrent callbacks racing on the same state can never both win.
    """
    with get_db() as conn:
        cursor = conn.cursor()
        cursor.execute(
            '''UPDATE mobile_auth_nonces
               SET used_at = CURRENT_TIMESTAMP
               WHERE nonce = ?
                 AND used_at IS NULL
                 AND expires_at > CURRENT_TIMESTAMP
               RETURNING redirect_uri, code_challenge''',
            (nonce,),
        )
        row = cursor.fetchone()
        conn.commit()
        if not row:
            return None
        return {'redirect_uri': row[0], 'code_challenge': row[1]}


# ===== Mobile refresh-token families (rotation lives in mobile_auth) =====

# How long a spent refresh token still answers with its family's current pair,
# so a response lost in transit does not cost the app its session. Rows are
# also kept this long past expiry before pruning.
GRACE_SECONDS = 60


_family_revoked_hooks: list[Callable[[list[str]], None]] = []


def on_families_revoked(hook: Callable[[list[str]], None]) -> None:
    """Register `hook(family_ids)`, called after a revocation has committed.

    The app uses it to close the Socket.IO connections of the WebView sessions
    handed off from those families; this layer cannot import the socket server.
    """
    _family_revoked_hooks.append(hook)


def delete_family_push_subscriptions(family_ids: Iterable[str]) -> int:
    """Delete the push subscriptions the app made under these sign-in families.

    A signed-out or revoked device stops receiving even when its own
    unsubscribe never arrived, and its endpoint is free for the next account.
    """
    ids = list(family_ids)
    if not ids:
        return 0
    with get_db() as conn:
        cursor = conn.cursor()
        cursor.execute(
            'DELETE FROM push_subscriptions WHERE family_id IN (%s)' % ','.join('?' * len(ids)),
            ids,
        )
        conn.commit()
        return cursor.rowcount


def families_revoked(family_ids: Iterable[str]) -> None:
    """Delete the families' push subscriptions, then run the revocation hooks.

    Call only after the commit. A failure is logged, never raised: the
    revocation itself has happened.
    """
    ids = sorted({fid for fid in family_ids if fid})
    if not ids:
        return
    try:
        delete_family_push_subscriptions(ids)
    except sqlite3.Error:
        logging.getLogger('pick-a-recipe.auth').exception(
            'could not delete the push subscriptions of revoked families')
    for hook in list(_family_revoked_hooks):
        try:
            hook(ids)
        except Exception:
            logging.getLogger('pick-a-recipe.auth').exception(
                'family revocation hook failed')


def revoke_user_families(username: str, *, except_family: Optional[str] = None,
                         conn: Optional[sqlite3.Connection] = None) -> list[str]:
    """Revoke every app sign-in of `username`, apart from `except_family`.

    Returns the ids of the families that had a row revoked. Pass `conn` to run
    inside the caller's open transaction; it is then left to the caller to
    commit and then call families_revoked() with the result. Without `conn`
    this does both. Rows already revoked keep their original time.
    """
    sql = ('UPDATE mobile_refresh_tokens SET revoked_at = ? '
           'WHERE username = ? AND revoked_at IS NULL')
    params: list = [int(time.time()), username]
    if except_family is not None:
        sql += ' AND family_id != ?'
        params.append(except_family)
    sql += ' RETURNING family_id'
    if conn is not None:
        return sorted({row[0] for row in conn.execute(sql, params).fetchall()})
    with get_db() as own:
        ids = sorted({row[0] for row in own.execute(sql, params).fetchall()})
        own.commit()
    families_revoked(ids)
    return ids


def delete_expired_mobile_refresh_tokens() -> int:
    """Prune refresh-token rows once they are past expiry and the grace margin.

    In the same transaction, delete the app push subscriptions whose family is
    no longer live. That covers a family that simply expired (no revocation
    ran, so nothing else deletes its rows) and, as a sweep, any row whose
    family has no live tip at all: revoked while the delete failed, or already
    pruned. Without it the row keeps receiving for a dead sign-in and holds
    its endpoint against the next account. Browser rows (family_id NULL) are
    never touched.
    """
    now = int(time.time())
    with get_db() as conn:
        conn.execute('BEGIN IMMEDIATE')
        conn.execute(
            'DELETE FROM push_subscriptions WHERE family_id IS NOT NULL AND NOT '
            + _LIVE_FAMILY_SQL.format(fam='push_subscriptions.family_id'),
            (now,),
        )
        count = conn.execute(
            'DELETE FROM mobile_refresh_tokens WHERE expires_at <= ?',
            (now - GRACE_SECONDS,),
        ).rowcount
        conn.commit()
        return count


def prune_web_session_codes(cursor: sqlite3.Cursor, now: int) -> int:
    """Delete expired web-session codes inside the caller's transaction."""
    return cursor.execute(
        'DELETE FROM mobile_web_session_codes WHERE expires_at <= ?', (now,),
    ).rowcount


def mobile_nonce_exists(nonce: str) -> bool:
    """True if this state was ever issued as a mobile nonce, spent or not.

    Lets the callback answer a replayed or expired mobile state with an error
    instead of falling through to the browser sign-in flow.
    """
    with get_db() as conn:
        cursor = conn.cursor()
        cursor.execute('SELECT 1 FROM mobile_auth_nonces WHERE nonce = ?', (nonce,))
        return cursor.fetchone() is not None


# Initialize database on module import
init_db()
