"""
Pick-a-Recipe Web UI
A Flask-based web interface for video recipe extraction with authentication and configuration management.
Supports parallel job processing with progress persistence.
"""

import logging
import os
import posixpath
import re
import sys
import base64
import hashlib
import hmac
import secrets
import tempfile
import threading
import json
import unicodedata
from datetime import datetime, timedelta
from functools import wraps
from typing import Callable

from urllib.parse import quote, unquote, urlencode, urlsplit

import requests
from dotenv import load_dotenv
from contextlib import contextmanager
from flask import Flask, abort, render_template, request, redirect, url_for, session, flash, jsonify, make_response, g, send_from_directory
from flask_socketio import SocketIO, disconnect, emit, join_room, leave_room

import account_deletion_page
import account_role
import job_watchers
import privacy_page
import app_contract
import app_login_codes
import mobile_auth
import passwords
import job_intake
import video_upload
import login_throttle
import push
from helpers import apply_log_level, setup_logger
from database import (
    init_db, load_config, save_config,
    demote_oidc_user, get_user, upsert_oidc_user,
    local_account_exists, claim_first_local_admin, set_user_password,
    on_families_revoked,
    sole_passwordless_username,
    list_users, count_admins, create_local_user, set_user_admin, delete_user,
    LastAdminError, get_user_recipe_units, set_user_recipe_units,
    get_history, get_history_entry, get_history_count, delete_history_entry,
    dismiss_failed_history,
    delete_history_entries_bulk, delete_job_entry, delete_jobs_bulk,
    HistoryJobActiveError,
    get_combined_history_and_jobs, get_combined_history_and_jobs_count,
    get_job, get_active_jobs,
    list_jobs_by_states, count_jobs_by_states, update_job_priority,
    get_pending_upload, get_pending_upload_by_job, get_pending_uploads,
    add_pending_upload_candidate,
    cleanup_expired_pending_uploads, cleanup_old_jobs,
    save_push_subscription, get_push_subscriptions, delete_push_subscription,
    set_push_subscription_language, FamilyEnded,
    save_mobile_nonce, consume_mobile_nonce, delete_expired_mobile_nonces,
    mobile_nonce_exists, delete_expired_mobile_refresh_tokens,
)
from job_manager import (
    init_job_manager, get_job_manager, resolve_max_concurrent,
    prune_artifact_dirs,
)
import extensions
import tenancy
from uploaders import (
    TARGET_LABELS, upload_recipe_to_targets, upload_to_target,
    get_enabled_targets, format_targets,
    TargetNotConfigured, is_target_configured, get_configured_targets,
)

app = Flask(__name__)

# Behind reverse proxy (Cloudflare / NPM): trust X-Forwarded-* so _external URLs use HTTPS.
if os.environ.get('TRUST_PROXY', 'true').lower() in ('true', '1', 'yes'):
    from werkzeug.middleware.proxy_fix import ProxyFix
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1, x_prefix=1)

# Path to the Vite SPA build output (ui/frontend/dist/)
FRONTEND_DIST = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'frontend', 'dist')

def _load_app_compat() -> dict:
    """Read the bridge range and minimum app builds the handshake reports, once.

    A missing or malformed bridge-contract.json or app-compat.json stops
    startup, so a broken build never tells an app it is compatible.
    """
    def read(path):
        with open(path, 'rb') as fh:
            return fh.read()

    def at_least(value, low):
        return type(value) is int and value >= low

    bridge = app_contract.load_bridge_json(read(app_contract.BRIDGE_JSON))
    app_contract.validate_bridge_contract(bridge)
    compat = json.loads(read(app_contract.APP_COMPAT_JSON))
    api_max = bridge['api_level']
    api_min = compat.get('bridge_api_min') if isinstance(compat, dict) else None
    builds = compat.get('min_app_build') if isinstance(compat, dict) else None
    if not (at_least(api_min, 1) and api_min <= api_max):
        raise RuntimeError(
            'contracts/app-compat.json bridge_api_min must be an integer from 1 '
            'to the api_level in contracts/bridge-contract.json')
    if (not isinstance(builds, dict) or set(builds) != {'ios', 'android'}
            or not all(at_least(value, 0) for value in builds.values())):
        raise RuntimeError(
            'contracts/app-compat.json min_app_build must hold exactly ios and '
            'android, each a nonnegative integer build')
    return {
        'bridge_api': {'min': api_min, 'max': api_max},
        'min_app_build': {'ios': builds['ios'], 'android': builds['android']},
    }


contract_log = setup_logger('app-contract')


def _load_path_configs(api_level: int) -> tuple[str | None, dict | None]:
    """Compile contracts/parity.yaml for every bridge level, once.

    Returns the path_config_version and {level: (body, ETag)}, or (None, None)
    when the file does not load. Deploys do not wait for CI, so a bad file
    must not stop the site: it is logged, and the handshake and path-config
    answer 503 instead, so no app is told it is compatible.
    """
    try:
        return app_contract.load_path_configs(app_contract.PARITY_YAML, api_level)
    except Exception as exc:
        contract_log.error('%s failed to load; /api/app/handshake and /api/app/path-config '
                           'answer 503 until it is fixed: %s', app_contract.PARITY_YAML, exc)
        return None, None


APP_COMPAT = _load_app_compat()
# Apps refetch the path configuration when the version changes.
APP_PATH_CONFIG_VERSION, APP_PATH_CONFIGS = _load_path_configs(APP_COMPAT['bridge_api']['max'])

# Byte-identical to APP_UA_PATTERN in ui/frontend/src/lib/native/app-mode.ts.
APP_UA_PATTERN = re.compile(
    r'\bPickARecipeApp\/(\d+(?:\.\d+)*) \((ios|android); bridge (\d+)\)', re.ASCII)

_web_build_cache: dict = {}


def _web_build() -> str:
    """The first 16 hex digits of index.html's sha256, or 'dev' without a build.

    Read from FRONTEND_DIST on every call and cached by the file's stat, so a
    rebuild under a running server is picked up.
    """
    index = os.path.join(FRONTEND_DIST, 'index.html')
    try:
        fh = open(index, 'rb')
    except FileNotFoundError:
        return 'dev'
    with fh:
        stat = os.fstat(fh.fileno())
        key = (index, stat.st_ino, stat.st_mtime_ns, stat.st_ctime_ns, stat.st_size)
        digest = _web_build_cache.get(key)
        if digest is None:
            digest = hashlib.sha256(fh.read()).hexdigest()[:16]
            _web_build_cache.clear()
            _web_build_cache[key] = digest
        return digest


@app.route('/manifest.json')
def serve_manifest():
    dist_manifest = os.path.join(FRONTEND_DIST, 'manifest.webmanifest')
    if os.path.exists(dist_manifest):
        response = make_response(send_from_directory(FRONTEND_DIST, 'manifest.webmanifest'))
        response.headers['Content-Type'] = 'application/manifest+json'
        response.headers['Cache-Control'] = 'public, max-age=3600'
        return response
    response = make_response(app.send_static_file('manifest.json'))
    response.headers['Content-Type'] = 'application/manifest+json'
    response.headers['Cache-Control'] = 'public, max-age=3600'
    return response

@app.route('/sw.js')
def serve_sw():
    dist_sw = os.path.join(FRONTEND_DIST, 'sw.js')
    if os.path.exists(dist_sw):
        response = make_response(send_from_directory(FRONTEND_DIST, 'sw.js'))
        response.headers['Content-Type'] = 'application/javascript'
        response.headers['Service-Worker-Allowed'] = '/'
        response.headers['Cache-Control'] = 'no-cache, no-store, must-revalidate'
        return response
    response = make_response(app.send_static_file('sw.js'))
    response.headers['Content-Type'] = 'application/javascript'
    response.headers['Service-Worker-Allowed'] = '/'
    response.headers['Cache-Control'] = 'no-cache, no-store, must-revalidate'
    return response

# Secret key for session cookies - MUST be persistent across restarts
# Generate a stable key based on a file if FLASK_SECRET_KEY is not set
def _get_or_create_secret_key():
    """Get secret key from env or generate and persist one."""
    env_key = os.environ.get('FLASK_SECRET_KEY')
    if env_key:
        return env_key
    
    # Store the key in a file so it persists across restarts
    key_file = os.path.join(os.path.dirname(os.path.abspath(__file__)), '.flask_secret_key')
    if os.path.exists(key_file):
        with open(key_file, 'r') as f:
            return f.read().strip()
    
    # Generate and save a new key
    new_key = secrets.token_hex(32)
    try:
        with open(key_file, 'w') as f:
            f.write(new_key)
        os.chmod(key_file, 0o600)  # Restrict permissions
    except (IOError, OSError):
        pass  # If we can't write, still use the key for this session
    return new_key


# Health endpoints (intentionally unauthenticated so container/orchestrator
# health probes can reach them). /healthz is a cheap liveness ping; /api/health
# runs the yt-dlp + LLM checks and returns 200 when healthy, 503 otherwise.
# Only an admin sees the checks themselves (provider, base URL, model) and may
# ask for ?probe=1, which calls out to the network and is rate limited.
@app.route('/healthz')
def healthz():
    return jsonify({'status': 'ok'}), 200


@app.route('/api/health')
def api_health():
    import health_probe_limit

    probe = request.args.get('probe') in ('1', 'true', 'yes')
    identity = _current_identity()
    is_admin = bool(identity and identity['is_admin'])
    if probe and not is_admin:
        if identity is None:
            return _private_json({'error': 'Authentication required'}, 401)
        return _private_json({'error': 'Admin access required'}, 403)
    if probe:
        admin = str(identity.get('user_id') or identity['username'])
        wait = health_probe_limit.acquire(admin)
        if wait:
            response = _private_json(
                {'error': 'Too many health probes; try again shortly',
                 'code': 'rate_limited'}, 429)
            response.headers['Retry-After'] = str(int(wait + 0.999))
            return response
    try:
        from health import run_health_checks
        report = run_health_checks(probe_network=probe)
    except Exception as exc:
        body = {'ok': False, 'status': 'error'}
        if is_admin:
            body['error'] = str(exc)
        return _private_json(body, 503)
    status = 200 if report['ok'] else 503
    summary = {'ok': report['ok'], 'status': 'ok' if report['ok'] else 'unhealthy'}
    if not is_admin:
        return _private_json(summary, status)
    return _private_json({**summary, **report}, status)


app.secret_key = _get_or_create_secret_key()

# Configure session cookie settings
app.config['SESSION_COOKIE_HTTPONLY'] = True
app.config['SESSION_COOKIE_SAMESITE'] = 'Lax'
if os.environ.get('SESSION_COOKIE_SECURE', '').lower() in ('true', '1', 'yes'):
    app.config['SESSION_COOKIE_SECURE'] = True
app.config['PERMANENT_SESSION_LIFETIME'] = timedelta(days=30)

FLASK_DEBUG = os.getenv('FLASK_DEBUG', 'false').lower() in ('true', '1', 'yes')


@app.context_processor
def inject_template_globals():
    """Expose debug flag, cache-bust version and approvals badge count."""
    import time
    return {
        'flask_debug': FLASK_DEBUG,
        'static_version': str(int(time.time())) if FLASK_DEBUG else '7',
        'approvals_count': _count_pending_approvals(),
    }


def _count_pending_approvals() -> int:
    """Live count for the sidebar badge, scoped to the signed-in user."""
    if not _is_logged_in():
        return 0
    try:
        from database import get_db
        params = []
        sql = ("SELECT COUNT(*) FROM pending_uploads "
               "WHERE status = 'pending'")
        if not _current_user_is_admin():
            sql += ' AND (user_id IS NULL OR user_id = ?)'
            params.append(_current_username())
        with get_db() as conn:
            return conn.execute(sql, params).fetchone()[0]
    except Exception as exc:
        print(f'[Badge] approvals count failed: {exc}')
        return 0


# Use threading mode instead of eventlet to avoid monkey-patching issues with SSL/requests
class _ScopedSocketIO(SocketIO):
    """Before an emit to a job room, drop watchers who are no longer admins.

    See job_watchers: an admin watching another account's job keeps the room
    only while the role lasts, so a demotion or an expired OIDC role ends the
    events at the next emit, not when the socket disconnects.
    """

    def emit(self, event, *args, **kwargs):
        room = kwargs.get('to') or kwargs.get('room')
        if isinstance(room, str) and room.startswith('job_'):
            job_watchers.prune(room, _account_still_admin, _leave_socket_room)
        return super().emit(event, *args, **kwargs)


def _account_still_admin(username: str) -> bool:
    return account_role.is_admin(get_user(username))


def _leave_socket_room(sid: str, room: str) -> None:
    socketio.server.leave_room(sid, room, namespace='/')


socketio = _ScopedSocketIO(app, cors_allowed_origins="*", async_mode='threading')

# Initialize database
init_db()
from database import get_db
with get_db() as _conn:
    app_login_codes.ensure_schema(_conn)

# Run startup health checks (yt-dlp + configured LLM). Non-fatal: logs clear,
# actionable errors so operators catch the top outage classes (PIC-34/PIC-42)
# before a user does. Results are also exposed via /api/health.
try:
    from health import run_startup_health_check
    run_startup_health_check()
except Exception as _health_exc:  # never let health checks block startup
    print(f"[Health] startup health check skipped: {_health_exc}")

# Initialize job manager (process func registered after definition below)
job_manager = init_job_manager(socketio)

# ===== Authentication mode =====
# 'local' (default) keeps username and password accounts in this app's own
# database, so a fresh container works with no configuration beyond choosing a
# password on first run. 'oidc' delegates to an OpenID Connect provider —
# Authentik, Authelia, Keycloak, Pocket ID, Zitadel and the rest all speak the
# same protocol, so none of them is special-cased here.
#
# There is no way to turn authentication off. Settings holds the LLM, Mealie and
# Tandoor API keys, so an open instance hands those to anyone who can reach the
# port.
_DEFAULT_LOCAL_USERNAME = 'admin'
AUTH_MODE = (os.environ.get('AUTH_MODE') or 'local').strip().lower()

# Account lifecycle goes through a logger rather than print(): these are the
# records you go looking for after something unexpected, and stdout buffering
# means a print can still be sitting unflushed when the process is killed.
auth_log = setup_logger('auth')
# LOG_LEVEL from the environment. info unless the operator set debug or warning.
apply_log_level()

if AUTH_MODE == 'none':
    # Accepted rather than rejected so existing deployments still boot. They
    # land on first-run setup, which adopts the passwordless account that this
    # mode created and keeps its job history attached.
    print("[Auth] WARNING: AUTH_MODE=none is no longer supported and has been "
          "treated as AUTH_MODE=local. Authentication is now always on. Open "
          "the app to set a password for the existing account; its history is "
          "preserved. Update your configuration to AUTH_MODE=local.")
    AUTH_MODE = 'local'

if AUTH_MODE == 'authentik':
    # OIDC support was written against Authentik and named after it, which read
    # as "this only works with Authentik". The protocol is the same everywhere,
    # so the mode is now 'oidc'; the old spelling keeps working unchanged.
    print("[Auth] NOTE: AUTH_MODE=authentik is deprecated and now means "
          "AUTH_MODE=oidc. Authentik behaves exactly as before — the setting "
          "is simply no longer named after one provider.")
    AUTH_MODE = 'oidc'

if AUTH_MODE not in ('local', 'oidc'):
    raise RuntimeError(
        f"Invalid AUTH_MODE={AUTH_MODE!r}. Use 'local' for username and password "
        "accounts stored by this app (default), or 'oidc' for single sign-on "
        "through an OpenID Connect provider."
    )

LOCAL_AUTH = AUTH_MODE == 'local'
account_role.configure(idp_managed=not LOCAL_AUTH)
# Prefills the username field on the setup page. Only a default: whatever is
# submitted there wins, so this is convenience, not configuration.
LOCAL_USERNAME = (
    os.environ.get('AUTH_LOCAL_USERNAME') or _DEFAULT_LOCAL_USERNAME
).strip() or _DEFAULT_LOCAL_USERNAME

# ===== Authentication via OpenID Connect =====
# Provider-agnostic: the app uses discovery, the authorization code flow and
# standard claims, all of which every OIDC implementation offers. Access
# requires membership in OIDC_USER_GROUP (admins additionally in
# OIDC_ADMIN_GROUP), read from the claim named by OIDC_GROUPS_CLAIM. Leave
# OIDC_USER_GROUP empty to admit every authenticated user, which is what a
# provider that does not expose groups at all needs.
#
# Getting groups into the token differs per provider: Authentik needs the
# "authentik read groups" scope mapping on the provider, Keycloak a group
# membership mapper, Authelia the `groups` scope.
_LEGACY_OIDC_ENV: list[str] = []


def _oidc_env(name: str, default: str = '', *, empty_is_unset: bool = True) -> str:
    """Read OIDC_<name>, falling back to the pre-rename AUTHENTIK_<name>.

    ``empty_is_unset`` decides what an empty OIDC_* value means. For a client
    id or an issuer it means nothing at all, and Compose hands every declared
    variable to the container whether or not the operator set it - so an
    upgraded stack passing OIDC_CLIENT_ID="" alongside a real
    AUTHENTIK_CLIENT_ID has to keep working, or single sign-on fails closed on
    the deploy. For a group name, empty is the deliberate "admit everyone", so
    there absence alone falls back.
    """
    value = os.environ.get(f'OIDC_{name}')
    if value is not None and (value.strip() or not empty_is_unset):
        return value
    legacy = os.environ.get(f'AUTHENTIK_{name}')
    if legacy is not None and (legacy.strip() or not empty_is_unset):
        _LEGACY_OIDC_ENV.append(f'AUTHENTIK_{name}')
        return legacy
    return value if value is not None else default


OIDC_ISSUER_URL = _oidc_env('ISSUER_URL').strip().rstrip('/')
OIDC_CLIENT_ID = _oidc_env('CLIENT_ID').strip()
OIDC_CLIENT_SECRET = _oidc_env('CLIENT_SECRET').strip()
OIDC_USER_GROUP = _oidc_env(
    'USER_GROUP', 'pick-a-recipe-users', empty_is_unset=False).strip()
OIDC_ADMIN_GROUP = _oidc_env(
    'ADMIN_GROUP', 'admins', empty_is_unset=False).strip()
OIDC_GROUPS_CLAIM = (os.environ.get('OIDC_GROUPS_CLAIM') or 'groups').strip()
OIDC_SCOPES = (os.environ.get('OIDC_SCOPES') or 'openid email profile groups').strip()
# Shown on the sign-in button, so an operator can say "Sign in with Keycloak"
# rather than something generic.
OIDC_PROVIDER_NAME = (os.environ.get('OIDC_PROVIDER_NAME') or '').strip() or 'SSO'

oauth = None
oidc_client = None
if LOCAL_AUTH:
    print('[Auth] AUTH_MODE=local — sign in with an account stored by this app.')
    print('[Auth] There is no default username or password. A new install '
          'opens /setup to create the admin account. This service speaks '
          'HTTP, not HTTPS.')
