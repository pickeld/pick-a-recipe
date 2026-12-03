"""Web Push delivery for recipe job outcomes.

Socket.IO already tells the browser the moment a job changes state, but only
while a tab is open. Extraction runs for minutes, so the signal that actually
matters -- your recipe is ready, needs approval, or failed -- almost always
lands after the user has moved on. This module delivers that signal through
the OS instead.

Everything here is best-effort. A push service being slow or down must never
hold up or fail a recipe: sends run off the worker thread and every failure is
swallowed after pruning whatever is no longer deliverable.

VAPID keys
----------
The VAPID pair identifies this server to the browser's push service. The
private key is a credential, so it is never committed and never hardcoded:
VAPID_PRIVATE_KEY / VAPID_PUBLIC_KEY from the environment win, and otherwise a
P-256 pair is generated on first use from the platform CSPRNG and persisted to
the config table. That keeps a self-hosted install working with no setup while
still letting an operator manage the key properly.

Destinations
------------
Endpoints arrive from the client, and the server POSTs to them, so only known
push services are accepted: the browser vendors' hosts, plus relay and
UnifiedPush origins an operator lists in the environment. The same check runs
when a browser subscribes and again before every send.
"""

import base64
import functools
import json
import logging
import os
import re
import threading
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from typing import Literal, NamedTuple, Optional
from urllib.parse import urlsplit

import requests

from config import config, set_config_value
from database import delete_push_subscription, get_push_subscriptions

logger = logging.getLogger(__name__)

# Soft import: an install that has not run `pip install -r requirements.txt`
# since this landed should lose notifications, not the whole app.
try:
    from pywebpush import WebPushException, webpush
    _PYWEBPUSH_IMPORT_ERROR: Optional[str] = None
except ImportError as exc:  # pragma: no cover - exercised only on stale installs
    webpush = None  # type: ignore[assignment]
    WebPushException = Exception  # type: ignore[assignment,misc]
    _PYWEBPUSH_IMPORT_ERROR = str(exc)

# Two workers is plenty: one notification per job, and each send is a single
# short HTTPS POST. Bounded on purpose so an unreachable push service backs up
# here instead of spawning a thread per job.
_executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix='webpush')
_key_lock = threading.Lock()

# A notification body longer than this is unreadable on a lock screen anyway.
_MAX_BODY_CHARS = 300
_MAX_TITLE_CHARS = 120

# Serialized UTF-8 JSON. aes128gcm adds 103 bytes, which keeps the ciphertext
# well inside the 4,096 bytes push services accept, with room for a relay to
# wrap it (an APNs envelope base64-encodes it).
_MAX_PAYLOAD_BYTES = 2048
_MAX_URL_CHARS = 512
_MAX_TAG_CHARS = 128
_DEFAULT_TAG = 'pick-a-recipe'

# Left dangling at a cut, these render as a stray mark or reorder the ellipsis.
_DANGLING = frozenset(
    '\u200d\ufe0e\ufe0f\u200e\u200f'
    '\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069'
)

# Browser push services, matched exactly. Windows hands out per-region
# subdomains, so that one is matched as a suffix.
_BROWSER_PUSH_HOSTS = frozenset({
    'fcm.googleapis.com',
    'updates.push.services.mozilla.com',
    'web.push.apple.com',
})
_BROWSER_PUSH_SUFFIXES = ('.notify.windows.com',)

# No public relay exists yet. Operators opt in with PUSH_RELAY_ORIGINS.
DEFAULT_RELAY_ORIGIN: Optional[str] = None

_MAX_ENDPOINT_CHARS = 2048
_LABEL_RE = re.compile(r'^(?!-)[a-z0-9-]{1,63}(?<!-)$')
# The relay's sealed ID: `<version><kid>.<base64url>` (push-relay/security.py).
# Its /register body is capped at 1 KiB, so real IDs stay far under
# _MAX_ENDPOINT_CHARS, which bounds the whole URL.
_RELAY_PATH_RE = re.compile(r'^/push/[A-Za-z0-9]{2,17}\.[A-Za-z0-9_-]+$')
_BLOCKED_SUFFIXES = ('.localhost', '.local', '.internal')

