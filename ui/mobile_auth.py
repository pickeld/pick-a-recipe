"""Mobile JWT issuance, rotation and revocation.

The app signs in once per device and gets a refresh-token family: every
refresh spends the token it presents and hands back the family's next one.
Tokens are HS256-signed with JWT_SECRET_KEY; without that env var the whole
mobile surface stays disabled.

Neither tokens nor their hashes are stored. A pair is derived from its
mobile_refresh_tokens row alone, so a token replayed inside the grace window
gets back exactly the bytes it was first sent. Replaying one after that is
taken as theft and ends the family.
"""

import enum
import hashlib
import logging
import os
import secrets
import time
import unicodedata

import jwt

import account_role

from database import (  # noqa: F401
    GRACE_SECONDS, families_revoked, get_db, prune_web_session_codes,
    revoke_user_families,
)

ACCESS_TTL_SECONDS = 900
REFRESH_TTL_SECONDS = 30 * 24 * 3600
FAMILY_LIFETIME_SECONDS = 90 * 24 * 3600
DEVICE_LABEL_MAX = 64
WEB_CODE_TTL_SECONDS = 60
WEB_CODE_CAP = 5
# token_urlsafe(32) is 43 characters; anything far longer is not one of ours.
_MAX_CODE_LENGTH = 128

_ALGORITHM = 'HS256'
_TYPE_CLAIM = 'type'
_PLATFORMS = frozenset({'android', 'ios'})
# Bounds the walk to a family's tip, so a corrupted chain cannot loop.
_MAX_CHAIN = 64

log = logging.getLogger('pick-a-recipe.mobile-auth')


class RotationStatus(enum.Enum):
    FRESH = 'fresh'
    GRACE = 'grace'
    REUSE = 'reuse'
    REVOKED = 'revoked'
    EXPIRED = 'expired'
    INVALID = 'invalid'


def mobile_auth_enabled() -> bool:
    return bool(os.environ.get('JWT_SECRET_KEY', '').strip())


def _new_id() -> str:
    return secrets.token_urlsafe(18)


def clean_device_label(label) -> str | None:
    """A label safe to store and show: printable, trimmed, at most 64 characters."""
    if not isinstance(label, str):
        return None
    kept = ''.join(ch for ch in label
                   if unicodedata.category(ch) not in ('Cc', 'Cf', 'Cs'))
    kept = kept.strip()[:DEVICE_LABEL_MAX].strip()
    return kept or None


def _encode(row, kind: str, jti: str, exp: int) -> str:
    # Claim order is fixed so a row always encodes to the same bytes.
    claims = {
        'sub': row['username'],
        'iat': row['issued_at'],
        _TYPE_CLAIM: kind,
        'exp': exp,
        'jti': jti,
        'fam': row['family_id'],
    }
    return jwt.encode(claims, os.environ['JWT_SECRET_KEY'], algorithm=_ALGORITHM,
                      headers={'alg': _ALGORITHM, 'typ': 'JWT'})


def _account_id(cursor, user_id: int) -> str:
    """The account a session belongs to, as the apps see it: an opaque string.

    users.account_uid: random, so it never names another account, not even
    after a restore to an older backup or on a fresh database at the same
    address, where users.id would repeat. The apps compare it only for
    equality, to keep a user's offline data across a re-sign-in.
    """
    row = cursor.execute('SELECT account_uid FROM users WHERE id = ?', (user_id,)).fetchone()
    if row is None or not row['account_uid']:
        # Unreachable while the trigger and the boot backfill stand; refuse
        # rather than hand out an id that could later change or collide.
        raise RuntimeError('account has no account_uid')
    return row['account_uid']


def account_id(user_id: int) -> str:
    """`_account_id` on its own connection, for callers outside a transaction."""
    with get_db() as conn:
        return _account_id(conn.cursor(), user_id)


def _derive_pair(cursor, row) -> dict:
    """The token pair for a row, from its columns and its account: no clock, no role."""
    access_exp = min(row['issued_at'] + ACCESS_TTL_SECONDS, row['expires_at'])
    return {
        'access_token': _encode(row, 'access', row['jti'] + '.a', access_exp),
        'refresh_token': _encode(row, 'refresh', row['jti'], row['expires_at']),
        'token_type': 'Bearer',
        'expires_in': access_exp - row['issued_at'],
        'account_id': _account_id(cursor, row['user_id']),
    }