elif OIDC_ISSUER_URL and OIDC_CLIENT_ID and OIDC_CLIENT_SECRET:
    if _LEGACY_OIDC_ENV:
        print('[Auth] NOTE: ' + ', '.join(sorted(set(_LEGACY_OIDC_ENV))) +
              ' still work but are deprecated. Rename them to the matching '
              'OIDC_* variables.')
    from authlib.integrations.flask_client import OAuth
    oauth = OAuth(app)
    oidc_client = oauth.register(
        name='oidc',
        client_id=OIDC_CLIENT_ID,
        client_secret=OIDC_CLIENT_SECRET,
        server_metadata_url=f'{OIDC_ISSUER_URL}/.well-known/openid-configuration',
        client_kwargs={'scope': OIDC_SCOPES},
    )
else:
    _missing = ' / '.join(
        name for name, value in (
            ('OIDC_ISSUER_URL', OIDC_ISSUER_URL),
            ('OIDC_CLIENT_ID', OIDC_CLIENT_ID),
            ('OIDC_CLIENT_SECRET', OIDC_CLIENT_SECRET),
        ) if not value
    )
    print(f'[Auth] WARNING: AUTH_MODE=oidc but {_missing} '
          f'not set — nobody can sign in. Configure your OpenID Connect '
          f'provider, or drop AUTH_MODE to use local accounts instead.')


def _bearer_identity() -> dict | None:
    """Resolve Authorization: Bearer <jwt> to {'username', 'is_admin', 'user_id', 'family_id'}.

    Cached per request, misses included, so a request costs one database read
    however many checks it runs. The token only counts while its sign-in
    family is live, and admin rights come from the account row, not the token.

    Cookie sessions take precedence everywhere; Bearer is only consulted when
    no session exists, so the web/PWA path behaves exactly as before.
    """
    if hasattr(g, '_mobile_identity'):
        return g._mobile_identity
    identity = None
    try:
        header = request.headers.get('Authorization', '')
    except RuntimeError:
        header = ''
    if header.startswith('Bearer '):
        identity = mobile_auth.bearer_account(header[len('Bearer '):].strip())
    g._mobile_identity = identity
    return identity


def _session_account() -> dict | None:
    """The account the session cookie names, re-read from the database.

    Cached per request. The database is consulted rather than the cookie
    trusted: an admin who deletes or demotes someone, or someone who deletes
    their own account, expects that to take effect now, and a signed cookie
    would otherwise keep working until it expired. Returns None once the
    account is gone, has been replaced by a new account with the same name
    (the cookie's 'uid' no longer matches), or, in local mode, has lost its
    password.
    """
    if hasattr(g, '_session_account'):
        return g._session_account

    username = session.get('user')
    account = get_user(username) if username else None
    if account is not None:
        uid = session.get('uid')
        if uid is not None and uid != account['id']:
            account = None
        elif LOCAL_AUTH and not account.get('password_hash'):
            # Left without a password, so nothing can authenticate as it any more.
            account = None
        elif uid is None:
            # A cookie from before sessions carried 'uid': bind it now, so it
            # cannot come back as a later account that reuses the name.
            session['uid'] = account['id']
    g._session_account = account
    return account


def _family_session_account() -> dict | None:
    """The live account behind a handed-off session's family, cached per request."""
    if not hasattr(g, '_family_account'):
        g._family_account = mobile_auth.family_account(session.get('user'),
                                                       session.get('fam'))
    return g._family_account


def _session_identity() -> dict | None:
    """{'username', 'is_admin', 'user_id'} for a cookie session, or None if it is not valid.

    The same keys as a Bearer identity, so a caller never has to know which
    one signed the request in (Idempotency-Key owners need 'user_id').
    A session handed off from the app also carries 'family_id', and lives only
    as long as that sign-in family does, in either auth mode.
    """
    if 'user' not in session:
        return None
    if 'fam' in session:
        account = _family_session_account()
        if account is None:
            return None
        return {
            'username': account['username'],
            'is_admin': account['is_admin'],
            'user_id': account['user_id'],
            'family_id': session['fam'],
        }
    # The role comes from the row in both modes, never from the cookie, which
    # lives 30 days: under OIDC an admin removed from OIDC_ADMIN_GROUP must not
    # keep admin rights that long. account_role.is_admin also stops trusting
    # an OIDC row's role a day after its last sign-in.
    account = _session_account()
    if account is None:
        return None
    return {
        'username': account['username'],
        'is_admin': account_role.is_admin(account),
        'user_id': account['id'],
    }


def _current_identity() -> dict | None:
    """Who is making this request: the cookie session, else a Bearer token.

    A handed-off session whose family has ended signs the request out; it does
    not fall through to a Bearer header sent alongside it.
    """
    try:
        identity = _session_identity()
        dead_family = identity is None and 'fam' in session
    except RuntimeError:  # outside a request context
        identity, dead_family = None, False
    if identity is not None:
        return identity
    if dead_family:
        return None
    return _bearer_identity_safe()


def _is_logged_in() -> bool:
    return _current_identity() is not None


def _current_user_is_admin() -> bool:
    identity = _current_identity()
    return bool(identity and identity['is_admin'])


def _bearer_identity_safe() -> dict | None:
    try:
        return _bearer_identity()
    except RuntimeError:
        return None


def _current_username() -> str | None:
    """Effective owner for the request: the session user, or a Bearer identity."""
    identity = _current_identity()
    return identity['username'] if identity else None


def _setup_required() -> bool:
    """True while local mode has no account anyone can sign in to.

    Only ever True before the first password is set. OIDC mode never needs
    setup: accounts arrive from the identity provider.
    """
    if not LOCAL_AUTH:
        return False
    return not local_account_exists()


def _scope() -> tuple[str | None, bool]:
    """Owner scope for the current request: (user_id, is_admin)."""
    return _current_username(), _current_user_is_admin()


def _private_json(payload, status: int = 200):
    """JSON that depends on who asked, so no shared cache may keep it."""
    response = jsonify(payload)
    response.status_code = status
    response.headers['Cache-Control'] = 'private, no-store'
    return response


def _history_view(item: dict, user_id: str | None, is_admin: bool) -> dict:
    """A history row as a client sees it: can_manage instead of the stored owner.

    Job rows of the combined view are manageable whenever they are visible,
    which is how job ownership already works.
    """
    owner = item.pop('user_id', None)
    if item.get('source_type', 'history') == 'history':
        item['can_manage'] = bool(user_id) and (is_admin or owner == user_id)
    else:
        item['can_manage'] = True
    return item


_SQLITE_MAX_INTEGER = 2 ** 63 - 1


def _parse_history_id(raw) -> int | None:
    """A client-supplied history id: None when omitted, else a positive SQLite integer.

    Raises ValueError for anything else, booleans and fractions included.
    """
    if raw is None:
        return None
    if isinstance(raw, bool):
        raise ValueError('history_id must be an integer')
    if isinstance(raw, int):
        value = raw
    elif isinstance(raw, str) and raw.isascii() and raw.isdigit():
        value = int(raw)
    else:
        raise ValueError('history_id must be an integer')
    if not 1 <= value <= _SQLITE_MAX_INTEGER:
        raise ValueError('history_id is out of range')
    return value


def login_required(f):
    """Decorator to require login for routes."""
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if not _is_logged_in():
            return redirect(url_for('login'))
        return f(*args, **kwargs)
    return decorated_function


def api_login_required(f):
    """Decorator to require login for API routes (returns JSON error)."""
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if not _is_logged_in():
            return jsonify({'error': 'Authentication required'}), 401
        return f(*args, **kwargs)
    return decorated_function


def api_admin_required(f):
    """Require an admin for API routes.

    401 when nobody is signed in and 403 when someone is but lacks the rights,
    so a client can tell "log in again" from "you cannot do this".
    """
    @wraps(f)
    def decorated_function(*args, **kwargs):
        identity = _current_identity()
        if identity is None:
            return jsonify({'error': 'Authentication required'}), 401
        if not identity['is_admin']:
            return jsonify({'error': 'Admin access required'}), 403
        return f(*args, **kwargs)
    return decorated_function


def _socketio_authenticated() -> bool:
    return _is_logged_in()


def _socket_event_allowed() -> bool:
    """For event handlers: drop a socket whose session has ended meanwhile.

    A socket connected before its refresh family was revoked would otherwise
    stay open and keep receiving its user room's broadcasts.
    """
    if _socketio_authenticated():
        return True
    disconnect()
    return False


class _RedactHandoffCode(logging.Filter):
    """Keep /auth/app-session codes out of the server's own access log."""

    _CODE = re.compile(r'(/auth/app-session\?(?:[^\s"]*?&)?code=)[^&\s"]*')

    def filter(self, record):
        message = record.getMessage()
        redacted = self._CODE.sub(r'\1[redacted]', message)
        if redacted != message:
            record.msg, record.args = redacted, None
        return True


logging.getLogger('werkzeug').addFilter(_RedactHandoffCode())


def _tenant_of(username: str | None) -> str | None:
    """The tenant id an extension assigns to this account, or None: the default data.

    An extension answers `tenant.resolve(username)` with an id for its own
    accounts and None for the others, whose data stays in the default place.
    """
    if not username or not extensions.hooks.has('tenant.resolve'):
        return None
    tenant_id = extensions.hooks.first('tenant.resolve', username=username)
    if tenant_id is not None and not tenancy.valid_id(tenant_id):
        raise ValueError(f'tenant.resolve returned an invalid id {tenant_id!r}')
    return tenant_id


@contextmanager
def _tenant_scope(username: str | None):
    """Run work for `username` against that account's tenant (background jobs)."""
    if not tenancy.is_strict():
        yield
        return
    with tenancy.use(_tenant_of(username)):
        yield


@app.before_request
def _enter_tenant():
    """In a multi-tenant deployment, put each signed-in request in its tenant."""
    if not tenancy.is_strict():
        return None
    identity = _current_identity()
    if identity is not None:
        g._tenant_token = tenancy.enter(_tenant_of(identity['username']))
    return None


@app.teardown_request
def _leave_tenant(_exc):
    token = g.pop('_tenant_token', None)
    if token is not None:
        tenancy.leave(token)


@app.errorhandler(tenancy.TenantRequired)
def _no_tenant(_exc):
    """Kitchen data asked for with nobody signed in (a public share link, say)."""
    return jsonify({'error': 'Not found'}), 404


def _admit_job(user_id: str | None, url: str | None, kind: str) -> None:
    """Let extensions refuse an import before a job exists (hook job.admit)."""
    extensions.hooks.emit('job.admit', user=user_id, url=url, kind=kind)


@app.errorhandler(extensions.JobRefused)
def _job_refused(exc: extensions.JobRefused):
    """An extension refused an import: the same {error, code} shape as the other refusals."""
    response = jsonify({'error': exc.message, 'code': exc.code})
    response.status_code = exc.status
    if exc.retry_after:
        response.headers['Retry-After'] = str(exc.retry_after)
    return response


def _start_job_for_url(url: str, *, retry_from_history_id: int | None = None,
                       priority: int = 0, user_id: str | None = None,
                       on_created: Callable[[str], None] | None = None) -> dict:
    """Create and queue a job. `on_created(job_id)` runs once the job exists,
    before it is queued, so a caller can tell an error before creation from
    one after it."""
    jm = get_job_manager()
    if user_id is None:
        user_id = _current_username()
    _admit_job(user_id, url, 'upload' if video_upload.is_upload_url(url) else 'url')
    job_id = jm.create_new_job(
        url, retry_from_history_id=retry_from_history_id,
        priority=priority, user_id=user_id,
    )
    if on_created:
        on_created(job_id)
    jm.start_job(job_id, process_video_job)
    job = get_job(job_id)
    return {
        'job_id': job_id,
        'status': job.get('status', 'queued'),
        'url': url,
        'queue_position': job.get('queue_position', get_queue_position_safe(job_id)),
        'message': 'Job queued for processing',
    }


def get_queue_position_safe(job_id: str) -> int:
    from database import get_queue_position
    return get_queue_position(job_id)


def _run_cleanup_scheduler() -> None:
    """Periodic cleanup of old jobs and expired pending uploads."""
    def loop():
        import time
        while True:
            time.sleep(3600)
            try:
                cleanup_old_jobs(hours=72)
                cleanup_expired_pending_uploads()
                delete_expired_mobile_nonces()
                app_login_codes.prune()
                delete_expired_mobile_refresh_tokens()
                prune_artifact_dirs()
                video_upload.prune({j['url'] for j in get_active_jobs()})
            except Exception as exc:
                print(f"[Cleanup] error: {exc}")

    t = threading.Thread(target=loop, daemon=True)
    t.start()


_run_cleanup_scheduler()


def _spa_index():
    """The SPA shell, revalidated on every load.

    index.html names the hashed bundles of the current build, so a cached copy
    would pin a WebView or browser to bundles a deploy has already replaced.
    """
    response = send_from_directory(FRONTEND_DIST, 'index.html')
    response.headers['Cache-Control'] = 'no-cache'
    return response


# Vite's output name for anything it bundles or imports, pinned in
# vite.config.ts and checked by scripts/check-dist-assets.mjs:
# assets/<name>-<8-char base64url content hash>.<ext>. A new build gives changed
# content a new name, so these can be cached for good. Anything else in dist/
# keeps its name across builds and has to be revalidated.
_HASHED_ASSET = re.compile(r'assets/[^/]+-[A-Za-z0-9_-]{8}\.[A-Za-z0-9]+')


def _dist_cache_control(path: str) -> str:
    if _HASHED_ASSET.fullmatch(posixpath.normpath(path)):
        return 'public, max-age=31536000, immutable'
    return 'no-cache'


@app.route('/')
@login_required
def index():
    if os.path.exists(os.path.join(FRONTEND_DIST, 'index.html')):
        return _spa_index()

    shared_url = (
        session.pop('shared_url', None) or
        request.args.get('shared_url') or
        request.args.get('shared_text') or
        request.args.get('url') or
        request.args.get('text') or
        ''
    )
    auto_from_share = session.pop('auto_start_extraction', False)

    if shared_url and not shared_url.startswith('http'):
        import re
        url_match = re.search(r'(https?://[^\s]+)', shared_url)
        if url_match:
            shared_url = url_match.group(1)

    return render_template(
        'index.html',
        shared_url=shared_url,
        auto_start=(
            request.args.get('auto') in ('1', 'true', 'yes')
            or auto_from_share
        ),
        max_concurrent=resolve_max_concurrent(),
    )


@app.route('/jobs/<job_id>')
@login_required
def job_detail(job_id):
    if os.path.exists(os.path.join(FRONTEND_DIST, 'index.html')):
        return _spa_index()

    user_id, is_admin = _scope()
    job = get_job(job_id, user_id=user_id, is_admin=is_admin) if user_id else None
    if not job:
        abort(404)
    return render_template('job.html', job=job, max_concurrent=resolve_max_concurrent())


@app.route('/tasks')
@login_required
def tasks_page():
    if os.path.exists(os.path.join(FRONTEND_DIST, 'index.html')):
        return _spa_index()
    return render_template('tasks.html')


@app.route('/share', methods=['GET', 'POST'])
def share():
    """Handle shared URLs from PWA share_target.
    
    NOTE: This route intentionally does NOT require login so that Android's
    share_target can POST data before authentication. The URL is saved to
    session first, then user is redirected to login if needed.
    """
    from url_safety import extract_shared_url

    # Get shared content from POST form data (Android) or query params (fallback)
    if request.method == 'POST':
        shared_url = request.form.get('url') or ''
        shared_text = request.form.get('text') or ''
        shared_title = request.form.get('title', '')
    else:
        shared_url = request.args.get('url') or ''
        shared_text = request.args.get('text') or ''
        shared_title = request.args.get('title', '')
    
    # Try to extract URL from various sources
    # Priority: url param > text param > title param
    # Apps like TikTok/Instagram often share the URL inside the text field.
    # Text without a link still prefills the field, so the user sees what came.
    final_url = (
        extract_shared_url(shared_url, shared_text, shared_title)
        or shared_url
        or shared_text
    )
    
    # Store in session BEFORE checking auth - this preserves the URL through login
    session['shared_url'] = final_url
    session['auto_start_extraction'] = True
    
    # If user is not logged in, redirect to login (URL is preserved in session)
    if not _is_logged_in():
        return redirect(url_for('login'))
    
    # User is logged in, redirect to main page
    return redirect(url_for('index'))


# One message for every credential failure. Saying "no such user" or "wrong
# password" would let anyone enumerate which accounts exist.
_INVALID_CREDENTIALS = 'Invalid username or password.'


def _client_ip() -> str:
    """Best available client address, for throttling.

    ProxyFix (applied above when TRUST_PROXY is on) has already resolved
    X-Forwarded-For, so remote_addr is the caller rather than the proxy.
    """
    return request.remote_addr or 'unknown'


_HANDOFF_BLOCKED_ROOTS = frozenset({'auth', 'api', 'socket.io', 'logout'})


def _unsafe_char(ch: str) -> bool:
    return ch.isspace() or ch == '\\' or unicodedata.category(ch).startswith('C')


def _safe_next(raw) -> str:
    """Where to land after a session handoff: a same-origin content path, else '/'.

    Returns `raw` itself, query and fragment included. The decoded path is only
    inspected, to catch encoded aliases of what the raw check refuses.
    """
    if (not isinstance(raw, str) or not raw.startswith('/') or raw.startswith('//')
            or any(_unsafe_char(ch) for ch in raw)):
        return '/'
    try:
        parts = urlsplit(raw)
    except ValueError:
        return '/'
    if parts.scheme or parts.netloc or re.search(r'%(2f|5c)', parts.path, re.I):
        return '/'
    path = unquote(parts.path)
    if any(_unsafe_char(ch) for ch in path):
        return '/'
    segments = path.split('/')[1:]
    if any(segment in ('.', '..') for segment in segments):
        return '/'
    if segments and segments[0].lower() in _HANDOFF_BLOCKED_ROOTS:
        return '/'
    return raw


def _wants_json() -> bool:
    """True when the caller is the SPA rather than a plain form submission."""
    if request.is_json:
        return True
    accept = request.accept_mimetypes
    return accept['application/json'] > accept['text/html']


def _establish_session(username: str, *, user_id: int | None = None,
                       family_id: str | None = None) -> None:
    """Start an authenticated session, discarding whatever preceded it.

    The session is cleared before it is repopulated so that a fixated or stale
    cookie cannot carry state across the privilege change. Anything the
    anonymous /share flow parked is deliberately carried over: it is the whole
    reason a user was sent to sign in. What another account parked is not.

    `family_id` ties the session to an app sign-in family (see
    /auth/app-session), so it ends when that family does. `user_id` ties it to
    the account row, so it ends if that account is deleted, even when a new
    one later takes the same name.
    """
    carry = session.get('user') in (None, username)
    pending_shared_url = session.get('shared_url') if carry else None
    pending_auto_start = session.get('auto_start_extraction') if carry else None

    session.clear()
    session['user'] = username
    # No role in the cookie: every request reads it from the account row
    # (account_role.is_admin).
    if user_id is not None:
        session['uid'] = user_id
    if family_id is not None:
        session['fam'] = family_id
    session.permanent = True

    if pending_shared_url:
        session['shared_url'] = pending_shared_url
    if pending_auto_start:
        session['auto_start_extraction'] = True