Transport = Literal['webpush', 'relay', 'unifiedpush']


class PushEndpointRejected(ValueError):
    """The endpoint is not a push service this server will send to."""


class PushDestination(NamedTuple):
    origin: str
    url: str
    kind: Transport
    host: str


# How long a push service should hold a notification for a device that is
# offline. pywebpush defaults this to 0, which means "deliver only if the
# device is connected this instant, otherwise discard" -- the exact case this
# feature exists for, since extraction finishes long after the user left.
_DEFAULT_TTL_SECONDS = 6 * 60 * 60

# Subscriptions the push service has permanently disowned -- the browser was
# uninstalled, or the user revoked permission. Any other status is transient
# and the row is kept.
_DEAD_SUBSCRIPTION_STATUSES = frozenset({404, 410})


def _b64url(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b'=').decode('ascii')


def _generate_keypair() -> tuple[str, str]:
    """Mint a P-256 VAPID pair, base64url-encoded as the Web Push spec wants."""
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ec

    key = ec.generate_private_key(ec.SECP256R1())
    private_raw = key.private_numbers().private_value.to_bytes(32, 'big')
    public_raw = key.public_key().public_bytes(
        serialization.Encoding.X962,
        serialization.PublicFormat.UncompressedPoint,
    )
    return _b64url(public_raw), _b64url(private_raw)


def _stored_keys() -> tuple[str, str]:
    """Current VAPID pair: environment first, then the config table.

    Environment wins here, the opposite of the settings-backed API keys.
    Nobody types a VAPID key into the settings UI -- the stored pair is
    self-generated -- so an operator who sets the environment explicitly is
    making the more deliberate statement of the two.
    """
    env_public = (os.environ.get('VAPID_PUBLIC_KEY') or '').strip()
    env_private = (os.environ.get('VAPID_PRIVATE_KEY') or '').strip()
    if env_public and env_private:
        return env_public, env_private

    config.reload()
    return config.VAPID_PUBLIC_KEY, config.VAPID_PRIVATE_KEY


def ensure_keys() -> tuple[str, str]:
    """Return the VAPID pair, generating and persisting one if needed."""
    public, private = _stored_keys()
    if public and private:
        return public, private

    with _key_lock:
        # Re-read inside the lock: a concurrent caller may have just made one,
        # and a second pair would silently invalidate every live subscription.
        public, private = _stored_keys()
        if public and private:
            return public, private

        public, private = _generate_keypair()
        stored = set_config_value('vapid_public_key', public) and set_config_value(
            'vapid_private_key', private
        )
        if not stored:
            logger.error(
                'Could not persist the generated VAPID keys. Notifications are '
                'disabled: an unsaved pair would change on restart and silently '
                'break every subscription.'
            )
            return '', ''

        config.reload()
        logger.info('Generated a VAPID key pair for Web Push notifications.')
        return public, private


def is_available() -> bool:
    """Whether a push can actually be sent right now."""
    if webpush is None:
        return False
    public, private = ensure_keys()
    return bool(public and private)


def get_public_key() -> str:
    """The applicationServerKey the browser needs to subscribe."""
    if webpush is None:
        return ''
    return ensure_keys()[0]


def _vapid_claims() -> dict:
    """Contact details the push service can use to reach the operator.

    The spec wants a real mailto:/https: URI. VAPID_SUBJECT overrides; the
    default is a non-routable placeholder, which push services accept.
    """
    subject = (os.environ.get('VAPID_SUBJECT') or config.VAPID_SUBJECT or '').strip()
    if not subject:
        subject = 'mailto:admin@pick-a-recipe.invalid'
    return {'sub': subject}