def _decode(token, expected_type: str) -> tuple[dict | None, RotationStatus | None]:
    """(claims, None) for a well-formed token, else (None, why it was refused)."""
    if not isinstance(token, str) or not token or not mobile_auth_enabled():
        return None, RotationStatus.INVALID
    try:
        # The leeway only absorbs clock skew. Whether a refresh token is still
        # live is decided by its row's expires_at, read under the lock.
        claims = jwt.decode(
            token, os.environ['JWT_SECRET_KEY'],
            algorithms=[_ALGORITHM], leeway=30,
            options={'require': ['exp', 'iat', 'sub', 'jti', 'fam', _TYPE_CLAIM]},
        )
    except jwt.ExpiredSignatureError:
        return None, RotationStatus.EXPIRED
    except jwt.PyJWTError:
        return None, RotationStatus.INVALID
    if claims.get(_TYPE_CLAIM) != expected_type:
        return None, RotationStatus.INVALID
    for name in ('iat', 'exp'):
        if type(claims[name]) is not int:
            return None, RotationStatus.INVALID
    for name in ('sub', 'jti', 'fam'):
        if not isinstance(claims[name], str) or not claims[name]:
            return None, RotationStatus.INVALID
    return claims, None


def decode_token(token: str, *, expected_type: str) -> dict | None:
    """Claims for a well-formed, unexpired `token` of `expected_type`, else None.

    Says nothing about whether its family is still live; that takes the
    database (see `bearer_account`).
    """
    claims, _ = _decode(token, expected_type)
    return claims


def _row_for(cursor, claims: dict):
    """The row a refresh token was derived from, or None if it does not match."""
    row = cursor.execute('SELECT * FROM mobile_refresh_tokens WHERE jti = ?',
                         (claims['jti'],)).fetchone()
    if (row is None
            or row['username'] != claims['sub']
            or row['family_id'] != claims['fam']
            or row['issued_at'] != claims['iat']
            or row['expires_at'] != claims['exp']):
        return None
    return row


def _locked(operation):
    """Run `operation(cursor)` inside one BEGIN IMMEDIATE transaction."""
    with get_db() as conn:
        cursor = conn.cursor()
        cursor.execute('BEGIN IMMEDIATE')
        try:
            result = operation(cursor)
            conn.commit()
            return result
        except Exception:
            conn.rollback()
            raise


def _insert_row(cursor, row: dict) -> None:
    cursor.execute(
        '''INSERT INTO mobile_refresh_tokens
               (jti, family_id, username, user_id, device_label, platform,
                created_at, issued_at, expires_at)
           VALUES (:jti, :family_id, :username, :user_id, :device_label, :platform,
                   :created_at, :issued_at, :expires_at)''',
        row,
    )


def start_family(username: str, *, user_id: int, device_label=None,
                 platform=None) -> dict | None:
    """Open a new family for a sign-in and return its first pair.

    None if `username` no longer names account `user_id`: it was deleted, or
    deleted and recreated, between the credential check and now.
    """
    row = {
        'jti': _new_id(),
        'family_id': _new_id(),
        'username': username,
        'user_id': user_id,
        'device_label': clean_device_label(device_label),
        'platform': (platform if isinstance(platform, str) and platform in _PLATFORMS
                     else 'other'),
    }

    def insert(cursor):
        owner = cursor.execute('SELECT id FROM users WHERE username = ?',
                               (username,)).fetchone()
        if owner is None or owner['id'] != user_id:
            return None
        now = int(time.time())
        row.update(created_at=now, issued_at=now,
                   expires_at=now + REFRESH_TTL_SECONDS)
        _insert_row(cursor, row)
        return _derive_pair(cursor, row)

    return _locked(insert)


def _revoke_family_rows(cursor, family_id: str, now: int) -> None:
    cursor.execute(
        'UPDATE mobile_refresh_tokens SET revoked_at = ? '
        'WHERE family_id = ? AND revoked_at IS NULL',
        (now, family_id),
    )