def _login_failed(message: str, status: int, *, retry_after: int | None = None):
    """Report a failed sign-in, as JSON or a redirect depending on the caller."""
    if _wants_json():
        response = jsonify({'error': message})
        response.status_code = status
        if retry_after is not None:
            response.headers['Retry-After'] = str(retry_after)
        return response
    flash(message, 'error')
    response = redirect(url_for('login'))
    if retry_after is not None:
        response.headers['Retry-After'] = str(retry_after)
    return response


@app.route('/login')
def login():
    """Login page: a password form in local mode, an SSO button in OIDC mode."""
    if _is_logged_in():
        return redirect(url_for('index'))
    if _setup_required():
        return redirect(url_for('setup'))
    spa_login = os.path.join(FRONTEND_DIST, 'index.html')
    if os.path.exists(spa_login):
        return _spa_index()
    return render_template(
        'login.html',
        sso_enabled=oidc_client is not None,
        local_auth=LOCAL_AUTH,
        oidc_provider_name=OIDC_PROVIDER_NAME,
    )


def _adoptable_username() -> str | None:
    """The account first-run setup should offer to take over, if there is one.

    An instance upgrading from AUTH_MODE=none already owns jobs and uploads under
    the name that mode seeded, and ownership is recorded as the username rather
    than the row id. Offering that name means the obvious path through the form
    keeps the history; typing a different one starts fresh.
    """
    return sole_passwordless_username()


def _validate_username(username: str) -> str | None:
    """Reason the username is unacceptable, or None if it is fine.

    Control characters are rejected rather than stripped: a name containing a
    newline could forge entries in the account audit log, and one containing
    other invisibles would be impossible to type at the sign-in form.
    """
    if not username:
        return 'Choose a username.'
    if len(username) > 64:
        return 'Username must be at most 64 characters.'
    if any(ch.isspace() or ord(ch) < 0x20 or ord(ch) == 0x7F for ch in username):
        return 'Username cannot contain spaces or control characters.'
    return None


def _validate_new_account(username: str, password: str, confirm: str) -> str | None:
    """Reason the proposed first account is unacceptable, or None if it is fine."""
    problem = _validate_username(username)
    if problem:
        return problem
    if password != confirm:
        return 'The two passwords do not match.'
    try:
        passwords.validate(password)
    except passwords.WeakPassword as exc:
        return str(exc)
    return None


@app.route('/setup', methods=['GET', 'POST'])
def setup():
    """Create the first account, while the instance has none.

    Falls back to a server-rendered form when no frontend bundle is present, so
    a source checkout without a `npm run build` can still be set up — this is
    the only way into a fresh instance.
    """
    if not _setup_required():
        # Closed for good once an account exists, so this cannot be used to
        # add a second admin or overwrite the first one's password.
        return redirect(url_for('login'))

    adoptable = _adoptable_username()
    suggested = adoptable or LOCAL_USERNAME

    if request.method in ('GET', 'HEAD'):
        spa = os.path.join(FRONTEND_DIST, 'index.html')
        if os.path.exists(spa):
            return _spa_index()
        return render_template(
            'setup.html', suggested_username=suggested, adopting=adoptable
        )

    username = (request.form.get('username') or '').strip()
    password = request.form.get('password') or ''
    confirm = request.form.get('confirm_password') or ''

    error = _validate_new_account(username, password, confirm)
    if error:
        return render_template(
            'setup.html',
            suggested_username=username or suggested,
            adopting=adoptable,
            error=error,
        ), 400

    user = claim_first_local_admin(username, passwords.hash_password(password))
    if user is None:
        # Another request completed setup between the guard and the write.
        return redirect(url_for('login'))

    auth_log.info('first account created: %s', user['username'])
    _establish_session(user['username'], user_id=user['id'])
    return redirect(url_for('index'))


def _public_page(template, **context):
    """Render a standalone public page: no sign-in, no setup gate, no script.

    Static text only, so a shared cache may keep it briefly, per language,
    unless the request carries a session cookie.
    """
    # Straight from the Jinja environment: the context processors read the
    # session and the database, and this page needs neither.
    html = app.jinja_env.get_template(template).render(**context)
    response = make_response(html)
    response.headers['Content-Language'] = context['lang']
    # A signed-in visitor gets the session cookie re-issued with the page
    # (SESSION_REFRESH_EACH_REQUEST), so a shared cache must not keep it.
    has_session = app.config.get('SESSION_COOKIE_NAME', 'session') in request.cookies
    response.headers['Cache-Control'] = (
        'private, max-age=300' if has_session else 'public, max-age=300')
    response.vary.add('Accept-Language')
    response.headers['X-Content-Type-Options'] = 'nosniff'
    response.headers['Referrer-Policy'] = 'no-referrer'
    # No script is allowed: the page must not need any.
    response.headers['Content-Security-Policy'] = (
        "default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; "
        "form-action 'none'; frame-ancestors 'none'")
    return response


@app.route('/account-deletion')
def account_deletion():
    """Public "Delete your Pick-a-Recipe account" page, for the Play listing.

    No sign-in and no setup gate: it must open for someone who cannot sign in.
    """
    lang = account_deletion_page.pick_language(request.args.get('lang'),
                                               request.accept_languages)
    return _public_page('account_deletion.html', lang=lang,
                        c=account_deletion_page.CONTENT[lang])


@app.route('/privacy')
def privacy_policy():
    """Public privacy policy, linked from the Play listing and the app.

    Same rules as /account-deletion: it must open without an account.
    """
    lang = privacy_page.pick_language(request.args.get('lang'),
                                      request.accept_languages)
    return _public_page('privacy.html', lang=lang, c=privacy_page.CONTENT[lang],
                        effective_date=privacy_page.EFFECTIVE_DATE)


@app.route('/api/setup', methods=['GET', 'POST'])
def api_setup():
    """JSON counterpart of /setup, for the SPA.

    Unauthenticated by necessity — it exists precisely because no account does
    yet — but it stops answering the moment one exists, so it is not a way to
    read or change an established instance.
    """
    if not _setup_required():
        return jsonify({'error': 'Setup has already been completed.'}), 409

    if request.method == 'GET':
        adoptable = _adoptable_username()
        return jsonify({
            'suggested_username': adoptable or LOCAL_USERNAME,
            # Named so the client can say what carrying the name over means.
            'adopting': adoptable,
        })

    payload = request.get_json(silent=True)
    source = payload if isinstance(payload, dict) else request.form
    username = str(source.get('username') or '').strip()
    password = str(source.get('password') or '')
    confirm = str(source.get('confirm_password') or '')

    error = _validate_new_account(username, password, confirm)
    if error:
        return jsonify({'error': error}), 400

    user = claim_first_local_admin(username, passwords.hash_password(password))
    if user is None:
        return jsonify({'error': 'Setup has already been completed.'}), 409

    auth_log.info('first account created: %s', user['username'])
    _establish_session(user['username'], user_id=user['id'])
    return jsonify({'user': user['username'], 'is_admin': True})


class _LoginRejected(Exception):
    """A refused sign-in, carrying what the client should be told."""

    def __init__(self, message: str, status: int, retry_after: int | None = None):
        super().__init__(message)
        self.message = message
        self.status = status
        self.retry_after = retry_after


def _authenticate_password(username: str, password: str) -> dict:
    """Return the account for valid credentials, or raise _LoginRejected.

    Shared by the browser form and the Android app so both are slowed by the
    same throttle ladder — otherwise the app endpoint would be an unthrottled
    way around the form's.
    """
    # Keyed on both, so guessing many passwords for one account and one password
    # across many accounts are both slowed. The client cannot influence the key
    # beyond the username it is already trying.
    throttle_key = f'{_client_ip()}|{username.lower()}'
    wait = login_throttle.retry_after(throttle_key)
    if wait > 0:
        auth_log.warning('sign-in throttled for %r from %s',
                         username, _client_ip())
        raise _LoginRejected(
            f'Too many attempts. Try again in {int(wait) + 1} seconds.',
            429, retry_after=int(wait) + 1)

    # Logged as separate reasons on purpose. The response cannot distinguish
    # them without telling an attacker which usernames exist, but the operator
    # reading the log needs to: many misses across distinct names is credential
    # stuffing, while repeated misses on one real name is a targeted guess.
    user = get_user(username) if username else None
    if user is None:
        # Spend comparable time to a real check: otherwise a fast rejection
        # reveals that the username does not exist.
        passwords.dummy_verify()
        login_throttle.record_failure(throttle_key)
        auth_log.warning('sign-in failed: no such account %r from %s',
                         username, _client_ip())
        raise _LoginRejected(_INVALID_CREDENTIALS, 401)

    if not passwords.verify(user.get('password_hash'), password):
        login_throttle.record_failure(throttle_key)
        auth_log.warning('sign-in failed: wrong password for %s from %s',
                         user['username'], _client_ip())
        raise _LoginRejected(_INVALID_CREDENTIALS, 401)

    login_throttle.reset(throttle_key)

    # Cost parameters may have risen since this hash was stored; the password is
    # in hand exactly once, so this is the only chance to upgrade it.
    if passwords.needs_rehash(user['password_hash']):
        set_user_password(user['username'], passwords.hash_password(password))
    return user


@app.route('/auth/local/login', methods=['POST'])
def auth_local_login():
    """Sign in with a username and password held by this app."""
    if not LOCAL_AUTH:
        return _login_failed('Password sign-in is disabled on this instance.', 400)
    if _setup_required():
        return redirect(url_for('setup'))

    payload = request.get_json(silent=True) if request.is_json else None
    source = payload if isinstance(payload, dict) else request.form
    username = str(source.get('username') or '').strip()
    password = str(source.get('password') or '')

    try:
        user = _authenticate_password(username, password)
    except _LoginRejected as rejected:
        return _login_failed(rejected.message, rejected.status,
                             retry_after=rejected.retry_after)

    auth_log.info('signed in: %s from %s', user['username'], _client_ip())
    _establish_session(user['username'], user_id=user['id'])
    if _wants_json():
        return jsonify({
            'user': user['username'],
            'is_admin': bool(user['is_admin']),
        })
    return redirect(url_for('index'))


def _oidc_redirect_uri() -> str:
    """OIDC callback URL — must match the redirect URI registered with the provider."""
    explicit = _oidc_env('REDIRECT_URI').strip()
    if explicit:
        return explicit
    public = os.environ.get('PUBLIC_URL', '').strip().rstrip('/')
    if public:
        return f'{public}/auth/callback'
    return url_for('auth_callback', _external=True)


@app.route('/auth/login')
def auth_login():
    """Redirect the user to the OpenID Connect provider for authentication."""
    if oidc_client is None:
        if LOCAL_AUTH:
            # Nothing to redirect to; the password form is on the login page.
            return redirect(url_for('login'))
        flash('Single sign-on is not configured. Set OIDC_ISSUER_URL, '
              'OIDC_CLIENT_ID and OIDC_CLIENT_SECRET, or drop AUTH_MODE to use '
              'local accounts instead.', 'error')
        return redirect(url_for('login'))
    return oidc_client.authorize_redirect(_oidc_redirect_uri())


def _claim_groups(userinfo: dict) -> set[str]:
    """Group names out of the configured claim, whatever shape it arrives in.

    Providers disagree: a list of names (Authentik, Authelia), a single
    space- or comma-separated string, or a list of objects carrying `name` or
    `path`. Keycloak's path-style groups arrive as `/admins`, so the leading
    slash is dropped and operators can configure the plain name.
    """
    raw = userinfo.get(OIDC_GROUPS_CLAIM)
    if isinstance(raw, str):
        items: list = raw.replace(',', ' ').split()
    elif isinstance(raw, (list, tuple, set)):
        items = list(raw)
    else:
        return set()

    names = set()
    for item in items:
        if isinstance(item, dict):
            item = item.get('name') or item.get('path') or ''
        text = str(item).strip().lstrip('/')
        if text:
            names.add(text)
    return names


def _resolve_oidc_identity(userinfo: dict) -> tuple[str | None, str | None, bool]:
    """Map IdP claims to (sub, username, is_admin), shared by web and mobile.

    Returns username None when group membership does not grant access. Both
    sign-in paths go through here so the mobile flow can never become a way
    around the group check.
    """
    sub = userinfo.get('sub')
    if not sub:
        return None, None, False

    groups = _claim_groups(userinfo)
    is_admin = bool(OIDC_ADMIN_GROUP) and OIDC_ADMIN_GROUP in groups
    # An empty OIDC_USER_GROUP means "any authenticated user". Providers differ
    # in whether they can emit groups at all, and demanding one would lock out
    # everybody on the ones that cannot.
    if not is_admin and OIDC_USER_GROUP and OIDC_USER_GROUP not in groups:
        auth_log.warning('denied login for sub=%s: groups=%s', sub, sorted(groups))
        return sub, None, False

    username = (
        userinfo.get('preferred_username')
        or (userinfo.get('email') or '').split('@')[0]
        or sub
    )
    return sub, username, is_admin


def _mobile_deep_link_schemes() -> set[str]:
    raw = os.environ.get('MOBILE_DEEP_LINK_SCHEMES', 'par')
    return {s.strip().lower() for s in raw.split(',') if s.strip()}


def _is_allowed_deep_link(uri: str) -> bool:
    """Only the literal `<scheme>://auth/callback` of the app's own scheme.

    An exact match, so the callback cannot be steered to another host, path,
    port, query or fragment carrying live credentials.
    """
    return any(uri == f'{scheme}://auth/callback' for scheme in _mobile_deep_link_schemes())


def _merge_userinfo(id_claims: dict, token: dict) -> dict | None:
    """The ID token's claims, completed from the UserInfo endpoint.

    Providers may keep groups, email and preferred_username out of the ID token
    and serve them only from UserInfo (Authelia 4.39+ does by default). Without
    this the group check refused everyone. UserInfo wins where both have a claim;
    a different `sub` there means the answer is not about this user (OIDC Core
    5.3.2), so None. A 200 body with no `sub` is not a userinfo document, so
    the ID token's claims are kept, as they are when the endpoint is unreachable.
    """
    claims = dict(id_claims or {})
    access_token = (token or {}).get('access_token')
    if not access_token:
        return claims
    try:
        _, userinfo_endpoint = _oidc_token_endpoints()
        resp = requests.get(userinfo_endpoint,
                            headers={'Authorization': f'Bearer {access_token}'},
                            timeout=15)
        resp.raise_for_status()
        extra = resp.json() or {}
    except Exception as exc:
        print(f'[Auth] UserInfo request failed, using ID token claims only: {exc}')
        return claims
    extra_sub = extra.get('sub') if isinstance(extra, dict) else None
    if not extra_sub:
        print('[Auth] UserInfo response has no subject; using ID token claims only')
        return claims
    if extra_sub != claims.get('sub'):
        print('[Auth] UserInfo subject does not match the ID token; refusing sign-in')
        return None
    return {**claims, **extra}


def _oidc_client_auth() -> tuple[str, str]:
    """HTTP Basic credentials for the token endpoint (client_secret_basic).

    Every provider must accept them (RFC 6749 2.3.1), and it is what authlib
    sends for the web flow, so one client registration serves both flows.
    Authelia accepts only the method a client is registered with. Both parts
    are form-encoded first, as 2.3.1 requires.
    """
    return quote(OIDC_CLIENT_ID, safe=''), quote(OIDC_CLIENT_SECRET, safe='')


def _oidc_token_endpoints() -> tuple[str, str]:
    """(token_endpoint, userinfo_endpoint), from discovery unless overridden.

    OIDC_TOKEN_ENDPOINT / OIDC_USERINFO_ENDPOINT cover a provider that does not
    publish a discovery document where authlib looks for it. There is no
    vendor-shaped guess behind them any more: deriving Authentik's `/token/`
    layout from, say, a Keycloak issuer turned a clear discovery failure into a
    puzzling 404 later in the flow.
    """
    token = _oidc_env('TOKEN_ENDPOINT').strip()
    userinfo = _oidc_env('USERINFO_ENDPOINT').strip()
    if token and userinfo:
        return token, userinfo
    meta = oidc_client.load_server_metadata()
    return token or meta['token_endpoint'], userinfo or meta['userinfo_endpoint']


# The set RFC 6749 §4.1.2.1 defines. Anything outside it is reported
# generically rather than reflected, so a provider cannot put text of its
# choosing into a redirect aimed at the app.
_OAUTH_ERROR_CODES = frozenset({
    'invalid_request', 'unauthorized_client', 'access_denied',
    'unsupported_response_type', 'invalid_scope', 'server_error',
    'temporarily_unavailable',
})


def _app_redirect(nonce_row: dict, state: str, params: dict):
    """Redirect to the app's deep link with `params` and its `state` in the query."""
    response = redirect(f"{nonce_row['redirect_uri']}?{urlencode({**params, 'state': state})}")
    response.headers['Cache-Control'] = 'no-store'
    return response


def _mobile_idp_error(nonce_row: dict, idp_error: str, *, state: str):
    """Hand an identity-provider error back to the app over its deep link."""
    code = idp_error if idp_error in _OAUTH_ERROR_CODES else 'server_error'
    print(f'[MobileAuth] identity provider returned error={code}')
    return _app_redirect(nonce_row, state, {'error': code})


def _mobile_oidc_callback(code: str | None, nonce_row: dict, *, state: str):
    """Finish sign-in for the app and hand the result back via deep link.

    Runs the authorization-code exchange server-side (the client secret must
    not ship in the app). The app gets a one-time code to redeem at
    /api/mobile/auth/token with its PKCE verifier; no token is put in the URL.
    """

    def fail(reason: str, log: str):
        print(f'[MobileAuth] {log}')
        return _app_redirect(nonce_row, state, {'error': reason})

    if not code:
        return fail('invalid_request', 'callback without an authorization code')
    if not mobile_auth.mobile_auth_enabled():
        return fail('server_misconfigured', 'JWT_SECRET_KEY is not set')

    try:
        token_endpoint, userinfo_endpoint = _oidc_token_endpoints()
    except Exception:
        return fail('server_misconfigured', 'OIDC discovery failed')

    try:
        token_resp = requests.post(
            token_endpoint,
            data={
                'grant_type': 'authorization_code',
                'code': code,
                'redirect_uri': _oidc_redirect_uri(),
            },
            auth=_oidc_client_auth(),
            timeout=15,
        )
        token_resp.raise_for_status()
        idp_access_token = (token_resp.json() or {}).get('access_token')
        if not idp_access_token:
            return fail('invalid_grant', 'token endpoint returned no access_token')

        userinfo_resp = requests.get(
            userinfo_endpoint,
            headers={'Authorization': f'Bearer {idp_access_token}'},
            timeout=15,
        )
        userinfo_resp.raise_for_status()
        userinfo = userinfo_resp.json() or {}
    except Exception:
        return fail('token_exchange_failed', 'token exchange failed')

    sub, username, is_admin = _resolve_oidc_identity(userinfo)
    if not sub:
        return fail('invalid_identity', 'identity provider returned no subject claim')
    if username is None:
        demote_oidc_user(sub)
        return fail('not_authorized', 'account is not in an authorized group')

    # Group membership is checked and the admin flag recorded here, once. The
    # app code carries no role: bearer requests read the row live, through
    # account_role.is_admin.
    user = upsert_oidc_user(
        sub=sub,
        username=username,
        email=userinfo.get('email'),
        name=userinfo.get('name'),
        avatar_url=userinfo.get('picture'),
        is_admin=is_admin,
    )

    try:
        app_code = app_login_codes.issue(
            user_id=user['id'], username=user['username'],
            code_challenge=nonce_row['code_challenge'])
    except Exception:
        return fail('server_error', 'could not store the app sign-in code')
    print('[MobileAuth] issued app sign-in code')
    return _app_redirect(nonce_row, state, {'code': app_code})