def _parse_https(value: object) -> tuple[str, str, str]:
    """Host, path and query of a strict https URL on the default port.

    The host comes back lowercased, without a trailing dot. Anything a parser
    could read two ways (credentials, percent-escapes or brackets in the host,
    backslashes, whitespace) is refused rather than normalized.
    """
    if not isinstance(value, str) or not value or len(value) > _MAX_ENDPOINT_CHARS:
        raise PushEndpointRejected('not a URL of acceptable length')
    if not value.isascii() or any(ch <= ' ' or ch in '\\#\x7f' for ch in value):
        raise PushEndpointRejected('unexpected characters or a fragment')
    if value[:8].lower() != 'https://':
        raise PushEndpointRejected('not https')
    try:
        parts = urlsplit(value)
    except ValueError as exc:
        raise PushEndpointRejected('unparseable URL') from exc
    if any(ch in parts.netloc for ch in '@%[]'):
        raise PushEndpointRejected('credentials or an ambiguous host')
    host, has_port, port = parts.netloc.partition(':')
    if has_port and port != '443':
        raise PushEndpointRejected('port other than 443')
    host = host.lower()
    if host.endswith('.'):
        host = host[:-1]
    labels = host.split('.')
    if len(labels) < 2 or not all(_LABEL_RE.match(label) for label in labels):
        raise PushEndpointRejected('malformed host')
    # Covers dotted IPv4 and the forms inet_aton also reads as one ("127.1",
    # "0x7f.1"); no real TLD looks like that. IPv6 needs brackets or colons.
    if re.match(r'^(\d+|0x[0-9a-f]*)$', labels[-1]):
        raise PushEndpointRejected('IP literal')
    if host.endswith(_BLOCKED_SUFFIXES):
        raise PushEndpointRejected('local host')
    return host, parts.path, parts.query


@functools.lru_cache(maxsize=16)
def _parse_origins(variable: str, raw: str) -> tuple[str, ...]:
    # Cached per value, so a bad entry is warned about once, not on every send.
    if raw.strip().lower() in ('', 'none'):
        return ()
    origins: list[str] = []
    for index, entry in enumerate(raw.split(','), start=1):
        entry = entry.strip()
        if not entry:
            continue
        try:
            host, path, query = _parse_https(entry)
            if path not in ('', '/') or query:
                raise PushEndpointRejected('an origin has no path or query')
        except PushEndpointRejected as exc:
            # Position only: a pasted entry can carry credentials or a token.
            logger.warning('Ignoring %s entry %d: %s.', variable, index, exc)
            continue
        origin = 'https://' + host
        if origin not in origins:
            origins.append(origin)
    return tuple(origins)


def relay_origins() -> tuple[str, ...]:
    """Push relays this server may send to, from PUSH_RELAY_ORIGINS."""
    raw = os.environ.get('PUSH_RELAY_ORIGINS')
    if raw is None:
        raw = DEFAULT_RELAY_ORIGIN or ''
    return _parse_origins('PUSH_RELAY_ORIGINS', raw)


def unifiedpush_origins() -> tuple[str, ...]:
    """UnifiedPush servers an operator listed, when PUSH_UNIFIEDPUSH is on."""
    enabled = (os.environ.get('PUSH_UNIFIEDPUSH') or '').strip().lower()
    if enabled not in ('1', 'true', 'yes', 'on'):
        return ()
    listed = _parse_origins('UNIFIEDPUSH_ORIGINS', os.environ.get('UNIFIEDPUSH_ORIGINS') or '')
    return _without_relays(listed, relay_origins())