def _tip_of(cursor, row, now: int):
    """Follow replaced_by from a spent row to its family's live tip, or None."""
    current = row
    for _ in range(_MAX_CHAIN):
        if current['used_at'] is None:
            if current['revoked_at'] is None and current['expires_at'] > now:
                return current
            return None
        if not current['replaced_by']:
            return None
        current = cursor.execute(
            'SELECT * FROM mobile_refresh_tokens WHERE jti = ? AND family_id = ?',
            (current['replaced_by'], row['family_id']),
        ).fetchone()
        if current is None:
            return None
    return None


def rotate(refresh_token) -> tuple[RotationStatus, dict | None]:
    """Spend a refresh token. A pair comes back only for FRESH and GRACE.

    Database errors propagate: they are the server's fault, not the token's,
    and the app has to keep its pair and retry rather than sign out.
    """
    claims, status = _decode(refresh_token, 'refresh')
    if claims is None:
        return status, None

    def spend(cursor):
        row = _row_for(cursor, claims)
        if row is None:
            return RotationStatus.INVALID, None
        now = int(time.time())
        if row['revoked_at'] is not None:
            return RotationStatus.REVOKED, None
        if now >= row['expires_at']:
            return RotationStatus.EXPIRED, None
        if cursor.execute('SELECT 1 FROM users WHERE id = ? AND username = ?',
                          (row['user_id'], row['username'])).fetchone() is None:
            return RotationStatus.INVALID, None

        if row['used_at'] is None:
            successor = {
                'jti': _new_id(),
                'family_id': row['family_id'],
                'username': row['username'],
                'user_id': row['user_id'],
                'device_label': row['device_label'],
                'platform': row['platform'],
                'created_at': row['created_at'],
                'issued_at': now,
                'expires_at': min(now + REFRESH_TTL_SECONDS,
                                  row['created_at'] + FAMILY_LIFETIME_SECONDS),
            }
            cursor.execute(
                'UPDATE mobile_refresh_tokens SET used_at = ?, replaced_by = ? '
                'WHERE jti = ? AND used_at IS NULL AND revoked_at IS NULL',
                (now, successor['jti'], row['jti']),
            )
            _insert_row(cursor, successor)
            return RotationStatus.FRESH, _derive_pair(cursor, successor)

        if now < row['used_at'] + GRACE_SECONDS:
            tip = _tip_of(cursor, row, now)
            if tip is None:
                log.error('refresh family %s… for %s has no live tip; refusing',
                          row['family_id'][:8], row['username'])
                return RotationStatus.INVALID, None
            return RotationStatus.GRACE, _derive_pair(cursor, tip)

        _revoke_family_rows(cursor, row['family_id'], now)
        log.warning('refresh token reused after the grace window: revoked '
                    'family %s… for %s', row['family_id'][:8], row['username'])
        revoked.append(row['family_id'])
        return RotationStatus.REUSE, None

    revoked: list[str] = []
    result = _locked(spend)
    families_revoked(revoked)
    return result


def logout(refresh_token) -> None:
    """End the family a refresh token belongs to. Anything unusable is a no-op.

    A spent but unexpired token still counts, so an app that lost the newest
    pair can still sign its device out.
    """
    claims, _ = _decode(refresh_token, 'refresh')
    if claims is None:
        return

    def revoke(cursor):
        row = _row_for(cursor, claims)
        now = int(time.time())
        if row is not None and row['revoked_at'] is None and now < row['expires_at']:
            _revoke_family_rows(cursor, row['family_id'], now)
            revoked.append(row['family_id'])

    revoked: list[str] = []
    _locked(revoke)
    families_revoked(revoked)


def _live_account(cursor, username: str, family_id: str, now: int) -> dict | None:
    """The account row, gated on `family_id` still having a live tip for it."""
    row = cursor.execute(
        '''SELECT u.id, u.username, u.is_admin, u.role_checked_at FROM users AS u
           WHERE u.username = ? AND EXISTS (
               SELECT 1 FROM mobile_refresh_tokens AS t
               WHERE t.family_id = ? AND t.user_id = u.id
                 AND t.username = u.username
                 AND t.used_at IS NULL AND t.revoked_at IS NULL
                 AND t.expires_at > ?)''',
        (username, family_id, now),
    ).fetchone()
    if row is None:
        return None
    # The role is the row's, under the same rule as a cookie session; a token
    # or code never carries one.
    return {'username': row['username'], 'is_admin': account_role.is_admin(row, now=now),
            'user_id': row['id']}