@app.route('/auth/callback')
def auth_callback():
    """Handle the OIDC callback from the identity provider."""
    if oidc_client is None:
        return redirect(url_for('login'))

    idp_error = request.args.get('error')

    # Which flow this callback belongs to has to be settled before the error is
    # handled. A state we issued as a mobile nonce belongs to the app, and its
    # errors have to travel back over the deep link; flashing them would strand
    # the user in a browser on the web login page with the app none the wiser.
    # Recognising a spent nonce also lets us reject a replay outright instead of
    # falling through to the browser flow and failing with a session error.
    state = request.args.get('state') or ''
    if state:
        nonce_row = consume_mobile_nonce(state)
        if nonce_row is not None:
            # Nonces issued before the deep-link check became exact are
            # checked again, so none of them can still redirect elsewhere.
            if not _is_allowed_deep_link(nonce_row['redirect_uri']):
                print('[MobileAuth] rejected sign-in state with a disallowed redirect')
                return jsonify({'error': 'This sign-in link is no longer valid. '
                                         'Please sign in again.'}), 400
            # A nonce without a challenge (saved before PKCE was required) has
            # nothing to bind a code to, so it is refused before the provider
            # is contacted.
            if not nonce_row.get('code_challenge'):
                print('[MobileAuth] rejected sign-in state issued without a PKCE challenge')
                return _app_redirect(nonce_row, state, {'error': 'invalid_request'})
            if idp_error:
                return _mobile_idp_error(nonce_row, idp_error, state=state)
            return _mobile_oidc_callback(request.args.get('code'), nonce_row, state=state)
        if mobile_nonce_exists(state):
            print('[MobileAuth] rejected replayed or expired sign-in state')
            return jsonify({'error': 'This sign-in link has already been used or '
                                     'has expired. Please sign in again.'}), 400

    if idp_error:
        reason = request.args.get('error_description') or idp_error
        flash(f'Sign-in failed: {reason}', 'error')
        return redirect(url_for('login'))

    try:
        token = oidc_client.authorize_access_token()
    except Exception as exc:
        print(f"[Auth] token exchange failed: {exc}")
        flash('Sign-in failed. Please try again.', 'error')
        return redirect(url_for('login'))

    userinfo = _merge_userinfo(token.get('userinfo') or oidc_client.parse_id_token(token), token)
    if userinfo is None:
        flash('Sign-in failed: the identity provider returned a different subject '
              'from its UserInfo endpoint.', 'error')
        return redirect(url_for('login'))
    sub, username, is_admin = _resolve_oidc_identity(userinfo)
    if not sub:
        flash('Sign-in failed: identity provider did not provide a subject claim.', 'error')
        return redirect(url_for('login'))
    if username is None:
        demote_oidc_user(sub)
        flash('Your account is not authorized to use Pick-a-Recipe. Ask an '
              'administrator to add you to the appropriate group in your '
              'identity provider.', 'error')
        return redirect(url_for('login'))

    user = upsert_oidc_user(
        sub=sub,
        username=username,
        email=userinfo.get('email'),
        name=userinfo.get('name'),
        avatar_url=userinfo.get('picture'),
        is_admin=is_admin,
    )

    _establish_session(user['username'], user_id=user['id'])

    flash(f"Welcome, {user.get('name') or user['username']}!", 'success')
    return redirect(url_for('index'))


@app.route('/logout')
def logout():
    """Log out: clear the local session and end the provider's session too."""
    # Everything, not just the identity keys: a stale share or auto-start left
    # behind would be picked up by whoever signs in next on this browser.
    session.clear()

    end_session_url = None
    if oidc_client is not None:
        try:
            end_session_url = oidc_client.load_server_metadata().get('end_session_endpoint')
        except Exception as exc:
            print(f"[Auth] could not load OIDC metadata for logout: {exc}")

    if end_session_url:
        return redirect(end_session_url)
    return redirect(url_for('login'))


def _providers_from_form(form, existing_keys: dict | None = None) -> str:
    """Rebuild the provider registry from the settings form's repeated fields.

    The plain-HTML settings page posts one parallel list per column rather than
    JSON, so rows arrive as provider_name[], provider_api_type[] and so on. A
    row with neither a name nor a model is an empty template row the user never
    filled in, and is dropped. A named row without a model raises
    ProviderModelRequired, so the caller saves nothing.

    A blank API key keeps the key already stored for that provider. Browsers
    omit or clear password inputs, and treating that as "delete the key" is
    how a save used to wipe a provider that the user had just configured.
    """
    from ai_providers import AiProvider, ProviderModelRequired, serialize_providers, slugify

    names = form.getlist('provider_name[]')
    api_types = form.getlist('provider_api_type[]')
    keys = form.getlist('provider_api_key[]')
    base_urls = form.getlist('provider_base_url[]')
    models = form.getlist('provider_model[]')
    ids = form.getlist('provider_id[]')
    existing_keys = existing_keys or {}

    providers = []
    seen = set()
    for index, name in enumerate(names):
        def _at(values, default=''):
            return values[index].strip() if index < len(values) else default

        name = name.strip()
        model = _at(models)
        if not name and not model:
            continue
        if not model:
            raise ProviderModelRequired(name)
        provider_id = _at(ids) or slugify(name)
        if provider_id in seen:
            provider_id = f'{provider_id}-{index}'
        seen.add(provider_id)
        api_key = _at(keys) or existing_keys.get(provider_id, '')
        providers.append(AiProvider(
            id=provider_id,
            name=name or provider_id,
            api_type=_at(api_types),
            api_key=api_key,
            base_url=_at(base_urls),
            model=model,
        ))
    return serialize_providers(providers)


def _persist_config(values: dict) -> None:
    """Write settings and make this process read them back.

    save_config only updates SQLite. Recipe extraction, the provider list and
    the preview switch all read the in-memory Config snapshot from startup.
    Without a reload, a saved provider name or a newly enabled preview comes
    back as the previous value.
    """
    save_config(values)
    from config import config as app_config
    app_config.reload()


@app.route('/api/ai/providers', methods=['GET'])
@api_admin_required
def api_ai_providers():
    """The provider registry, already migrated, plus the dialects to choose from.

    Served rather than derived in the browser so the legacy-settings migration
    lives in exactly one place.
    """
    from dataclasses import asdict

    from ai_providers import (
        _COMPATIBLE_CATALOGS, API_TYPES, blank_model_notice, load_providers,
    )
    from config import config as app_config

    # The settings page renders this list, not the raw config row. Reload so
    # a refresh shows what was just saved, not the snapshot from startup.
    app_config.reload()

    return jsonify({
        'providers': [asdict(p) for p in load_providers()],
        'api_types': API_TYPES,
        'compatible_catalogs': _COMPATIBLE_CATALOGS,
        # The extraction provider has no model: Settings shows a warning.
        'model_warning': blank_model_notice(app_config),
    })


@app.route('/api/ai/model-catalog', methods=['GET'])
@api_admin_required
def api_model_catalog():
    """Model-name suggestions for a provider, from models.dev.

    Only ever suggestions: every model field accepts a typed value, so a
    provider models.dev does not list (a self-hosted gateway, a brand-new
    release) is still perfectly usable.
    """
    from model_catalog import catalog_models

    catalog = (request.args.get('catalog') or '').strip()
    task = 'transcription' if request.args.get('task') == 'transcription' else 'chat'
    if not catalog:
        return jsonify({'models': []})
    try:
        return jsonify({'catalog': catalog, 'models': catalog_models(catalog, task)})
    except Exception as exc:
        # A suggestion list is not worth failing the settings page over.
        app.logger.info('[AI] model catalog unavailable: %s', exc)
        return jsonify({'models': [], 'error': 'Model suggestions are unavailable.'})


def _form_checkbox(form, key: str) -> str | None:
    """'true' or 'false' for a checkbox the form sent, None when it sent no value.

    A checked box arrives after its hidden "false", so any other value wins.
    """
    values = form.getlist(key)
    if not values:
        return None
    unchecked = {'', 'false', '0', 'off'}
    return 'true' if any(v.strip().lower() not in unchecked for v in values) else 'false'


@app.route('/settings', methods=['GET', 'POST'])
@login_required
def settings():
    """Settings page for configuration.

    A click on Settings stays inside the app and never hits this view. A
    refresh does, and used to render the old template, so the same URL showed
    two different layouts. With a built frontend, the refresh gets the app too.
    """
    if request.method in ('GET', 'HEAD') and os.path.exists(
            os.path.join(FRONTEND_DIST, 'index.html')):
        return _spa_index()

    if not _current_user_is_admin():
        abort(403)
    # A plain form on a sibling subdomain can reach this with the admin's
    # cookie (SameSite=Lax); refuse a POST that is not from this site.
    if request.method == 'POST' and _from_another_site():
        abort(403)

    config = load_config()

    if request.method == 'POST':
        # Text fields update only when the form actually sent them. A password
        # input a browser drops must not be stored as a blank key.
        if 'provider_name[]' in request.form or 'provider_id[]' in request.form:
            existing_keys = {}
            try:
                stored_providers = json.loads(config.get('ai_providers') or '[]')
            except (TypeError, ValueError):
                stored_providers = []
            if isinstance(stored_providers, list):
                for record in stored_providers:
                    if isinstance(record, dict) and record.get('id'):
                        existing_keys[str(record['id'])] = str(record.get('api_key') or '')
            from ai_providers import ProviderModelRequired
            try:
                config['ai_providers'] = _providers_from_form(request.form, existing_keys)
            except ProviderModelRequired as exc:
                flash(str(exc), 'error')
                return redirect(url_for('settings'))
        for key in (
            'ai_extraction_provider',
            'ai_extraction_model',
            'transcription_mode',
            'transcription_provider',
            'transcription_model',
            'recipe_lang',
            'mealie_api_key', 'mealie_host',
            'tandoor_api_key', 'tandoor_host',
            'target_language',
            'whisper_model',
            'hf_token',
            'max_concurrent_jobs',
        ):
            if key in request.form:
                config[key] = request.form.get(key) or ''
        # Checkboxes update only when the form sent them, like the text fields:
        # a partial POST must not switch integrations off. The template puts a
        # hidden "false" before each checkbox, so an unchecked box still arrives.
        for key in ('tandoor_enabled', 'mealie_enabled',
                    'nutrition_lookup_enabled', 'creator_comments_enabled',
                    'confirm_before_upload'):
            checked = _form_checkbox(request.form, key)
            if checked is not None:
                config[key] = checked

        _persist_config(config)
        get_job_manager().refresh_concurrency()
        flash('Settings saved successfully!', 'success')
        return redirect(url_for('settings'))

    from ai_providers import _COMPATIBLE_CATALOGS, API_TYPES, load_providers

    return render_template(
        'settings.html',
        config=config,
        max_concurrent=resolve_max_concurrent(),
        api_types=API_TYPES,
        compatible_catalogs=_COMPATIBLE_CATALOGS,
        ai_providers=load_providers(),
    )


# ===== Job API Endpoints =====

# POST /api/jobs is read with its own limits rather than a global
# MAX_CONTENT_LENGTH, so uploads on other routes keep theirs.
_JOB_BODY_MAX = 64 * 1024
_JOB_FIELD_MAX = {'url': 16 * 1024, 'text': 16 * 1024, 'title': 1024}


def _read_job_body() -> dict | None:
    """The JSON object of a job request, {} when there is none; None when the body is too large.

    At most _JOB_BODY_MAX + 1 bytes are read, also from a chunked body
    without a Content-Length, so an oversized one is refused before parsing.
    """
    length = request.content_length
    if length is not None and length > _JOB_BODY_MAX:
        return None
    raw = request.stream.read(_JOB_BODY_MAX + 1)
    if len(raw) > _JOB_BODY_MAX:
        return None
    if not request.is_json:
        return {}
    try:
        data = json.loads(raw)
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


@app.route('/api/jobs', methods=['POST'])
@api_login_required
def create_job():
    """Create a new analysis job.

    ``url`` is the link. Native share sheets may send ``text`` (and ``title``)
    instead, as shared: the first acceptable link in them is used, the same
    way as /share. A ``url`` holding a caption around a link is read like text.
    """
    from url_safety import extract_shared_url

    data = _read_job_body()
    if data is None:
        return jsonify({'error': 'Request body is too large'}), 413
    fields = [data.get(key) for key in _JOB_FIELD_MAX]
    if any(value is not None and not isinstance(value, str) for value in fields):
        return jsonify({'error': 'url, text and title must be strings'}), 400
    if any(value and len(value) > limit for value, limit in zip(fields, _JOB_FIELD_MAX.values())):
        return jsonify({'error': 'url, text or title is too long'}), 413
    raw_url, text, title = (value or '' for value in fields)
    url = raw_url.strip()

    if not url and not text.strip() and not title.strip():
        return jsonify({'error': 'URL is required'}), 400
    if not url or any(ch.isspace() for ch in url):
        url = extract_shared_url(url, text, title) or ''
        if not url:
            return jsonify({'error': 'No link found in the shared text'}), 400

    # Duplicate and rate guards (job_intake). Checked after validation, so a
    # malformed request neither spends a key nor counts against the limit.
    ticket, refusal = _intake_begin()
    if refusal is not None:
        return refusal
    return jsonify(_intake_start(ticket, url))


def _intake_begin():
    """Duplicate and rate guards (job_intake) for a request that queues a job.

    (ticket, None) to go ahead, then _intake_start or _intake_release;
    (None, response) to answer now.
    """
    user = _current_username() or ''
    key = request.headers.get('Idempotency-Key', '').strip()
    if key and not job_intake.valid_key(key):
        return None, (jsonify({'error': 'Idempotency-Key must be 8-128 letters, digits, - or _',
                               'code': 'bad_request'}), 400)
    # Keys belong to the account, not the username: a username can be freed
    # by a deletion and taken by someone else.
    owner = ''
    if key:
        identity = _current_identity()
        owner = mobile_auth.account_id(identity['user_id'])
        state, earlier = job_intake.claim(owner, key)
        if state == 'replay':
            response = jsonify(earlier)
            response.headers['Idempotent-Replayed'] = 'true'
            return None, response
        if state in ('busy', 'full'):
            message = ('A request with this Idempotency-Key is still running' if state == 'busy'
                       else 'The server is busy; try again shortly')
            response = jsonify({'error': message, 'code': 'busy'})
            response.headers['Retry-After'] = '5' if state == 'busy' else '60'
            return None, (response, 409 if state == 'busy' else 503)
    ticket = {'user': user, 'key': key, 'owner': owner}
    wait = job_intake.rate_retry_after(user)
    if wait:
        _intake_release(ticket)
        response = jsonify({'error': 'Too many imports at once; try again shortly', 'code': 'rate_limited'})
        response.headers['Retry-After'] = str(int(wait + 0.999))
        return None, (response, 429)
    return ticket, None


def _intake_release(ticket: dict) -> None:
    """Forget the key of a request that queued nothing, so a retry may."""
    if ticket['key']:
        job_intake.release(ticket['owner'], ticket['key'])


def _intake_start(ticket: dict, url: str, extra: dict | None = None) -> dict:
    """Queue the job, count it against the rate limit and remember its key.

    ``extra`` keys are added to the answer, and so to its replay.
    """
    key, owner = ticket['key'], ticket['owner']
    extra = extra or {}
    created: list[str] = []

    def on_created(job_id: str) -> None:
        created.append(job_id)
        job_intake.record_start(ticket['user'])

    try:
        result = _start_job_for_url(url, on_created=on_created)
    except BaseException:
        if key and created:
            # The job exists and may already be queued: a retry must get it
            # back, not queue it again.
            job_intake.finish(owner, key, {'job_id': created[0], 'status': 'queued', 'url': url,
                                           'message': 'Job queued for processing', **extra})
        elif key:
            job_intake.release(owner, key)
        raise
    if extra:
        result = {**result, **extra}
    if key:
        job_intake.finish(owner, key, result)
    return result


_DEFAULT_PORTS = {'http': 80, 'https': 443}


def _origin_of(url: str | None, *, exact: bool = False) -> str | None:
    """`scheme://host:port` of an http(s) URL, lowercased with the port spelled
    out, or None. `exact` is for an Origin header: anything beyond scheme,
    host and port (a path, a query, credentials) makes it None, as does "null".
    """
    if not url:
        return None
    try:
        parts = urlsplit(url.strip())
        port = parts.port
    except ValueError:
        return None
    scheme = parts.scheme.lower()
    host = parts.hostname
    if scheme not in _DEFAULT_PORTS or not host:
        return None
    if exact and (parts.path or parts.query or parts.fragment
                  or parts.username is not None or parts.password is not None):
        return None
    if ':' in host:
        host = f'[{host}]'
    return f'{scheme}://{host}:{port or _DEFAULT_PORTS[scheme]}'


def _own_origins() -> set[str]:
    """The origins this server answers on: the one the request was sent to
    (scheme and Host after ProxyFix), and PUBLIC_URL's when it is set.

    The request's own origin is safe to trust here: a page cannot change the
    Host a browser sends, nor add X-Forwarded-* without a CORS preflight this
    server never grants. PUBLIC_URL covers a proxy that does not forward the
    scheme.
    """
    origins = {_origin_of(f'{request.scheme}://{request.host}'),
               _origin_of(os.environ.get('PUBLIC_URL'))}
    origins.discard(None)
    return origins


def _from_another_site() -> bool:
    """True when a page on another origin may have sent this request with the
    user's session cookie: refuse it before doing anything.

    For state-changing endpoints a page can reach with a plain form or a
    CORS-free request (multipart or form bodies). Sec-Fetch-Site decides when
    the browser sends it: cross-site and same-site (a sibling subdomain, which
    SameSite=Lax lets the cookie reach) are refused for every caller. Without
    it (Chromium leaves it out over plain HTTP, older browsers never send it)
    a cookie-signed request needs an Origin equal to this server's own:
    browsers send one on every POST from fetch, XHR or a form. Bearer callers
    (the apps) send neither header and are not affected: a page cannot attach
    the user's token.
    """
    site = request.headers.get('Sec-Fetch-Site')
    if site in ('cross-site', 'same-site'):
        return True
    if site in ('same-origin', 'none'):
        return False
    if _session_identity() is None:
        return False
    origin = _origin_of(request.headers.get('Origin'), exact=True)
    return origin is None or origin not in _own_origins()


@app.route('/api/jobs/upload', methods=['GET'])
@api_login_required
def upload_limits():
    """This server's upload limits, so a client can check a file before sending it."""
    return jsonify({'max_bytes': video_upload.MAX_BYTES, 'max_seconds': video_upload.MAX_SECONDS})