@functools.lru_cache(maxsize=16)
def _without_relays(listed: tuple[str, ...], relays: tuple[str, ...]) -> tuple[str, ...]:
    # An origin in both lists would be classified as a relay and sent to
    # without DNS pinning, so the UnifiedPush listing loses.
    for origin in listed:
        if origin in relays:
            logger.warning(
                'Ignoring UNIFIEDPUSH_ORIGINS entry %s: it is also listed in '
                'PUSH_RELAY_ORIGINS.', origin,
            )
    return tuple(origin for origin in listed if origin not in relays)


def classify_endpoint(endpoint: object) -> PushDestination:
    """Validate a subscription endpoint against the destination policy.

    Raises PushEndpointRejected for anything that is not a known browser push
    service, a configured relay, or an admin-listed UnifiedPush server.
    """
    host, path, query = _parse_https(endpoint)
    if not path.startswith('/'):
        raise PushEndpointRejected('missing path')
    origin = 'https://' + host
    url = origin + path + ('?' + query if query else '')
    if host in _BROWSER_PUSH_HOSTS or host.endswith(_BROWSER_PUSH_SUFFIXES):
        return PushDestination(origin, url, 'webpush', host)
    if origin in relay_origins():
        if query or not _RELAY_PATH_RE.match(path):
            raise PushEndpointRejected('relay endpoint is not /push/<id>')
        return PushDestination(origin, url, 'relay', host)
    if origin in unifiedpush_origins():
        return PushDestination(origin, url, 'unifiedpush', host)
    raise PushEndpointRejected('not an allowed push service')


class _NoRedirectSession(requests.Session):
    """A redirect would send the push somewhere the policy never approved."""

    # Not max_redirects = 0: requests raises on that even with redirects off.
    def request(self, *args, **kwargs):
        kwargs['allow_redirects'] = False
        return super().request(*args, **kwargs)


def _send_target(dest: PushDestination) -> tuple[str, dict, requests.Session]:
    """The URL to POST to, extra headers, and the session to POST with.

    A UnifiedPush server is self-hosted, so its name could resolve to a
    private address. Connect to the public IP checked here, keeping Host and
    TLS on the real name, and bypass proxies that would resolve it again.
    """
    session = _NoRedirectSession()
    if dest.kind != 'unifiedpush':
        return dest.url, {}, session
    from url_safety import TlsHostnameAdapter, pin_public_http_url

    hostname, pinned_url, _ = pin_public_http_url(dest.url)
    session.trust_env = False
    session.mount('https://', TlsHostnameAdapter(hostname))
    return pinned_url, {'Host': dest.host}, session


def _host_for_log(endpoint: object) -> str:
    try:
        host = urlsplit(endpoint).hostname if isinstance(endpoint, str) else None
    except ValueError:
        host = None
    return repr((host or '?')[:100])


def _squash(value: object) -> str:
    text = '' if value is None else str(value)
    # Control characters, and lone surrogates (model output and JSON-LD can
    # carry "\ud83c"), which cannot be encoded as UTF-8 at all.
    text = ''.join(
        ch for ch in text
        if unicodedata.category(ch) not in ('Cc', 'Cs') or ch.isspace()
    )
    return ' '.join(text.split())


def _clip(text: str, limit: int) -> str:
    """At most `limit` code points, ending in an ellipsis if anything was cut."""
    if len(text) <= limit:
        return text
    if limit <= 0:
        return ''
    cut = text[: limit - 1]
    while cut and (
        cut[-1] in _DANGLING or cut[-1].isspace() or unicodedata.combining(cut[-1])
    ):
        cut = cut[:-1]
    return cut + '…'