def family_account(username, family_id) -> dict | None:
    """{'username', 'is_admin', 'user_id'} while the family is live, else None.

    One query. Without a signing key the mobile surface is off, and so is
    every session that hangs off a family.
    """
    if (not mobile_auth_enabled() or not isinstance(username, str) or not username
            or not isinstance(family_id, str) or not family_id):
        return None
    with get_db() as conn:
        return _live_account(conn.cursor(), username, family_id, int(time.time()))


def bearer_account(access_token: str) -> dict | None:
    """{'username', 'is_admin', 'user_id', 'family_id'} for a live access token, else None.

    One query: the account row, gated on its family still having a live tip.
    """
    claims, _ = _decode(access_token, 'access')
    if claims is None:
        return None
    account = family_account(claims['sub'], claims['fam'])
    if account is None:
        return None
    return {'username': account['username'], 'is_admin': account['is_admin'],
            'user_id': account['user_id'], 'family_id': claims['fam']}


def _code_digest(code: str) -> str:
    return hashlib.sha256(code.encode('utf-8')).hexdigest()


def mint_web_session_code(identity: dict) -> tuple[str | None, int | None]:
    """A one-time code for a WebView cookie session, from a Bearer identity.

    (code, None) on success. (None, retry_after) when the family already has
    WEB_CODE_CAP unspent codes; those stay valid. (None, None) when the family
    died since the Bearer check.
    """
    family_id = identity['family_id']

    def mint(cursor):
        now = int(time.time())
        prune_web_session_codes(cursor, now)
        account = _live_account(cursor, identity['username'], family_id, now)
        if account is None:
            return None, None
        unspent, earliest = cursor.execute(
            'SELECT COUNT(*), MIN(expires_at) FROM mobile_web_session_codes '
            'WHERE family_id = ? AND used_at IS NULL', (family_id,)).fetchone()
        if unspent >= WEB_CODE_CAP:
            return None, max(1, earliest - now)
        code = secrets.token_urlsafe(32)
        cursor.execute(
            '''INSERT INTO mobile_web_session_codes
                   (code_hash, family_id, user_id, username, created_at, expires_at)
               VALUES (?, ?, ?, ?, ?, ?)''',
            (_code_digest(code), family_id, account['user_id'], account['username'],
             now, now + WEB_CODE_TTL_SECONDS))
        return code, None

    return _locked(mint)


def redeem_web_session_code(code) -> dict | None:
    """Spend a code: {'username', 'is_admin', 'user_id', 'family_id'}, else None.

    Refused unless the code is unspent and unexpired, its family is live, and
    its username still names the same account row. Of concurrent redemptions,
    exactly one wins.
    """
    if (not mobile_auth_enabled() or not isinstance(code, str)
            or not code or len(code) > _MAX_CODE_LENGTH):
        return None
    digest = _code_digest(code)
    # A lock-free read first, so junk codes never queue for the write lock.
    with get_db() as conn:
        if conn.execute('SELECT 1 FROM mobile_web_session_codes '
                        'WHERE code_hash = ? AND used_at IS NULL', (digest,)).fetchone() is None:
            return None

    def redeem(cursor):
        now = int(time.time())
        row = cursor.execute('SELECT * FROM mobile_web_session_codes WHERE code_hash = ?',
                             (digest,)).fetchone()
        if row is None or row['used_at'] is not None or now >= row['expires_at']:
            return None
        account = _live_account(cursor, row['username'], row['family_id'], now)
        if account is None or account['user_id'] != row['user_id']:
            return None
        cursor.execute('UPDATE mobile_web_session_codes SET used_at = ? '
                       'WHERE code_hash = ? AND used_at IS NULL', (now, digest))
        return {**account, 'family_id': row['family_id']}

    return _locked(redeem)