@app.route('/api/jobs/upload', methods=['POST'])
@api_login_required
def create_upload_job():
    """Queue a video file for import (contracts/fixtures/job-upload.v1.json).

    multipart/form-data with the file in ``video`` and optional ``title`` and
    ``text`` (the caption shared with it). Same Idempotency-Key and rate
    limit as POST /api/jobs; the checks are in video_upload.
    """
    def refuse(status: int, code: str, message: str, retry_after: int | None = None):
        body = {'error': message, 'code': code}
        if code == 'too_large':
            # Tells a client this server's limit. A bare 413 without this
            # JSON comes from a proxy in front of the server instead.
            body['max_bytes'] = video_upload.MAX_BYTES
        response = jsonify(body)
        if retry_after:
            response.headers['Retry-After'] = str(retry_after)
        return response, status

    # A form on another site cannot post a file here with the user's cookie
    # (SameSite=Lax covers cross-site; this covers sibling subdomains too).
    if _from_another_site():
        return refuse(403, 'forbidden', 'Uploads must come from this site or the app')
    # The Idempotency-Key goes first: a retry of an upload that was queued
    # gets its job back (or 409 while it is still arriving) without sending
    # the body again, whatever the caps below would say now. They count the
    # job it queued, so checking them first would refuse its own replay.
    ticket, refusal = _intake_begin()
    if refusal is not None:
        return refusal
    try:
        # Before the body is read: a refused upload should not be sent first.
        _admit_job(_current_username(), None, 'upload')
    except extensions.JobRefused:
        _intake_release(ticket)
        raise
    try:
        video_upload.check_capacity()
    except video_upload.UploadRejected as exc:
        _intake_release(ticket)
        return refuse(exc.status, exc.code, exc.message, exc.retry_after)
    user_id = _current_username()
    active = [j for j in get_active_jobs(user_id=user_id) if video_upload.is_upload_url(j.get('url'))]
    if len(active) >= video_upload.ACTIVE_PER_USER:
        _intake_release(ticket)
        return refuse(429, 'too_many_uploads', 'Wait for your other uploaded videos to finish', 60)
    try:
        # Every way this can fail (a short or stalled body, a dropped
        # connection, any exception) releases the key below, so the client's
        # retry with the same key is handled rather than answered 409.
        received = video_upload.receive(request.stream, request.content_type, request.content_length,
                                        sock=request.environ.get('werkzeug.socket'))
        try:
            probed = video_upload.probe(received.path, received.demuxer)
            url = video_upload.store(received, user_id, probed)
        except BaseException:
            if os.path.exists(received.path):
                os.unlink(received.path)
            raise
    except video_upload.UploadRejected as exc:
        _intake_release(ticket)
        if exc.code == 'stalled':
            video_upload.end_stall(request.environ.get('wsgi.input'), request.environ.get('werkzeug.socket'))
        return refuse(exc.status, exc.code, exc.message, exc.retry_after)
    except BaseException:
        _intake_release(ticket)
        raise
    try:
        result = _intake_start(ticket, url, extra={'max_bytes': video_upload.MAX_BYTES})
    except BaseException:
        # No job was queued for it (or it failed before its worker ran); the
        # hourly prune would catch the file too.
        video_upload.discard(url)
        raise
    return jsonify(result)


@app.route('/api/jobs/batch', methods=['POST'])
@api_login_required
def create_jobs_batch():
    """Create multiple jobs from a list of URLs."""
    data = request.get_json() or {}
    urls = data.get('urls') or []
    if isinstance(urls, str):
        urls = [u.strip() for u in urls.replace(',', '\n').split('\n') if u.strip()]
    if not urls:
        return jsonify({'error': 'No URLs provided'}), 400

    jobs = []
    for url in urls[:50]:
        jobs.append(_start_job_for_url(url.strip()))
    return jsonify({'jobs': jobs, 'count': len(jobs)})


@app.route('/api/jobs/retry', methods=['POST'])
@api_login_required
def retry_job():
    """Retry a failed extraction — starts immediately with live progress.

    A history_id must name an entry the caller may manage, even when a url is
    given too: the new job links back to it, and when that job succeeds the
    linked failed entry is removed (create_history_entry). Otherwise it is the
    same 404 as a missing entry and no job is created. The new job belongs to
    the caller, also when an admin retries someone else's entry.
    """
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        data = {}
    url = data.get('url') or ''
    if not isinstance(url, str):
        return jsonify({'error': 'url must be a string'}), 400
    url = url.strip()
    try:
        history_id = _parse_history_id(data.get('history_id'))
    except ValueError as exc:
        return jsonify({'error': str(exc)}), 400

    user_id, is_admin = _scope()
    if history_id is not None:
        item = get_history_entry(history_id, user_id=user_id, is_admin=is_admin,
                                 mode='write')
        if not item:
            return jsonify({'error': 'History entry not found'}), 404
        url = url or item.get('url', '')

    if not url:
        return jsonify({'error': 'URL or history_id is required'}), 400

    result = _start_job_for_url(
        url,
        retry_from_history_id=history_id,
        priority=1,
        user_id=user_id,
    )
    result['auto_start'] = True
    return jsonify(result)


@app.route('/api/jobs/queue', methods=['GET'])
@api_login_required
def queue_stats():
    jm = get_job_manager()
    return jsonify(jm.get_queue_stats())


@app.route('/api/jobs', methods=['GET'])
@api_login_required
def list_jobs():
    """List all active jobs visible to the requesting user."""
    user_id, is_admin = _scope()
    jobs = get_active_jobs(user_id=user_id, is_admin=is_admin)
    return jsonify({'jobs': jobs})


@app.route('/api/jobs/<job_id>', methods=['GET'])
@api_login_required
def get_job_status(job_id):
    """Get status of a specific job."""
    jm = get_job_manager()
    user_id, is_admin = _scope()
    job = jm.get_job_status(job_id, user_id=user_id, is_admin=is_admin)
    if not job:
        return jsonify({'error': 'Job not found'}), 404
    return jsonify(job)


@app.route('/api/jobs/<job_id>', methods=['DELETE'])
@api_login_required
def cancel_job_api(job_id):
    """Cancel a running job."""
    jm = get_job_manager()
    user_id, is_admin = _scope()
    job = get_job(job_id, user_id=user_id, is_admin=is_admin)
    if not job:
        return jsonify({'error': 'Job not found'}), 404
    result = jm.cancel_job(job_id)
    if result:
        return jsonify({'status': 'cancelled', 'job_id': job_id})
    return jsonify({'error': 'Job not found or already completed'}), 404


_TASK_STATE_GROUPS = {
    'pending': ['queued'],
    'processing': ['running', 'uploading'],
    'awaiting_approval': ['awaiting_approval'],
    'active': ['queued', 'running', 'awaiting_approval', 'uploading'],
}
_ALL_STATES = ['queued', 'running', 'awaiting_approval', 'uploading',
               'completed', 'failed', 'cancelled', 'expired']


@app.route('/api/tasks', methods=['GET'])
@api_login_required
def list_tasks():
    """Unified task listing for the dashboard."""
    user_id, is_admin = _scope()
    scope = request.args.get('scope', 'mine')
    if scope == 'all' and not is_admin:
        return jsonify({'error': 'Admin access required'}), 403

    state = request.args.get('state', 'active')
    limit = min(request.args.get('limit', 100, type=int), 500)
    offset = max(request.args.get('offset', 0, type=int), 0)

    scoped_user = None if scope == 'all' else user_id
    if state == 'recent':
        states = ['completed', 'failed', 'cancelled', 'expired']
    elif state == 'all':
        states = _ALL_STATES
    else:
        states = _TASK_STATE_GROUPS.get(state)
        if states is None:
            return jsonify({'error': f'Unknown state: {state}'}), 400

    tasks = list_jobs_by_states(
        states,
        user_id=scoped_user, is_admin=is_admin,
        limit=limit, offset=offset,
        updated_since_hours=72 if state == 'recent' else None,
    )
    counts = count_jobs_by_states(user_id=scoped_user, is_admin=is_admin)
    return jsonify({'tasks': tasks, 'counts': counts})


@app.route('/api/tasks/bulk', methods=['POST'])
@api_login_required
def bulk_task_action():
    """Apply an action to many jobs at once: cancel | approve | reject."""
    data = request.get_json() or {}
    action = data.get('action')
    ids = data.get('ids') or []
    if action not in ('cancel', 'approve', 'reject'):
        return jsonify({'error': 'action must be cancel, approve or reject'}), 400
    if not isinstance(ids, list) or not ids:
        return jsonify({'error': 'ids must be a non-empty list'}), 400

    jm = get_job_manager()
    user_id, is_admin = _scope()
    results = []
    for raw_id in ids[:100]:
        job_id = str(raw_id)
        job = get_job(job_id, user_id=user_id, is_admin=is_admin)
        if not job:
            results.append({'id': job_id, 'ok': False, 'error': 'not found'})
            continue
        if action == 'cancel':
            ok = jm.cancel_job(job['id'])
            results.append({'id': job['id'], 'ok': bool(ok),
                            **({} if ok else {'error': 'not cancellable'})})
            continue

        upload = get_pending_upload_by_job(job['id'])
        if not upload or upload['status'] != 'pending':
            results.append({'id': job['id'], 'ok': False,
                            'error': 'no pending approval'})
            continue
        outcome = (jm.confirm_approval(upload['id'])
                   if action == 'approve' else jm.reject_approval(upload['id']))
        entry = {'id': job['id'], 'ok': bool(outcome.get('ok'))}
        if not outcome.get('ok'):
            entry['error'] = outcome.get('error')
        results.append(entry)

    succeeded = sum(1 for r in results if r['ok'])
    return jsonify({'results': results, 'succeeded': succeeded,
                    'failed': len(results) - succeeded})


@app.route('/api/jobs/<job_id>/priority', methods=['PATCH'])
@api_login_required
def set_job_priority(job_id):
    """Reposition a queued job."""
    data = request.get_json() or {}
    try:
        priority = int(data.get('priority'))
    except (TypeError, ValueError):
        return jsonify({'error': 'priority must be an integer'}), 400

    user_id, is_admin = _scope()
    job = get_job(job_id, user_id=user_id, is_admin=is_admin)
    if not job:
        return jsonify({'error': 'Job not found'}), 404
    if job['status'] != 'queued':
        return jsonify({'error': 'Only queued jobs can be reordered'}), 409

    if not update_job_priority(job_id, priority,
                               user_id=user_id, is_admin=is_admin):
        return jsonify({'error': 'Job not found'}), 404
    get_job_manager().refresh_queue_positions()
    return jsonify({'job_id': job_id, 'priority': priority})


# ===== History API Endpoints =====

@app.route('/api/history', methods=['GET'])
@api_login_required
def get_history_api():
    """Get the recipe history the caller may read, with pagination and filtering.

    Each user sees their own entries plus the ownerless legacy ones; admins see
    everything. can_manage says whether the caller may delete, retry or
    re-upload an entry.
    """
    limit = request.args.get('limit', 50, type=int)
    offset = request.args.get('offset', 0, type=int)
    status = request.args.get('status')
    search = request.args.get('search')
    # Leaves out the failures this account closed on Home.
    hide_dismissed = request.args.get('hide_dismissed') in ('1', 'true')
    user_id, is_admin = _scope()

    items = get_history(limit=limit, offset=offset, status_filter=status, search=search,
                        user_id=user_id, is_admin=is_admin, hide_dismissed=hide_dismissed)
    total = get_history_count(status_filter=status, search=search,
                              user_id=user_id, is_admin=is_admin,
                              hide_dismissed=hide_dismissed)

    return _private_json({
        'items': [_history_view(item, user_id, is_admin) for item in items],
        'total': total,
        'limit': limit,
        'offset': offset
    })


@app.route('/api/history/<int:history_id>', methods=['GET'])
@api_login_required
def get_history_item(history_id):
    """Get a single history entry. Someone else's is the same 404 as a missing one."""
    user_id, is_admin = _scope()
    item = get_history_entry(history_id, user_id=user_id, is_admin=is_admin, mode='read')
    if not item:
        return _private_json({'error': 'History entry not found'}, 404)
    return _private_json(_history_view(item, user_id, is_admin))


@app.route('/api/history/<int:history_id>/dismiss', methods=['POST'])
@api_login_required
def dismiss_history_failure(history_id):
    """Close a failed import on Home for the signed-in account, on every device.

    Also closes every failed entry the caller can read with the same error
    text. The entries are kept. A missing entry, one the caller cannot read
    and one that did not fail are the same 404.
    """
    user_id, is_admin = _scope()
    dismissed = dismiss_failed_history(history_id, user_id=user_id, is_admin=is_admin)
    if not dismissed:
        return _private_json({'error': 'History entry not found'}, 404)
    return _private_json({'status': 'dismissed', 'id': history_id, 'dismissed': dismissed})


@app.route('/api/history/<int:history_id>', methods=['DELETE'])
@api_login_required
def delete_history_item(history_id):
    """Delete a history entry the caller may manage; anything else is a 404.

    Its finished job record goes with it, or the Tasks page would list the job
    again. While that job is still active the delete is refused with a 409.
    """
    user_id, is_admin = _scope()
    try:
        deleted = delete_history_entry(history_id, user_id=user_id, is_admin=is_admin)
    except HistoryJobActiveError:
        return jsonify({'error': 'This task is still running. Cancel it first.',
                        'code': 'task_active'}), 409
    if deleted:
        return jsonify({'status': 'deleted', 'id': history_id})
    return jsonify({'error': 'History entry not found'}), 404


@app.route('/api/history/bulk-delete', methods=['POST'])
@api_login_required
def bulk_delete_history():
    """Delete multiple history entries and/or job entries at once.

    Ids the caller may not manage, or that do not exist, are skipped without
    an error; the counts are the rows actually deleted. A history entry takes
    its finished job record with it (not counted in deleted_jobs); an entry
    whose job is still active is skipped.
    """
    data = request.get_json(silent=True)
    if not data or not isinstance(data, dict):
        return jsonify({'error': 'No data provided'}), 400

    history_ids = data.get('history_ids') or []
    job_ids = data.get('job_ids') or []
    if not isinstance(history_ids, list) or not isinstance(job_ids, list):
        return jsonify({'error': 'history_ids and job_ids must be lists'}), 400

    if not history_ids and not job_ids:
        return jsonify({'error': 'No items to delete'}), 400

    user_id, is_admin = _scope()
    deleted_history = 0
    deleted_jobs = 0

    wanted_history = set()
    for raw in history_ids:
        try:
            wanted_history.add(_parse_history_id(raw))
        except ValueError:
            continue
    wanted_history.discard(None)
    if wanted_history:
        deleted_history = delete_history_entries_bulk(
            sorted(wanted_history), user_id=user_id, is_admin=is_admin)

    if job_ids and user_id:
        # Ownership gate: silently skip jobs the caller may not touch.
        owned = sorted({
            str(jid) for jid in job_ids
            if get_job(str(jid), user_id=user_id, is_admin=is_admin)
        })
        if owned:
            deleted_jobs = delete_jobs_bulk(owned)

    total_deleted = deleted_history + deleted_jobs
    return jsonify({
        'status': 'deleted',
        'deleted_count': total_deleted,
        'deleted_history': deleted_history,
        'deleted_jobs': deleted_jobs
    })


@app.route('/api/recipes', methods=['GET'])
@api_login_required
def get_recipes_api():
    """Get combined recipe history and active jobs with pagination and filtering.
    
    This endpoint provides a unified view of:
    - Completed/failed recipes from the history the caller may read
    - In-progress jobs
    - Cancelled jobs
    """
    limit = request.args.get('limit', 50, type=int)
    offset = request.args.get('offset', 0, type=int)
    status = request.args.get('status')
    search = request.args.get('search')
    user_id, is_admin = _scope()

    items = get_combined_history_and_jobs(limit=limit, offset=offset, status_filter=status,
                                          search=search, user_id=user_id, is_admin=is_admin)
    total = get_combined_history_and_jobs_count(status_filter=status, search=search,
                                                user_id=user_id, is_admin=is_admin)

    return _private_json({
        'items': [_history_view(item, user_id, is_admin) for item in items],
        'total': total,
        'limit': limit,
        'offset': offset
    })


@app.route('/api/jobs/<job_id>/delete', methods=['DELETE'])
@api_login_required
def delete_job_api(job_id):
    """Delete a job entry (for cancelled/failed jobs that aren't in history)."""
    user_id, is_admin = _scope()
    if not get_job(job_id, user_id=user_id, is_admin=is_admin):
        return jsonify({'error': 'Job not found'}), 404
    result = delete_job_entry(job_id)
    if result:
        return jsonify({'status': 'deleted', 'job_id': job_id})
    return jsonify({'error': 'Job not found'}), 404


def _resolve_history_image(item):
    """
    Resolve a usable image file for a history entry.

    Prefers the original file on disk, but falls back to the base64 thumbnail
    stored in the database (the on-disk copy under /tmp does not survive a
    container restart).

    Returns:
        (path, is_temp) where is_temp means the caller must delete the file.
    """
    image_path = item.get('thumbnail_path')
    if image_path and os.path.exists(image_path):
        return image_path, False

    thumbnail_data = item.get('thumbnail_data')
    if not thumbnail_data:
        return None, False

    try:
        raw = base64.b64decode(thumbnail_data)
    except (ValueError, TypeError):
        return None, False

    # Keep the .jpg suffix: both exporters derive the content type from it,
    # and thumbnails are stored as JPEG.
    try:
        with tempfile.NamedTemporaryFile(suffix='.jpg', delete=False) as tmp:
            tmp.write(raw)
            return tmp.name, True
    except OSError:
        return None, False


def _target_not_configured(err: 'TargetNotConfigured'):
    """400 with a stable code, so clients can show their own localized text."""
    return jsonify({'error': str(err), 'code': err.code, 'target': err.target}), 400


@app.route('/api/history/<int:history_id>/reupload', methods=['POST'])
@api_login_required
def reupload_recipe(history_id):
    """Re-upload a recipe from history to the target.

    Ownership is checked before anything else, so an entry the caller may not
    manage never reaches image resolution or an exporter.
    """
    from config import config
    from kitchen.export_units import account_units

    user_id, is_admin = _scope()
    item = get_history_entry(history_id, user_id=user_id, is_admin=is_admin, mode='write')
    if not item:
        return jsonify({'error': 'History entry not found'}), 404
    
    if not item.get('recipe_data'):
        return jsonify({'error': 'No recipe data available for this entry'}), 400
    
    recipe_data = item['recipe_data']

    # Get target from request or use the first enabled one
    data = request.get_json(silent=True) or {}
    config.reload()
    enabled = get_enabled_targets()
    target = data.get('target', enabled[0] if enabled else '')

    if target not in TARGET_LABELS:
        hint = ('no destination is enabled — turn on the Library, Mealie '
                'and/or Tandoor in Settings') if not target else f'Unknown target: {target}'
        return jsonify({'error': hint}), 400
    # Refused before any image or HTTP work: an exporter with an empty base
    # URL fails inside requests with a 500 and an unreadable message.
    if not is_target_configured(target):
        return _target_not_configured(TargetNotConfigured(target))

    # The original image lives under /tmp, which is not persisted across
    # container restarts. Fall back to the base64 copy kept in history so the
    # image still gets pushed. Returns (path, cleanup_flag).
    image_path, image_is_temp = _resolve_history_image(item)

    try:
        # The sender's units, read after the write check above.
        units = account_units(user_id) if target != 'library' else 'original'
        image_uploaded = upload_to_target(target, recipe_data, image_path, units=units)

        message = f'Recipe re-uploaded to {target}'
        if image_path and not image_uploaded:
            message += ' (image upload failed)'
        elif not image_path:
            message += ' (no image available)'

        return jsonify({
            'status': 'success',
            'message': message,
            'target': target,
            'image_uploaded': image_uploaded,
        })
    except TargetNotConfigured as e:
        return _target_not_configured(e)
    except Exception as e:
        return jsonify({'error': str(e)}), 500
    finally:
        if image_is_temp and image_path:
            try:
                os.remove(image_path)
            except OSError:
                pass