def _fit_payload(payload: dict[str, str]) -> str:
    """Serialize a notification within _MAX_PAYLOAD_BYTES of UTF-8 JSON.

    The body gives way first, then the title. The link and tag are never
    trimmed, only replaced with a safe default when malformed.
    """
    url = payload.get('url')
    if (
        not isinstance(url, str) or not url.startswith('/') or url.startswith('//')
        or '\\' in url or not url.isascii() or not url.isprintable()
        or len(url) > _MAX_URL_CHARS
    ):
        # isprintable: browsers drop tabs and newlines, so "/\t/evil" is "//evil".
        url = '/'
    tag = payload.get('tag')
    if (
        not isinstance(tag, str) or not tag or not tag.isprintable()
        or len(tag) > _MAX_TAG_CHARS
    ):
        tag = _DEFAULT_TAG
    fields = {
        'title': _clip(_squash(payload.get('title')), _MAX_TITLE_CHARS),
        'body': _clip(_squash(payload.get('body')), _MAX_BODY_CHARS),
    }

    def encode(**override: str) -> str:
        return json.dumps(
            {**fields, **override, 'url': url, 'tag': tag},
            ensure_ascii=False, separators=(',', ':'),
        )

    for name in ('body', 'title'):
        if len(encode().encode('utf-8')) <= _MAX_PAYLOAD_BYTES:
            break
        text = fields[name]
        low, high = 0, len(text)
        while low < high:
            mid = (low + high + 1) // 2
            if len(encode(**{name: _clip(text, mid)}).encode('utf-8')) <= _MAX_PAYLOAD_BYTES:
                low = mid
            else:
                high = mid - 1
        fields[name] = _clip(text, low)
    return encode()


def _deliver(username: str, payloads: dict[str, str], ttl: int) -> None:
    """Fan a payload out to every device the user has registered, each in its language."""
    subscriptions = get_push_subscriptions(username)
    if not subscriptions:
        return

    public, private = ensure_keys()
    if not private:
        return

    claims = _vapid_claims()

    for sub in subscriptions:
        endpoint = sub['endpoint']
        try:
            dest = classify_endpoint(endpoint)
        except PushEndpointRejected as exc:
            # Skipped, never deleted: a host dropped by a config change comes
            # back when the config does.
            logger.warning(
                'Skipped a push to %s: host %s is not allowed (%s).',
                username, _host_for_log(endpoint), exc,
            )
            continue
        try:
            url, headers, session = _send_target(dest)
            with session:
                webpush(
                    subscription_info={
                        'endpoint': url,
                        'keys': {'p256dh': sub['p256dh'], 'auth': sub['auth']},
                    },
                    data=payloads.get(sub.get('lang') or 'en') or payloads['en'],
                    vapid_private_key=private,
                    # Pinned sends POST to an IP; the audience is still the name.
                    vapid_claims={**claims, 'aud': dest.origin},
                    ttl=ttl,
                    timeout=10,
                    headers=headers,
                    requests_session=session,
                )
        except WebPushException as exc:
            response = getattr(exc, 'response', None)
            status = getattr(response, 'status_code', None)
            if status in _DEAD_SUBSCRIPTION_STATUSES:
                # The endpoint is gone for good. Drop it so a dead browser does
                # not earn a failed request on every future recipe.
                delete_push_subscription(endpoint, username=username)
                logger.info('Dropped an expired push subscription for %s.', username)
            elif (
                status == 403 and dest.kind == 'relay'
                and 'vapid_key_mismatch' in (getattr(response, 'text', '') or '')
            ):
                logger.warning(
                    'Relay %s refused a push to %s: the subscription was made '
                    'with a different VAPID key. That device has to turn '
                    'notifications on again.', dest.host, username,
                )
            else:
                logger.warning(
                    'Push to %s via %s failed (status %s).', username, dest.host, status,
                )
        except requests.RequestException as exc:
            # The class name only: requests puts the full URL, token and all,
            # into its connection and TLS error messages.
            logger.warning(
                'Push to %s via %s failed: %s.', username, dest.host, type(exc).__name__,
            )
        except ValueError as exc:
            # url_safety refused the address a UnifiedPush host resolved to.
            logger.warning('Push to %s via %s not sent: %s', username, dest.host, exc)
        except Exception:
            # Never let a notification take a recipe down with it.
            logger.exception('Unexpected error pushing to %s.', username)