# ===== SPA Support API Endpoints =====

@app.route('/api/me', methods=['GET'])
@api_login_required
def api_me():
    # From the resolved identity rather than straight out of the cookie, so a
    # demotion applied while the user was signed in is reflected here — this is
    # what the UI keys admin-only sections off.
    identity = _current_identity()
    return jsonify({
        'user': identity['username'],
        'is_admin': identity['is_admin'],
        'auth_mode': AUTH_MODE,
        'local_auth_enabled': LOCAL_AUTH,
        # Retained so an older cached frontend bundle keeps working; there is no
        # longer a mode in which authentication is off.
        'auth_disabled': False,
        'shared_url': session.pop('shared_url', None),
        'auto_start': bool(session.pop('auto_start_extraction', False)),
        # Targets a re-upload can go to: the library plus Mealie / Tandoor
        # once their URL and token are set. No hosts or keys leave the server.
        'upload_targets': _configured_targets_fresh(),
        'recipe_units': get_user_recipe_units(identity['username']),
    })


@app.route('/api/me', methods=['PATCH'])
@api_login_required
def patch_me():
    """Save the signed-in account's own settings. Only `recipe_units` for now.

    Does not call api_me(): a GET consumes one-shot session state.
    """
    from kitchen.convert import SYSTEMS
    # A page on a sibling subdomain can send the cookie too (SameSite does not cover it).
    if _from_another_site():
        return jsonify({'error': 'Settings must be saved from this site or the app'}), 403
    body = request.get_json(silent=True)
    if (not isinstance(body, dict) or set(body) != {'recipe_units'}
            or not isinstance(body['recipe_units'], str)
            or body['recipe_units'] not in SYSTEMS):
        return jsonify({'error': 'Body must be {"recipe_units": "original"|"metric"|"us"}'}), 400
    identity = _current_identity()
    if identity is None:
        return jsonify({'error': 'Authentication required'}), 401
    if not set_user_recipe_units(identity['username'], body['recipe_units']):
        return jsonify({'error': 'Account not found'}), 404
    return jsonify({'recipe_units': body['recipe_units']})


def _configured_targets_fresh() -> list[str]:
    from config import config
    config.reload()
    return get_configured_targets()


@app.route('/api/auth/status', methods=['GET'])
def api_auth_status():
    return jsonify({
        'auth_mode': AUTH_MODE,
        'local_auth_enabled': LOCAL_AUTH,
        'sso_enabled': oidc_client is not None,
        # So clients can label the button "Sign in with Keycloak" rather than
        # naming whichever provider this app happened to be built against.
        'sso_provider_name': OIDC_PROVIDER_NAME,
        # True only before the first account exists, so a client can send the
        # user to setup instead of a sign-in form nobody can satisfy yet.
        'setup_required': _setup_required(),
        'mobile_auth_enabled': mobile_auth.mobile_auth_enabled(),
        'auth_disabled': False,
        # An extension serves the email code sign-in (the web login page shows it).
        'email_auth': bool(app.extensions['par'].features.get('email_auth')),
    })


handshake_log = setup_logger('app-handshake')


@app.route('/api/app/handshake', methods=['GET'])
def api_app_handshake():
    """What a native app checks first: can it and this server work together.

    Open before sign-in and first-run setup, because the app asks before it
    shows either. A server without this route is too old for the apps.
    """
    match = APP_UA_PATTERN.search(request.headers.get('User-Agent', ''))
    if match:
        handshake_log.debug('handshake: platform=%s build=%s bridge=%s',
                            match.group(2), match.group(1), match.group(3))
    if APP_PATH_CONFIGS is None:
        return _app_contract_unavailable()
    response = jsonify({
        'schema': 1,
        'web_build': _web_build(),
        'bridge_api': dict(APP_COMPAT['bridge_api']),
        'min_app_build': dict(APP_COMPAT['min_app_build']),
        'path_config_version': APP_PATH_CONFIG_VERSION,
        'features': {
            'local_auth': LOCAL_AUTH,
            'oidc': oidc_client is not None,
            'mobile_auth': mobile_auth.mobile_auth_enabled(),
            # What this server's push policy accepts, from its environment only.
            # Kept apart from push.is_available(), which mints VAPID keys.
            'push_relay': bool(push.relay_origins()),
            'unifiedpush': bool(push.unifiedpush_origins()),
        },
        # The relays a native app may register with for this server; an app
        # whose relay is not listed falls back to UnifiedPush or no push.
        'push_relay_origins': list(push.relay_origins()),
    })
    response.headers['Cache-Control'] = 'no-store'
    return response


def _app_contract_unavailable():
    """What both app endpoints answer while contracts/parity.yaml fails to load."""
    response = jsonify({'error': 'app contract unavailable'})
    response.status_code = 503
    response.headers['Cache-Control'] = 'no-store'
    return response


_ASCII_DIGITS = re.compile(r'[0-9]+')


@app.route('/api/app/path-config', methods=['GET'])
def api_app_path_config():
    """The compiled contracts/parity.yaml for the app's bridge level.

    Open before sign-in and first-run setup, like the handshake. `bridge`
    defaults to the oldest level served; a newer one gets the newest config.
    """
    if APP_PATH_CONFIGS is None:
        return _app_contract_unavailable()
    top = APP_COMPAT['bridge_api']['max']
    raw = request.args.get('bridge')
    if raw is None:
        level = APP_COMPAT['bridge_api']['min']
    else:
        digits = raw.lstrip('0')
        if not (_ASCII_DIGITS.fullmatch(raw) and digits):
            return jsonify({'error': 'bridge must be a positive integer'}), 400
        # Compared by length first so a huge number never reaches int().
        level = top if len(digits) > len(str(top)) else min(int(digits), top)
    body, etag = APP_PATH_CONFIGS[level]
    response = app.response_class(body, mimetype='application/json')
    response.set_etag(etag)
    response.headers['Cache-Control'] = 'no-cache'
    return response.make_conditional(request)


# ===== Mobile (Android app) auth =====
# Two ways in, matching the two AUTH_MODEs. Under `local` the app posts a
# username and password straight to /api/mobile/auth/login. Under `oidc`
# the app cannot hold the OIDC client secret, so it opens the system browser and
# the server completes the code exchange, handing back a one-time code over a
# custom-scheme deep link. The app redeems it with its PKCE verifier at
# /api/mobile/auth/token. Both are disabled unless JWT_SECRET_KEY is set.

@app.route('/api/mobile/auth/login', methods=['POST'])
def api_mobile_password_login():
    """Exchange a username and password for a token pair.

    Only under AUTH_MODE=local. Under OIDC the password, if an account even has
    one, is not what governs access — group membership is — so accepting one
    here would be a way around single sign-on.
    """
    if not mobile_auth.mobile_auth_enabled():
        return jsonify({'error': 'Mobile auth is not configured. Set JWT_SECRET_KEY.'}), 503
    if not LOCAL_AUTH:
        return jsonify({
            'error': f'This server uses single sign-on. Sign in with '
                     f'{OIDC_PROVIDER_NAME}.',
        }), 400
    if _setup_required():
        return jsonify({
            'error': 'This server has no account yet. Open it in a browser to '
                     'finish setup.',
            'setup_required': True,
        }), 409

    payload = request.get_json(silent=True)
    source = payload if isinstance(payload, dict) else {}
    username = str(source.get('username') or '').strip()
    password = str(source.get('password') or '')

    try:
        user = _authenticate_password(username, password)
    except _LoginRejected as rejected:
        response = jsonify({'error': rejected.message})
        if rejected.retry_after is not None:
            response.headers['Retry-After'] = str(rejected.retry_after)
        return response, rejected.status

    pair = mobile_auth.start_family(
        user['username'], user_id=user['id'],
        device_label=source.get('device_label'), platform=source.get('platform'))
    if pair is None:
        # Deleted, or deleted and recreated, since the password was checked.
        return jsonify({'error': _INVALID_CREDENTIALS}), 401
    auth_log.info('app sign-in: %s from %s', user['username'], _client_ip())
    return _token_response(pair)


@app.route('/api/mobile/auth/login-url', methods=['GET'])
def api_mobile_login_url():
    """Start app sign-in: return the provider URL to open in the browser."""
    if not mobile_auth.mobile_auth_enabled():
        return jsonify({'error': 'Mobile auth is not configured. Set JWT_SECRET_KEY.'}), 503
    if oidc_client is None:
        return jsonify({'error': 'Single sign-on is not configured on this server.'}), 503

    redirect_uri = (request.args.get('redirect') or '').strip()
    if not _is_allowed_deep_link(redirect_uri):
        return jsonify({'error': 'redirect must use an allowed app scheme'}), 400

    challenges = request.args.getlist('code_challenge')
    methods = request.args.getlist('code_challenge_method')
    if not challenges and not methods:
        # What an app from before PKCE sends; it shows this text as is.
        return jsonify({'error': 'Single sign-on needs a newer version of the app. '
                                 'Please update it.'}), 400
    if (len(challenges) != 1 or methods != ['S256']
            or not _PKCE_CHALLENGE.fullmatch(challenges[0])):
        return jsonify({'error': 'Send one code_challenge of 43 base64url '
                                 'characters with code_challenge_method=S256.'}), 400
    code_challenge = challenges[0]

    nonce = secrets.token_urlsafe(32)
    if not save_mobile_nonce(nonce, redirect_uri, code_challenge=code_challenge):
        return jsonify({'error': 'Could not start sign-in. Please try again.'}), 500

    try:
        meta = oidc_client.load_server_metadata()
    except Exception:
        print('[MobileAuth] OIDC discovery failed')
        return jsonify({'error': 'Single sign-on is misconfigured on this server.'}), 503

    # The app's challenge stays here. The server, not the app, redeems the
    # provider's code, so the provider never sees it.
    params = {
        'response_type': 'code',
        'client_id': OIDC_CLIENT_ID,
        'redirect_uri': _oidc_redirect_uri(),
        'scope': OIDC_SCOPES,
        'state': nonce,
    }
    # The app opens the browser only after seeing the acknowledgment, so a
    # server too old to store its challenge never receives the sign-in.
    return jsonify({
        'auth_url': f"{meta['authorization_endpoint']}?{urlencode(params)}",
        'state': nonce,
        'code_challenge_method': 'S256',
    })


_PKCE_CHALLENGE = re.compile(r'[A-Za-z0-9_-]{43}')
_PKCE_VERIFIER = re.compile(r'[A-Za-z0-9\-._~]{43,128}')


def _s256_challenge(verifier: str) -> str:
    """RFC 7636 S256: base64url, unpadded, of the SHA-256 of the verifier."""
    digest = hashlib.sha256(verifier.encode('ascii')).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b'=').decode('ascii')


class _SignInQueryFilter(logging.Filter):
    """Log sign-in requests by path only.

    Their query strings carry the provider's authorization code, the sign-in
    state and the app's PKCE challenge.
    """
    _QUERY = re.compile(r'(/auth/callback|/api/mobile/auth/login-url)\?(?:.*(?= HTTP/)|\S*)')

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.args, tuple):
            record.args = tuple(self._QUERY.sub(r'\1', arg) if isinstance(arg, str) else arg
                                for arg in record.args)
        return True


logging.getLogger('werkzeug').addFilter(_SignInQueryFilter())


@app.route('/api/mobile/auth/token', methods=['POST'])
def api_mobile_token():
    """Redeem a one-time app sign-in code and its PKCE verifier for a pair.

    Every rejection is the same 400 invalid_grant. The code is spent before
    the verifier is looked at, so a wrong guess costs the code.
    """
    if not mobile_auth.mobile_auth_enabled():
        return jsonify({'error': 'Mobile auth is not configured. Set JWT_SECRET_KEY.'}), 503

    payload = request.get_json(silent=True)
    source = payload if isinstance(payload, dict) else {}
    code = source.get('code')
    verifier = source.get('code_verifier')
    invalid = _token_response({'error': 'invalid_grant'}), 400

    if not isinstance(code, str) or not code or len(code) > 128:
        return invalid
    grant = app_login_codes.redeem(code)
    if grant is None:
        return invalid
    if (not isinstance(verifier, str) or not _PKCE_VERIFIER.fullmatch(verifier)
            or not hmac.compare_digest(_s256_challenge(verifier), grant['code_challenge'])):
        print('[MobileAuth] rejected app sign-in code: verifier mismatch')
        return invalid

    pair = mobile_auth.start_family(
        grant['username'], user_id=grant['user_id'],
        device_label=source.get('device_label'), platform=source.get('platform'))
    if pair is None:
        print('[MobileAuth] rejected app sign-in code: account changed')
        return invalid
    print('[MobileAuth] issued token pair for app sign-in code')
    return _token_response(pair)


_INVALID_REFRESH = 'Invalid or expired refresh token'


def _token_response(pair: dict):
    response = jsonify(pair)
    response.headers['Cache-Control'] = 'no-store'
    return response


def _posted_refresh_token() -> str | None:
    body = request.get_json(silent=True)
    token = body.get('refresh_token') if isinstance(body, dict) else None
    return token if isinstance(token, str) and token else None


@app.route('/api/mobile/auth/refresh', methods=['POST'])
def api_mobile_refresh():
    """Spend a refresh token for the next pair in its family.

    Any 401 here is final for that token, and the app signs out on it. A replay
    within the grace window gets the same pair as the first attempt did.
    """
    if not mobile_auth.mobile_auth_enabled():
        return jsonify({'error': 'Mobile auth is not configured. Set JWT_SECRET_KEY.'}), 503

    token = _posted_refresh_token()
    _, pair = mobile_auth.rotate(token) if token else (None, None)
    if pair is None:
        return jsonify({'error': _INVALID_REFRESH}), 401
    return _token_response(pair)


@app.route('/api/mobile/auth/logout', methods=['POST'])
def api_mobile_logout():
    """End the sign-in a refresh token belongs to, for this device only.

    Needs no other credential: holding the refresh token is the proof. 204
    whether or not the token was still live, so it reveals nothing about it.
    """
    if not mobile_auth.mobile_auth_enabled():
        return jsonify({'error': 'Mobile auth is not configured. Set JWT_SECRET_KEY.'}), 503

    token = _posted_refresh_token()
    if token is None:
        return jsonify({'error': _INVALID_REFRESH}), 400
    mobile_auth.logout(token)
    return '', 204


@app.route('/api/mobile/me', methods=['GET'])
def api_mobile_me():
    """Identity behind the presented Bearer token.

    `account_id` is the token pair's (contracts/fixtures/token-pair.v1.json):
    the apps compare it for equality, to keep offline data with its account.
    """
    identity = _bearer_identity_safe()
    if identity is None:
        return jsonify({'error': 'Authentication required'}), 401
    return jsonify({
        'username': identity['username'],
        'is_admin': identity['is_admin'],
        'account_id': mobile_auth.account_id(identity['user_id']),
    })


# ===== App WebView session handoff =====
# The app trades its Bearer token for a one-time code, then loads
# /auth/app-session with it in the WebView, which sets the ordinary cookie
# session. Page JavaScript never sees a JWT. The cookie stays tied to the
# app's refresh family and dies with it (see _session_identity).

@app.route('/api/mobile/web-session', methods=['POST'])
def api_mobile_web_session():
    """Mint a 60-second, single-use code for /auth/app-session. Bearer only."""
    if not mobile_auth.mobile_auth_enabled():
        return jsonify({'error': 'Mobile auth is not configured. Set JWT_SECRET_KEY.'}), 503
    identity = _bearer_identity_safe()
    code, retry_after = (mobile_auth.mint_web_session_code(identity) if identity
                         else (None, None))
    if code is not None:
        response = jsonify({'code': code, 'account_id': mobile_auth.account_id(identity['user_id'])})
    elif retry_after is not None:
        response = jsonify({'error': 'Too many unused session codes. Try again shortly.'})
        response.status_code = 429
        response.headers['Retry-After'] = str(retry_after)
    else:
        response = jsonify({'error': 'Authentication required'})
        response.status_code = 401
    response.headers['Cache-Control'] = 'no-store'
    return response


# The header the app adds when it loads /auth/app-session itself.
HANDOFF_HEADER = 'X-PAR-Handoff'


def _handoff_response(response):
    response.headers['Cache-Control'] = 'no-store'
    # The code is in this URL; it must not leak into the next page's Referer.
    response.headers['Referrer-Policy'] = 'no-referrer'
    return response


@app.route('/auth/app-session', methods=['GET'])
def auth_app_session():
    """Spend a code from /api/mobile/web-session and start a cookie session.

    Replaces whatever session the browser had, then redirects to a safe `next`.
    """
    if request.method != 'GET':  # Flask answers HEAD here too; it must not spend a code.
        response = make_response('', 405)
        response.headers['Allow'] = 'GET'
        return _handoff_response(response)

    # Only the app may sign the WebView in. It loads this URL itself and adds
    # X-PAR-Handoff: 1 (Android loadUrl(url, headers), iOS URLRequest). A page
    # cannot put a custom header on a navigation, and a cross-origin fetch
    # carrying one needs a CORS preflight this server never grants, so a
    # cross-site page cannot plant a code it minted for its own account in the
    # visitor's browser (login CSRF). Sec-Fetch-Site alone is not enough:
    # Chromium sends it only to HTTPS and localhost origins, so a plain-HTTP LAN
    # server never sees it. When it is present it must still say the load was
    # not cross-site. A refused request leaves the code unspent.
    if (request.headers.get(HANDOFF_HEADER) != '1'
            or request.headers.get('Sec-Fetch-Site') not in (None, 'none', 'same-origin')):
        auth_log.warning('app session handoff refused: not started by the app (%s)',
                         _client_ip())
        return _handoff_response(redirect(url_for('login')))

    # No throttle: a code carries 256 random bits, and junk is turned away by a
    # read before any write lock is taken (redeem_web_session_code).
    account = mobile_auth.redeem_web_session_code(request.args.get('code'))
    if account is None:
        auth_log.warning('app session handoff refused from %s', _client_ip())
        return _handoff_response(redirect(url_for('login')))
    _establish_session(account['username'], family_id=account['family_id'])
    auth_log.info('app session handoff: %s from %s', account['username'], _client_ip())
    return _handoff_response(redirect(_safe_next(request.args.get('next'))))


# ===== User administration =====
#
# Creating and changing accounts is local mode only. Under OIDC the identity
# provider owns accounts: it decides who exists, group membership decides who
# administers, and both are reapplied at every sign-in, so an account created
# here would be unusable (password sign-in is refused). Deleting works in both
# modes: it removes this server's record and data. Under OIDC the provider's
# account stays, and its next sign-in creates a fresh, empty account here
# (upsert_oidc_user); keeping someone out is done in the provider.

_LOCAL_ONLY = ('User administration is managed by your identity provider in '
               'this mode.')


def _public_user(user: dict | None) -> dict | None:
    """An account as the API exposes it: never the password hash."""
    if user is None:
        return None
    return {
        'username': user['username'],
        'email': user.get('email'),
        'name': user.get('name'),
        'is_admin': bool(user['is_admin']),
        'is_oidc': user.get('oidc_sub') is not None,
        'has_password': bool(user.get('password_hash')),
        'created_at': user.get('created_at'),
    }


def _users_payload():
    # SQLite hands back 0/1 for the boolean expressions in the query; coerce so
    # clients get real booleans rather than numbers that are truthy either way.
    users = [
        {**row,
         'is_admin': bool(row['is_admin']),
         'is_oidc': bool(row['is_oidc']),
         'has_password': bool(row['has_password'])}
        for row in list_users()
    ]
    return jsonify({'users': users, 'admin_count': count_admins()})


@app.route('/api/users', methods=['GET'])
@api_admin_required
def api_list_users():
    return _users_payload()


@app.route('/api/users', methods=['POST'])
@api_admin_required
def api_create_user():
    """Add an account. Only an admin can; there is no self-registration."""
    if not LOCAL_AUTH:
        return jsonify({'error': _LOCAL_ONLY}), 400

    body = request.get_json(silent=True) or {}
    username = str(body.get('username') or '').strip()
    password = str(body.get('password') or '')
    is_admin = bool(body.get('is_admin'))

    problem = _validate_username(username)
    if problem:
        return jsonify({'error': problem}), 400
    try:
        passwords.validate(password)
    except passwords.WeakPassword as exc:
        return jsonify({'error': str(exc)}), 400

    user = create_local_user(
        username, passwords.hash_password(password), is_admin=is_admin
    )
    if user is None:
        return jsonify({'error': f'An account named {username} already exists.'}), 409

    auth_log.info('account created: %s (admin=%s) by %s',
                  username, is_admin, _current_username())
    return jsonify({'user': _public_user(user)}), 201


@app.route('/api/users/<username>', methods=['PATCH'])
@api_admin_required
def api_update_user(username: str):
    """Change another account's admin rights or password."""
    if not LOCAL_AUTH:
        return jsonify({'error': _LOCAL_ONLY}), 400

    user = get_user(username)
    if user is None:
        return jsonify({'error': 'No such account.'}), 404

    body = request.get_json(silent=True) or {}
    actor = _current_username()

    if 'is_admin' in body:
        is_admin = bool(body['is_admin'])
        # Demoting yourself is how an instance ends up with no admin at all,
        # and you would lose the rights needed to undo it.
        if username == actor and not is_admin:
            return jsonify({'error': 'You cannot remove your own admin rights.'}), 400
        if not is_admin and bool(user['is_admin']) and count_admins() <= 1:
            return jsonify({'error': 'The last admin cannot be demoted.'}), 400
        set_user_admin(username, is_admin)

    if 'password' in body:
        password = str(body.get('password') or '')
        try:
            passwords.validate(password)
        except passwords.WeakPassword as exc:
            return jsonify({'error': str(exc)}), 400
        set_user_password(username, passwords.hash_password(password),
                          revoke_app_sessions=True)
        # Their browser sessions keep working: the cookie is checked against
        # the account existing, not against the password. Their app sign-ins
        # end, since a reset usually means a device or password was lost, and
        # so do the app WebView sessions handed off from them.
        auth_log.info('password reset for %s by %s', username, actor)

    return jsonify({'user': _public_user(get_user(username))})


def _disconnect_room(room: str) -> None:
    """Close every live Socket.IO connection in `room`, best effort.

    Each socket joins user_<name> on connect, and family_<id> too when its
    session was handed off from an app sign-in. A socket missed here is still
    dropped at its next event (_socket_event_allowed), but could receive its
    rooms' broadcasts until then.

    Rooms are those of this process. The server runs as one process
    (`python ui/app.py`, threading mode, no message queue); with several
    workers, a socket held by another worker would be missed.
    """
    try:
        participants = list(socketio.server.manager.get_participants('/', room))
        for participant in participants:
            sid = participant[0] if isinstance(participant, tuple) else participant
            socketio.server.disconnect(sid, namespace='/')
    except Exception as exc:  # never fail the caller over a socket
        auth_log.warning('could not disconnect sockets in %s: %s', room, exc)


def _disconnect_user_sockets(username: str) -> None:
    """Close the deleted account's live Socket.IO connections."""
    _disconnect_room(f'user_{username}')


def _family_room(family_id: str) -> str:
    return f'family_{family_id}'


def _disconnect_family_sockets(family_ids) -> None:
    """Close the sockets of WebView sessions handed off from these families.

    Registered with database.on_families_revoked, so it runs after every
    revocation commits: app logout, refresh-token reuse, a password change or
    admin reset, and an admin ending a device's sign-in.
    """
    for family_id in family_ids:
        _disconnect_room(_family_room(family_id))


on_families_revoked(_disconnect_family_sockets)


def _delete_account(username: str):
    """delete_user plus what has to follow it; a JSON error response, or None."""
    # Listed before the delete removes the rows, stopped only after it succeeds
    # (a refused last admin keeps its jobs). Cancelling sets each worker's flag,
    # so a running extraction stops instead of writing results for nobody.
    live_jobs = [job['id'] for job in get_active_jobs(user_id=username)
                 if job.get('user_id') == username]
    try:
        deleted = delete_user(username, refuse_last_admin=True)
    except LastAdminError:
        return jsonify({'error': 'The last admin cannot be deleted. Make another '
                                 'account an admin first.'}), 400
    if not deleted:
        return jsonify({'error': 'No such account.'}), 404
    jm = get_job_manager()
    for job_id in live_jobs if jm is not None else ():
        try:
            jm.cancel_job(job_id)
        except Exception:
            auth_log.exception('could not stop job %s of deleted account', job_id)
    _disconnect_user_sockets(username)
    return None


@app.route('/api/users/<username>', methods=['DELETE'])
@api_admin_required
def api_delete_user(username: str):
    """Remove someone else's account and the data it owns, in either auth mode."""
    actor = _current_username()
    if get_user(username) is None:
        return jsonify({'error': 'No such account.'}), 404
    if username == actor:
        return jsonify({'error': 'You cannot delete your own account here. Use '
                                 '"Delete my account" in Settings.'}), 400

    failure = _delete_account(username)
    if failure is not None:
        return failure
    auth_log.info('account deleted: %s by %s', username, actor)
    return jsonify({'status': 'deleted', 'username': username})


@app.route('/api/me', methods=['DELETE'])
@api_login_required
def api_delete_own_account():
    """Delete the signed-in account and its data. Cookie session or Bearer.

    Confirmation: a local account sends its current password ("password"), so
    a borrowed session cannot do it, and is throttled like sign-in. Under OIDC
    the server cannot re-check the provider's password, so the account types
    its username ("username") exactly, which guards against a slip, not theft.
    """
    username = _current_username()
    user = get_user(username) if username else None
    if user is None:
        return jsonify({'error': 'Authentication required'}), 401

    body = request.get_json(silent=True) or {}
    if LOCAL_AUTH:
        throttle_key = f'{_client_ip()}|{username.lower()}|delete'
        wait = login_throttle.retry_after(throttle_key)
        if wait > 0:
            response = jsonify({
                'error': f'Too many attempts. Try again in {int(wait) + 1} seconds.'})
            response.status_code = 429
            response.headers['Retry-After'] = str(int(wait) + 1)
            return response
        if not passwords.verify(user.get('password_hash'),
                                str(body.get('password') or '')):
            login_throttle.record_failure(throttle_key)
            return jsonify({'error': 'Password is incorrect.'}), 403
        login_throttle.reset(throttle_key)
    elif str(body.get('username') or '') != user['username']:
        return jsonify({'error': 'Type your username exactly to confirm.'}), 403

    failure = _delete_account(username)
    if failure is not None:
        return failure
    # A cookie caller's session is already dead (no account row); clear it too.
    session.clear()
    auth_log.info('account deleted by its owner: %s', username)
    return _private_json({'status': 'deleted', 'username': username})


@app.route('/api/me/password', methods=['POST'])
@api_login_required
def api_change_own_password():
    """Change your own password, proving you know the current one.

    Requiring the current password means a borrowed session or a stolen cookie
    cannot be used to lock the real owner out of their account.
    """
    if not LOCAL_AUTH:
        return jsonify({'error': 'Passwords are managed by your identity '
                                 'provider in this mode.'}), 400

    username = _current_username()
    user = get_user(username) if username else None
    if user is None:
        return jsonify({'error': 'Authentication required'}), 401

    body = request.get_json(silent=True) or {}
    current = str(body.get('current_password') or '')
    new_password = str(body.get('new_password') or '')

    throttle_key = f'{_client_ip()}|{(username or "").lower()}|change'
    wait = login_throttle.retry_after(throttle_key)
    if wait > 0:
        return jsonify({
            'error': f'Too many attempts. Try again in {int(wait) + 1} seconds.'
        }), 429

    if not passwords.verify(user.get('password_hash'), current):
        login_throttle.record_failure(throttle_key)
        return jsonify({'error': 'Current password is incorrect.'}), 403
    login_throttle.reset(throttle_key)

    try:
        passwords.validate(new_password)
    except passwords.WeakPassword as exc:
        return jsonify({'error': str(exc)}), 400

    # Signs the account's other app devices out. The one making the change, if
    # it is the app, stays signed in; browser sessions are left alone.
    identity = _current_identity() or {}
    set_user_password(user['username'], passwords.hash_password(new_password),
                      revoke_app_sessions=True,
                      keep_family=identity.get('family_id'))
    auth_log.info('password changed by %s', user['username'])
    return jsonify({'status': 'changed'})


# Configuration is instance-wide and holds the LLM, Mealie and Tandoor API keys,
# so reading it is as sensitive as writing it: a non-admin who could GET this
# would walk away with the keys. Admin-only in both directions.
@app.route('/api/config', methods=['GET'])
@api_admin_required
def api_get_config():
    return jsonify(load_config())


@app.route('/api/config', methods=['POST'])
@api_admin_required
def api_post_config():
    from config import DEFAULT_CONFIG
    data = request.get_json()
    if not isinstance(data, dict):
        return jsonify({'error': 'JSON object required'}), 400
    valid_keys = set(DEFAULT_CONFIG.keys())
    filtered = {k: v for k, v in data.items() if k in valid_keys}
    if not filtered:
        return jsonify({'error': 'No valid configuration keys provided'}), 400
    current = load_config()
    if 'ai_providers' in filtered:
        # Normalise before storing: a malformed registry would otherwise only
        # surface much later, as an extraction that cannot find its provider.
        # A blank key keeps the one already stored. The settings form posts
        # password inputs that browsers and password managers often leave empty.
        from dataclasses import asdict

        from ai_providers import (
            AiProvider, ProviderModelRequired, parse_providers, require_models,
            serialize_providers,
        )
        existing_keys = {
            provider.id: provider.api_key
            for provider in parse_providers(current.get('ai_providers') or '')
        }
        raw = filtered['ai_providers']
        try:
            records = json.loads(raw) if isinstance(raw, str) and raw.strip() else raw
        except ValueError:
            records = None
        if isinstance(records, list):
            try:
                raw = json.dumps(require_models(records))
            except ProviderModelRequired as exc:
                return jsonify({'error': str(exc), 'code': exc.code,
                                'provider': exc.provider_name}), 400
        merged = []
        for provider in parse_providers(raw if isinstance(raw, str) else ''):
            api_key = provider.api_key or existing_keys.get(provider.id, '')
            if api_key != provider.api_key:
                provider = AiProvider(**{**asdict(provider), 'api_key': api_key})
            merged.append(provider)
        filtered['ai_providers'] = serialize_providers(merged)
    current.update(filtered)
    _persist_config(current)
    get_job_manager().refresh_concurrency()
    return jsonify({'status': 'success', 'saved_keys': list(filtered.keys())})


# ===== Settings Export/Import API Endpoints =====

@app.route('/api/settings/export', methods=['GET'])
@api_admin_required
def export_settings():
    """Export all settings as JSON for backup/transfer."""
    config = load_config()
    
    # Create export data with metadata
    export_data = {
        'version': '1.0',
        'exported_at': datetime.now().isoformat(),
        'settings': config
    }
    
    return jsonify(export_data)


@app.route('/api/settings/import', methods=['POST'])
@api_admin_required
def import_settings():
    """Import settings from a JSON backup file."""
    from config import DEFAULT_CONFIG
    
    data = request.get_json()
    if not data:
        return jsonify({'error': 'No data provided'}), 400
    
    # Handle both direct settings and wrapped format
    if 'settings' in data:
        settings = data['settings']
    else:
        settings = data
    
    # Validate that we have a dictionary
    if not isinstance(settings, dict):
        return jsonify({'error': 'Invalid settings format'}), 400
    
    # Only import known configuration keys
    valid_keys = set(DEFAULT_CONFIG.keys())
    filtered_settings = {k: v for k, v in settings.items() if k in valid_keys}
    
    if not filtered_settings:
        return jsonify({'error': 'No valid settings found in import data'}), 400
    
    # Save the imported settings
    current_config = load_config()
    current_config.update(filtered_settings)
    _persist_config(current_config)
    
    return jsonify({
        'status': 'success',
        'message': f'Imported {len(filtered_settings)} settings',
        'imported_keys': list(filtered_settings.keys())
    })


# ===== Pending Uploads API Endpoints =====

@app.route('/api/pending-uploads', methods=['GET'])
@api_login_required
def get_pending_uploads_api():
    """Get pending recipe uploads waiting for confirmation, scoped to the
    requesting user (admins see all).

    This allows any device/session of the owner to see pending uploads and
    confirm/cancel them.
    """
    # Clean up expired uploads first
    cleanup_expired_pending_uploads()
    jm = get_job_manager()
    user_id, is_admin = _scope()
    pending = jm.get_approvals(user_id=user_id, is_admin=is_admin)
    
    # Prepare response with image data for each pending upload
    results = []
    for upload in pending:
        item = {
            'upload_id': upload['id'],
            'job_id': upload['job_id'],
            'recipe': upload['recipe_data'],
            'output_target': _display_target(upload.get('output_target')),
            'best_image_index': upload.get('best_image_index', 0),
            'selected_image_index': upload.get('selected_image_index', 0),
            'url': upload.get('url'),
            'video_title': upload.get('video_title'),
            'created_at': upload.get('created_at'),
            'expires_at': upload.get('expires_at'),
        }
        
        # Load image data if available
        image_path = upload.get('image_path')
        if image_path and os.path.exists(image_path):
            with open(image_path, 'rb') as f:
                item['image_data'] = base64.b64encode(f.read()).decode('utf-8')
        
        # Load candidate images
        image_candidates = upload.get('image_candidates') or []
        candidate_images_data = []
        for idx, candidate_path in enumerate(image_candidates):
            if os.path.exists(candidate_path):
                with open(candidate_path, 'rb') as f:
                    candidate_images_data.append({
                        'index': idx,
                        'data': base64.b64encode(f.read()).decode('utf-8'),
                        'path': candidate_path,
                        'is_best': idx == upload.get('best_image_index', 0)
                    })
        item['candidate_images'] = candidate_images_data

        results.append(item)

    return jsonify({'pending_uploads': results})


@app.route('/api/pending-uploads/<upload_id>', methods=['GET'])
@api_login_required
def get_pending_upload_api(upload_id):
    """Get a specific pending upload by ID."""
    user_id, is_admin = _scope()
    upload = get_pending_upload(upload_id, user_id=user_id, is_admin=is_admin)
    if not upload or upload['status'] != 'pending':
        return jsonify({'error': 'Pending upload not found'}), 404
    
    item = {
        'upload_id': upload['id'],
        'job_id': upload['job_id'],
        'recipe': upload['recipe_data'],
        'output_target': _display_target(upload.get('output_target')),
        'best_image_index': upload.get('best_image_index', 0),
        'selected_image_index': upload.get('selected_image_index', 0),
        'created_at': upload.get('created_at'),
        'expires_at': upload.get('expires_at'),
    }
    
    # Load image data if available
    image_path = upload.get('image_path')
    if image_path and os.path.exists(image_path):
        with open(image_path, 'rb') as f:
            item['image_data'] = base64.b64encode(f.read()).decode('utf-8')
    
    # Load candidate images
    image_candidates = upload.get('image_candidates') or []
    candidate_images_data = []
    for idx, candidate_path in enumerate(image_candidates):
        if candidate_path and os.path.exists(candidate_path):
            with open(candidate_path, 'rb') as f:
                candidate_images_data.append({
                    'index': idx,
                    'data': base64.b64encode(f.read()).decode('utf-8'),
                    'path': candidate_path,
                    'is_best': idx == upload.get('best_image_index', 0)
                })
    item['candidate_images'] = candidate_images_data

    return jsonify(item)


@app.route('/api/pending-uploads/<upload_id>/confirm', methods=['POST'])
@api_login_required
def confirm_pending_upload_api(upload_id):
    """Confirm a pending upload via REST API (works from any device/session)."""
    data = request.get_json() or {}
    selected_image_index = data.get('selected_image_index')

    user_id, is_admin = _scope()
    upload = get_pending_upload(upload_id, user_id=user_id, is_admin=is_admin)
    if not upload:
        return jsonify({'error': 'Pending upload not found or already processed'}), 404

    jm = get_job_manager()
    result = jm.confirm_approval(
        upload_id, selected_image_index, recipe=data.get('recipe'),
    )
    if not result.get('ok'):
        status = 400 if result.get('code') == 'invalid_recipe' else 404
        return jsonify({'error': result.get('error', 'Already processed')}), status
    return jsonify({'status': 'confirmed', 'upload_id': upload_id,
                    'job_id': result.get('job_id')})


@app.route('/api/pending-uploads/<upload_id>/image', methods=['POST'])
@api_login_required
def add_pending_upload_image_api(upload_id):
    """Add the user's own photo to a pending upload's image choices.

    The photo is validated and re-encoded like a library photo, then offered
    beside the video frames; confirming with its index uploads it everywhere.
    Answers the new choice in the candidate_images shape.
    """
    from kitchen import images as kitchen_images

    user_id, is_admin = _scope()
    upload = get_pending_upload(upload_id, user_id=user_id, is_admin=is_admin)
    if not upload or upload['status'] != 'pending':
        return jsonify({'error': 'Pending upload not found or already processed',
                        'code': 'upload_not_pending'}), 404
    file = request.files.get('image')
    if file is None:
        return jsonify({'error': "Attach an image in the 'image' field", 'code': 'no_image'}), 400
    try:
        data = kitchen_images.prepare_image_bytes(file.read(kitchen_images.MAX_IMAGE_BYTES + 1))
    except kitchen_images.ImageError as exc:
        return jsonify({'error': str(exc), 'code': 'invalid_image'}), 400
    # Beside the video frames in the job's artifact dir: it survives a restart
    # and is pruned with the job (job_manager.prune_artifact_dirs).
    from config import DATA_DIR
    photo_dir = os.path.join(DATA_DIR, 'artifacts', upload['job_id'])
    os.makedirs(photo_dir, exist_ok=True)
    path = os.path.join(photo_dir, f'own-{secrets.token_hex(8)}.jpg')
    with open(path, 'wb') as f:
        f.write(data)
    index = add_pending_upload_candidate(upload_id, path)
    if index is None:
        os.remove(path)
        # Approved or cancelled since the check above, or already full.
        current = get_pending_upload(upload_id, user_id=user_id, is_admin=is_admin)
        if not current or current['status'] != 'pending':
            return jsonify({'error': 'Pending upload not found or already processed',
                            'code': 'upload_not_pending'}), 404
        return jsonify({'error': 'This recipe cannot take more photos',
                        'code': 'too_many_photos'}), 409
    return jsonify({'index': index, 'data': base64.b64encode(data).decode('utf-8'),
                    'path': path, 'is_best': False}), 201