# Notification text per language. Templates are ours; params are filled in
# with str.format, so a recipe name can never act as a placeholder.
PUSH_LANGUAGES = ('en', 'he')
_MESSAGES: dict[str, dict[str, tuple[str, str]]] = {
    'recipe_saved': {
        'en': ('Recipe saved', '{recipe} was added to {target}.'),
        'he': ('המתכון נשמר', 'המתכון {recipe} נוסף ל־{target}.'),
    },
    'recipe_failed': {
        'en': ('Recipe failed', '{error}'),
        'he': ('חילוץ המתכון נכשל', '{error}'),
    },
    'recipe_failed_unknown': {
        'en': ('Recipe failed', 'Extraction did not finish.'),
        'he': ('חילוץ המתכון נכשל', 'החילוץ לא הסתיים.'),
    },
    'recipe_needs_approval': {
        'en': ('Recipe needs your approval', '{recipe} is ready to review.'),
        'he': ('מתכון ממתין לאישור', 'המתכון {recipe} מוכן לבדיקה.'),
    },
}
# Hebrew says "המתכון <name>", so a missing name just leaves "המתכון"
# (_fit_payload collapses the double space).
_DEFAULT_RECIPE_NAME = {'en': 'Your recipe', 'he': ''}
# uploaders.format_targets labels and joiner; product names stay as they are.
_TARGET_NAMES = {'he': {'Library': 'ספריית המתכונים', 'no target': 'שום יעד'}}
_TARGET_JOINER = {'en': ' & ', 'he': ' ו־'}


def _render(message: str, lang: str, params: dict[str, str]) -> tuple[str, str]:
    title, body = _MESSAGES[message][lang]
    names = _TARGET_NAMES.get(lang, {})
    target = _TARGET_JOINER[lang].join(
        names.get(part, part) for part in str(params.get('target') or '').split(' & '))
    values = {**params, 'target': target, 'recipe': params.get('recipe') or _DEFAULT_RECIPE_NAME[lang]}
    return title, body.format(**values)


def notify_user(
    username: Optional[str],
    *,
    title: str = '',
    body: str = '',
    message: Optional[str] = None,
    params: Optional[dict[str, str]] = None,
    url: str = '/',
    tag: Optional[str] = None,
    ttl: int = _DEFAULT_TTL_SECONDS,
) -> None:
    """Queue a notification. Returns immediately; delivery happens off-thread.

    Called from job worker threads, so it must not raise and must not block:
    the caller is in the middle of finishing someone's recipe.

    `message` names an entry in _MESSAGES, rendered in each device's language
    with `params`; plain `title` and `body` go out as they are.

    `ttl` is how long the push service should keep trying to reach an offline
    device. Shorten it for anything that goes stale -- a notification that
    arrives after the thing it describes has lapsed is worse than none.
    """
    if not username:
        return
    if webpush is None:
        if _PYWEBPUSH_IMPORT_ERROR:
            logger.debug(
                'Skipping notification, pywebpush is unavailable: %s',
                _PYWEBPUSH_IMPORT_ERROR,
            )
        return

    try:
        texts = (
            {lang: _render(message, lang, params or {}) for lang in PUSH_LANGUAGES}
            if message else {'en': (title, body)}
        )
        # Collapses supersedable notifications for the same job, so a user
        # who was away does not come back to three cards about one recipe.
        data = {
            lang: _fit_payload({'title': t, 'body': b, 'url': url, 'tag': tag or _DEFAULT_TAG})
            for lang, (t, b) in texts.items()
        }
    except Exception:
        # Runs on the job's thread: a bad notification must not fail the job.
        logger.exception('Could not build a notification for %s.', username)
        return

    try:
        _executor.submit(_deliver, username, data, max(0, ttl))
    except RuntimeError:
        # Interpreter shutting down. Nothing worth reporting.
        pass