@app.route('/api/pending-uploads/<upload_id>/cancel', methods=['POST'])
@api_login_required
def cancel_pending_upload_api(upload_id):
    """Cancel a pending upload via REST API (works from any device/session)."""
    user_id, is_admin = _scope()
    upload = get_pending_upload(upload_id, user_id=user_id, is_admin=is_admin)
    if not upload:
        return jsonify({'error': 'Pending upload not found or already processed'}), 404

    jm = get_job_manager()
    result = jm.reject_approval(upload_id)
    if not result.get('ok'):
        return jsonify({'error': result.get('error', 'Already processed')}), 404
    return jsonify({'status': 'cancelled', 'upload_id': upload_id,
                    'job_id': result.get('job_id')})


# ===== Push notifications =====

@app.route('/api/push/vapid-key', methods=['GET'])
@api_login_required
def push_vapid_key():
    """Public half of the VAPID pair, for PushManager.subscribe().

    Public by design: this is the applicationServerKey every subscribing
    browser has to see. An empty string means notifications are unavailable on
    this install (pywebpush missing, or the generated key could not be saved),
    which the UI explains instead of offering a toggle that cannot work.
    """
    return jsonify({'key': push.get_public_key()})


@app.route('/api/push/subscribe', methods=['POST'])
@api_login_required
def push_subscribe():
    # Error values are codes the settings page translates, not prose.
    data = request.get_json(silent=True)
    sub = (data.get('subscription') or data) if isinstance(data, dict) else {}
    sub = sub if isinstance(sub, dict) else {}
    keys = sub.get('keys') if isinstance(sub.get('keys'), dict) else {}
    endpoint, p256dh, auth = sub.get('endpoint'), keys.get('p256dh'), keys.get('auth')
    if not all(isinstance(v, str) and v for v in (endpoint, p256dh, auth)):
        return jsonify({'error': 'invalid_subscription'}), 400
    try:
        push.classify_endpoint(endpoint)
    except push.PushEndpointRejected:
        return jsonify({'error': 'push_endpoint_not_allowed'}), 400
    # _current_username() rather than session['user']: api_login_required also
    # accepts a Bearer token, and the Android app has no session cookie to read.
    lang = data.get('lang') if isinstance(data, dict) else None
    lang = lang if lang in push.PUSH_LANGUAGES else None
    # An app sign-in (Bearer, or a WebView session handed off from one) ties the row to its
    # family, so the server drops it when that sign-in ends, even if the app was offline.
    identity = _current_identity() or {}
    try:
        saved = save_push_subscription(identity.get('username'), endpoint, p256dh, auth, lang,
                                       family_id=identity.get('family_id'))
    except FamilyEnded:
        # Signed out after the auth check above: answer as an ended session would.
        return jsonify({'error': 'Authentication required'}), 401
    if saved is None:
        # Another user's row, and the caller could not show the same keys.
        return jsonify({'error': 'push_endpoint_taken'}), 409
    if not saved:
        return jsonify({'error': 'push_store_failed'}), 500
    return jsonify({'status': 'subscribed'})


@app.route('/api/push/language', methods=['POST'])
@api_login_required
def push_language():
    """Change the language of the caller's own subscription.

    Separate from subscribe on purpose: re-posting the browser's subscription
    would move another account's row on a shared browser (same keys), and a
    language switch must never do that.
    """
    data = request.get_json(silent=True)
    data = data if isinstance(data, dict) else {}
    endpoint, lang = data.get('endpoint'), data.get('lang')
    if not isinstance(endpoint, str) or not endpoint or lang not in push.PUSH_LANGUAGES:
        return jsonify({'error': 'invalid_request'}), 400
    if not set_push_subscription_language(_current_username(), endpoint, lang):
        return jsonify({'error': 'push_subscription_not_found'}), 404
    return jsonify({'status': 'updated'})


@app.route('/api/push/unsubscribe', methods=['POST'])
@api_login_required
def push_unsubscribe():
    data = request.get_json() or {}
    endpoint = data.get('endpoint')
    if endpoint:
        # Scoped to the caller: the endpoint arrives in the request body, so an
        # unscoped delete would let any signed-in user silence another's device.
        delete_push_subscription(endpoint, username=_current_username())
    return jsonify({'status': 'unsubscribed'})


# ===== Legacy API (kept for backward compatibility) =====

@app.route('/api/process', methods=['POST'])
@api_login_required
def process_video():
    """Start video processing (legacy endpoint - redirects to job system)."""
    data = request.get_json() or {}
    url = data.get('url', '')
    if not url:
        return jsonify({'error': 'URL is required'}), 400
    result = _start_job_for_url(url)
    return jsonify({'status': 'started', 'message': 'Processing started', **result})


def _emit_preview_payload(payload: dict) -> None:
    """Emit a recipe preview only to the owning user's rooms."""
    rooms = [f"job_{payload.get('job_id')}"]
    owner = payload.get('owner')
    if owner:
        rooms.append(f'user_{owner}')
    for room in rooms:
        socketio.emit('recipe_preview', payload, room=room)


def _display_target(raw: str | None) -> str:
    """Pretty label for a stored output_target (legacy keys or new labels)."""
    from uploaders import TARGET_LABELS
    if not raw:
        return 'recipe manager'
    return TARGET_LABELS.get(raw.strip().lower(), raw)


def _build_preview_payload(upload: dict) -> dict:
    """Reconstruct a recipe_preview payload from a stored pending upload."""
    item = {
        'job_id': upload['job_id'],
        'upload_id': upload['id'],
        'recipe': upload.get('recipe_data'),
        'image_data': None,
        'candidate_images': [],
        'best_image_index': upload.get('best_image_index', 0),
        'output_target': _display_target(upload.get('output_target')),
        'owner': upload.get('user_id'),
    }
    image_path = upload.get('image_path')
    if image_path and os.path.exists(image_path):
        with open(image_path, 'rb') as f:
            item['image_data'] = base64.b64encode(f.read()).decode('utf-8')
    for idx, candidate_path in enumerate(upload.get('image_candidates') or []):
        if candidate_path and os.path.exists(candidate_path):
            with open(candidate_path, 'rb') as f:
                item['candidate_images'].append({
                    'index': idx,
                    'data': base64.b64encode(f.read()).decode('utf-8'),
                    'path': candidate_path,
                    'is_best': idx == upload.get('best_image_index', 0),
                })
    return item


def resume_upload_job(job_id: str, jm) -> None:
    """Upload-phase worker, run against the job owner's tenant."""
    job = get_job(job_id)
    with _tenant_scope(job.get('user_id') if job else None):
        _resume_upload_job(job_id, jm)


def _resume_upload_job(job_id: str, jm) -> None:
    """Upload-phase worker: push an approved artifact to its targets."""
    upload = get_pending_upload_by_job(job_id)
    job = get_job(job_id)
    if not upload or not job or job['status'] != 'uploading':
        return

    recipe_data = upload.get('recipe_data')
    if not recipe_data:
        jm.fail_job(job_id, 'Approved recipe artifact is missing or corrupt')
        return

    jm.update_progress(job_id, 'upload',
                       f"Uploading to {upload.get('output_target') or 'recipe manager'}...", 95)

    candidates = upload.get('image_candidates') or []
    selected = upload.get('selected_image_index', upload.get('best_image_index', 0)) or 0
    image_path = upload.get('image_path')
    if candidates and 0 <= selected < len(candidates):
        image_path = candidates[selected]

    target_count = len(get_enabled_targets())
    # The recipe goes out in its owner's units, whoever approved it.
    owner = upload.get('user_id') or job.get('user_id')
    final_target, failures = upload_recipe_to_targets(recipe_data, image_path, username=owner)

    if failures and len(failures) == target_count:
        msgs = '; '.join(f"{t}: {msg}" for t, msg in failures)
        jm.fail_job(job_id, f'All uploads failed: {msgs}')
        return

    if failures:
        msgs = '; '.join(f"{t}: {msg}" for t, msg in failures)
        jm.update_progress(job_id, 'complete',
                           f'Uploaded to {final_target}. Failed: {msgs}', 100)
    else:
        jm.update_progress(job_id, 'complete',
                           f'Recipe uploaded successfully to {final_target}!', 100)

    jm.complete_job(job_id, recipe_data, image_path, final_target)


def _job_gate(job_id: str, user: str | None):
    """The pipeline's gate for this job: extensions may refuse it once its length is known."""
    def gate(kind: str, seconds: float | None) -> str | None:
        try:
            extensions.hooks.emit('job.measured', job_id=job_id, user=user, kind=kind, seconds=seconds)
        except extensions.JobRefused as exc:
            return exc.message
        return None
    return gate


def process_video_job(job_id, jm):
    """Background task for a job, run against its owner's tenant."""
    job = get_job(job_id)
    with _tenant_scope(job.get('user_id') if job else None):
        _process_video_job(job_id, jm)


def _process_video_job(job_id, jm):
    """Background task — delegates to shared pipeline module."""
    from pipeline import (
        PipelineStats,
        PreviewWaiter,
        run_url_pipeline,
    )
    from config import config as app_config

    job = get_job(job_id)
    if not job:
        return

    stats = PipelineStats()
    # The preview switch is read here, before the pipeline's own reload.
    # A save that only reached SQLite would otherwise skip the preview the
    # settings page says is on.
    app_config.reload()

    class Reporter:
        def is_cancelled(self):
            return jm.is_cancelled(job_id)

        def update(self, stage, message, percent, video_title=None):
            jm.update_progress(job_id, stage, message, percent, video_title)

    reporter = Reporter()

    preview = None
    if app_config.CONFIRM_BEFORE_UPLOAD:
        def emit_preview(payload):
            payload['owner'] = job.get('user_id')
            _emit_preview_payload(payload)

        preview = PreviewWaiter(
            job_id=job_id,
            target_label=format_targets(get_enabled_targets()),
            emit_preview=emit_preview,
            open_approval_fn=lambda **kw: jm.open_approval(**kw),
            is_cancelled=reporter.is_cancelled,
        )

    owner = job.get('user_id')
    gate = _job_gate(job_id, owner) if extensions.hooks.has('job.measured') else None
    if video_upload.is_upload_url(job['url']):
        result = video_upload.run_job(job, reporter, stats=stats, preview=preview, username=owner, gate=gate)
    else:
        result = run_url_pipeline(job['url'], reporter, stats=stats, preview=preview, username=owner,
                                  gate=gate)

    if result.awaiting_approval:
        # Slot-free approval: worker returns; the slot is now free and the
        # upload happens in a fresh worker once the user approves.
        return
    if result.error == 'cancelled':
        return
    if result.error:
        jm.fail_job(job_id, result.error, stats.llm_tokens_estimate)
        return

    jm.complete_job(
        job_id,
        result.recipe_data,
        result.image_path,
        result.output_target,
        llm_tokens=result.llm_tokens_estimate or stats.llm_tokens_estimate,
    )


def _socket_job_id(data):
    """Read a job id from a socket payload.

    The current UI sends the id as a string. Older pages send
    ``{"job_id": "<id>"}``. Both are accepted. Anything else is ignored
    so a mismatched payload cannot crash the handler.
    """
    if isinstance(data, str):
        job_id = data.strip()
        return job_id or None
    if isinstance(data, dict):
        job_id = data.get('job_id')
        if isinstance(job_id, str):
            job_id = job_id.strip()
        return job_id or None
    return None


# ===== WebSocket Handlers =====

@socketio.on('connect')
def handle_connect():
    if not _socketio_authenticated():
        return False
    identity = _current_identity()
    join_room(f"user_{identity['username']}")
    # A handed-off WebView session, or a Bearer token, belongs to an app
    # sign-in family; revoking it closes the socket (_disconnect_family_sockets).
    family_id = identity.get('family_id')
    if family_id is not None:
        join_room(_family_room(family_id))
        # A revocation that committed after the check above may have looked for
        # this socket before it joined the room, so look again, uncached.
        if mobile_auth.family_account(identity['username'], family_id) is None:
            return False
    emit('connected', {'status': 'Connected to server'})


@socketio.on('subscribe_job')
def handle_subscribe_job(data):
    if not _socket_event_allowed():
        return False
    job_id = _socket_job_id(data)
    if job_id:
        user_id, is_admin = _scope()
        job = get_job(job_id, user_id=user_id, is_admin=is_admin)
        if not job:
            emit('error', {'message': 'Job not found'})
            return
        join_room(f'job_{job_id}')
        # Another account's job is visible only to an admin: keep the room
        # only while that role lasts (job_watchers).
        owner = job.get('user_id')
        if owner and owner != user_id:
            job_watchers.watch(f'job_{job_id}', request.sid, user_id)
        emit('subscribed', {'job_id': job_id, 'status': 'subscribed'})


@socketio.on('unsubscribe_job')
def handle_unsubscribe_job(data):
    if not _socket_event_allowed():
        return False
    job_id = _socket_job_id(data)
    if job_id:
        leave_room(f'job_{job_id}')
        job_watchers.unwatch(f'job_{job_id}', request.sid)
        emit('unsubscribed', {'job_id': job_id, 'status': 'unsubscribed'})


@socketio.on('disconnect')
def handle_disconnect(*_args):
    job_watchers.forget_sid(request.sid)


@socketio.on('confirm_upload')
def handle_confirm_upload(data):
    if not _socket_event_allowed():
        return False
    if not isinstance(data, dict):
        return
    upload_id = data.get('upload_id')
    selected_image_index = data.get('selected_image_index')
    if not upload_id:
        return
    user_id, is_admin = _scope()
    upload = get_pending_upload(upload_id, user_id=user_id, is_admin=is_admin)
    if not upload:
        emit('error', {'message': 'Pending upload not found'})
        return
    result = get_job_manager().confirm_approval(
        upload_id, selected_image_index, recipe=data.get('recipe'),
    )
    if not result.get('ok'):
        emit('error', {'message': result.get('error', 'Pending upload not found')})


@socketio.on('cancel_upload')
def handle_cancel_upload(data):
    if not _socket_event_allowed():
        return False
    if not isinstance(data, dict):
        return
    upload_id = data.get('upload_id')
    if not upload_id:
        return
    user_id, is_admin = _scope()
    upload = get_pending_upload(upload_id, user_id=user_id, is_admin=is_admin)
    if not upload:
        emit('error', {'message': 'Pending upload not found'})
        return
    get_job_manager().reject_approval(upload_id)


# Resume first: restoring jobs can enqueue an already-approved upload, and
# that worker claims the job only once the upload callback exists.
job_manager.set_resume_func(resume_upload_job)
job_manager.set_process_func(process_video_job)


def _reemit_parked_previews() -> None:
    """After a restart, re-emit previews for jobs parked in awaiting_approval."""
    jm = get_job_manager()
    try:
        for upload in jm.get_approvals():
            _emit_preview_payload(_build_preview_payload(upload))
    except Exception as exc:
        print(f'[Jobs] failed to re-emit parked previews: {exc}')


_reemit_parked_previews()


# ===== Kitchen (library, planner, shopping, Sous Chef) =====

import kitchen.web as kitchen_web  # noqa: E402

kitchen_web.init_app(
    app,
    socketio=socketio,
    current_user=_current_username,
    is_admin=_current_user_is_admin,
    start_backfill=os.getenv('KITCHEN_BACKFILL', 'true').lower() not in ('false', '0', 'no'),
    current_account=lambda: (lambda identity: mobile_auth.account_id(identity['user_id'])
                             if identity and identity.get('user_id') else None)(_current_identity()),
)

import admin_devices  # noqa: E402

admin_devices.init_app(
    app,
    admin_required=api_admin_required,
    current_identity=_current_identity,
    private_json=_private_json,
    auth_log=auth_log,
)

# Optional extensions named in PAR_EXTENSIONS (none by default). They add routes
# and hook callbacks; see extensions.py. Loaded after every explicit route and
# before the catch-all below, which has to stay last.

def _extension_sign_in(sub: str, *, username: str, email: str | None = None,
                       is_admin: bool = False) -> dict:
    """Sign the current request's browser in as the account identified by `sub`.

    For an extension that authenticates people itself (a verified email, say).
    The account is created on first use; `sub` is its stable identity, the way
    an OIDC subject is, so it must not be reused for anyone else. `is_admin`
    is for the operator's own accounts only: it grants the settings pages, and
    is re-applied at every sign-in. Returns the account row.
    """
    account = upsert_oidc_user(sub, username, email=email, is_admin=is_admin)
    _establish_session(account['username'], user_id=account['id'])
    return account


app.extensions['par'] = extensions.Services(sign_in=_extension_sign_in)
extensions.load_extensions(app)
# An extension that assigns tenants makes the kitchen fail closed: work with no
# tenant chosen raises instead of reading the default data (tenancy.py).
tenancy.set_strict(extensions.hooks.has('tenant.resolve'))


# ===== SPA Catch-All Route =====
# Must be registered AFTER every explicit route so those keep precedence.

@app.route('/<path:path>')
def spa_catch_all(path):
    if path.startswith('api/'):
        return jsonify({'error': 'Not found'}), 404
    full_path = os.path.join(FRONTEND_DIST, path)
    if os.path.isfile(full_path):
        response = send_from_directory(FRONTEND_DIST, path)
        response.headers['Cache-Control'] = _dist_cache_control(path)
        return response
    # A chunk from a replaced build must fail as a load error, not parse the
    # shell as JavaScript, and the failure must not be cached either.
    normalized = posixpath.normpath(path)
    if normalized == 'assets' or normalized.startswith('assets/'):
        response = make_response('Not found\n', 404)
        response.mimetype = 'text/plain'
        response.headers['Cache-Control'] = 'no-store'
        return response
    if os.path.exists(os.path.join(FRONTEND_DIST, 'index.html')):
        return _spa_index()
    return jsonify({'error': 'Not found'}), 404


if __name__ == '__main__':
    load_dotenv()
    host = os.getenv('HOST', '0.0.0.0')
    port = int(os.getenv('PORT', '5006'))
    debug = os.getenv('FLASK_DEBUG', 'false').lower() in ('true', '1', 'yes')
    # One process on purpose: staged imports, job-intake keys, the sign-in
    # throttle and Socket.IO rooms live in this process's memory. More than
    # one worker needs them moved out first (ADR 0001, "One server process").
    socketio.run(app, debug=debug, host=host, port=port, allow_unsafe_werkzeug=True, use_reloader=debug)
