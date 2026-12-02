"""Blind Web Push relay core.

A device registers its platform token (FCM or APNs) and the VAPID public key
allowed to push to it; the relay seals both into an opaque endpoint ID and
keeps no database.

Settings for RelayConfig.from_env:

    RELAY_ORIGIN         required; canonical https origin on 443, e.g. https://relay.example
    RELAY_SEAL_KEYS      required; "k2:<base64>,k1:<base64>". The first key seals, all open
    ALLOWED_APP_IDS      required; comma-separated app IDs that may register
    TRUSTED_PROXY_COUNT  proxies whose X-Forwarded-For entry is trusted (default 0)
    RATE_SOURCE_PER_MINUTE, RATE_SOURCE_BURST                    60, 30 per source, every route
    RATE_SOURCE_48_PER_MINUTE, RATE_SOURCE_48_BURST              300, 120 per IPv6 /48, every route
    RATE_REGISTER_PER_MINUTE, RATE_REGISTER_BURST                10, 5 per source on /register
    RATE_REGISTER_48_PER_MINUTE, RATE_REGISTER_48_BURST          30, 15 per IPv6 /48 on /register

A source is an IPv4 address or an IPv6 /64; IPv4-mapped and NAT64 addresses
count as the IPv4 address they carry. Every bucket belongs to one caller;
there is no shared budget that some callers could spend for everyone.
Registration is stateless, so it needs none.

Logs carry outcome codes only: never tokens, endpoint paths or bodies.
"""

import json
import logging
import re
import traceback
from dataclasses import dataclass
from typing import Mapping, Optional, Protocol

from flask import Flask, Response, jsonify, request
from werkzeug.exceptions import HTTPException
from werkzeug.middleware.proxy_fix import ProxyFix

from limits import Limiter, Rate, source_keys
from security import KeyRing, Registration, key_fingerprint, parse_p256_key

logger = logging.getLogger('push_relay')

MAX_REGISTER_BYTES = 1024
_APP_ID = re.compile(r'[A-Za-z0-9][A-Za-z0-9._-]{0,127}')
_TOKENS = {
    'fcm': re.compile(r'[A-Za-z0-9_:-]{32,512}'),
    'apns': re.compile(r'(?:[0-9A-Fa-f]{2}){32,100}'),
}
_APNS_ENVS = frozenset({'production', 'sandbox'})
_HOST = re.compile(r'(?=.{1,253}$)[a-z0-9](?:[a-z0-9-]*[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]*[a-z0-9])?)*')
_HTTP_ERROR_CODES = {413: 'payload_too_large'}


@dataclass(frozen=True)
class PushOptions:
    ttl: int
    urgency: str = 'normal'
    topic: Optional[str] = None


class Sender(Protocol):
    def send(self, device: Registration, ciphertext: bytes, options: PushOptions) -> None: ...


@dataclass(frozen=True)
class RelayConfig:
    origin: str
    seal_keys: KeyRing
    allowed_app_ids: frozenset
    trusted_proxies: int = 0
    source_rate: Rate = Rate(60, 60, 30)
    source48_rate: Rate = Rate(300, 60, 120)
    register_rate: Rate = Rate(10, 60, 5)
    register48_rate: Rate = Rate(30, 60, 15)

    def __post_init__(self):
        host = self.origin[len('https://'):] if self.origin.startswith('https://') else ''
        if not _HOST.fullmatch(host):
            raise ValueError('RELAY_ORIGIN must be a canonical https origin, like https://relay.example')
        if not self.allowed_app_ids:
            raise ValueError('ALLOWED_APP_IDS must list at least one app ID')
        if not all(_APP_ID.fullmatch(app_id) for app_id in self.allowed_app_ids):
            raise ValueError('ALLOWED_APP_IDS has an invalid app ID')

    @classmethod
    def from_env(cls, env: Mapping[str, str]) -> 'RelayConfig':
        def number(name: str, default: int) -> int:
            raw = (env.get(name) or '').strip()
            if raw and not raw.isdigit():
                raise ValueError(f'{name} must be a whole number')
            return int(raw) if raw else default

        def rate(name: str, count: int, burst: int) -> Rate:
            return Rate(number(f'RATE_{name}_PER_MINUTE', count), 60, number(f'RATE_{name}_BURST', burst))

        apps = (env.get('ALLOWED_APP_IDS') or '').split(',')
        return cls(
            origin=(env.get('RELAY_ORIGIN') or '').strip(),
            seal_keys=KeyRing(env.get('RELAY_SEAL_KEYS') or ''),
            allowed_app_ids=frozenset(a.strip() for a in apps if a.strip()),
            trusted_proxies=number('TRUSTED_PROXY_COUNT', 0),
            source_rate=rate('SOURCE', 60, 30),
            source48_rate=rate('SOURCE_48', 300, 120),
            register_rate=rate('REGISTER', 10, 5),
            register48_rate=rate('REGISTER_48', 30, 15),
        )


class _RelayFlask(Flask):
    def log_exception(self, exc_info):
        # Flask's default names the request path, which is the sealed endpoint, and the
        # exception message may quote a body or token. Frames show only code.
        logger.error('unhandled %s\n%s', exc_info[0].__name__, ''.join(traceback.format_tb(exc_info[2])))


def _error(status: int, code: str, headers: Optional[dict] = None) -> Response:
    resp = jsonify(error=code)
    resp.status_code = status
    resp.headers.update(headers or {})
    return resp


def _read_capped(limit: int) -> Optional[bytes]:
    """The whole body, or None past `limit` bytes, whatever Content-Length claims."""
    if request.content_length is not None and request.content_length > limit:
        return None
    chunks, size = [], 0
    while size <= limit:
        chunk = request.stream.read(limit + 1 - size)
        if not chunk:
            break
        chunks.append(chunk)
        size += len(chunk)
    return None if size > limit else b''.join(chunks)


def create_app(config: RelayConfig, senders: Mapping[str, Sender]) -> Flask:
    senders = dict(senders)
    if not set(senders) <= set(_TOKENS):
        raise ValueError('senders may only be keyed by fcm or apns')

    app = _RelayFlask('push_relay', static_folder=None)
    # Merging slashes answers with an HTML redirect; an extra slash is a JSON 404 instead.
    app.url_map.merge_slashes = False
    if config.trusted_proxies:
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=config.trusted_proxies, x_proto=0, x_host=0)
    source_limits = (Limiter(config.source_rate), Limiter(config.source48_rate))
    register_limits = (Limiter(config.register_rate), Limiter(config.register48_rate))

    def limited(limiter: Limiter, key: str) -> Optional[Response]:
        wait = limiter.take(key)
        if not wait:
            return None
        logger.debug('rate limited')
        return _error(429, 'rate_limited', {'Retry-After': str(wait)})

    def limited_source(limiters: tuple[Limiter, Limiter]) -> Optional[Response]:
        # A source refused on its own bucket spends nothing from its /48's.
        key, prefix = source_keys(request.remote_addr)
        blocked = limited(limiters[0], key)
        if blocked or prefix is None:
            return blocked
        return limited(limiters[1], prefix)

    def parse_registration(raw: bytes) -> Optional[Registration]:
        try:
            body = json.loads(raw)
        except (ValueError, RecursionError):
            return None
        if not isinstance(body, dict) or not all(isinstance(v, str) for v in body.values()):
            return None
        platform = body.get('platform')
        fields = {'platform', 'token', 'vapid_key', 'app_id'} | ({'env'} if platform == 'apns' else set())
        if platform not in _TOKENS or set(body) != fields:
            return None
        token, app_id, env = body['token'], body['app_id'], body.get('env')
        if not _TOKENS[platform].fullmatch(token) or app_id not in config.allowed_app_ids:
            return None
        if platform == 'apns' and env not in _APNS_ENVS:
            return None
        try:
            raw_key, _ = parse_p256_key(body['vapid_key'])
        except ValueError:
            return None
        token = token.lower() if platform == 'apns' else token
        return Registration(platform, token, app_id, env, key_fingerprint(raw_key))

    @app.before_request
    def source_rate_limit():
        if request.endpoint != 'healthz':
            return limited_source(source_limits)
        return None

    @app.get('/healthz')
    def healthz():
        return jsonify(status='ok')

    @app.post('/register')
    def register():
        blocked = limited_source(register_limits)
        if blocked:
            return blocked
        raw = _read_capped(MAX_REGISTER_BYTES)
        if raw is None:
            return _error(413, 'payload_too_large')
        device = parse_registration(raw)
        if device is None:
            logger.debug('registration rejected')
            return _error(400, 'invalid_registration')
        if device.platform not in senders:
            return _error(503, 'platform_unavailable')
        logger.info('registered a %s device', device.platform)
        endpoint_id = config.seal_keys.seal(device, config.origin)
        return jsonify(endpoint=f'{config.origin}/push/{endpoint_id}'), 201

    @app.errorhandler(HTTPException)
    @app.errorhandler(500)
    def http_error(exc: HTTPException):
        code = _HTTP_ERROR_CODES.get(exc.code) or re.sub(r'[^a-z]+', '_', exc.name.lower()).strip('_')
        headers = {k: v for k, v in exc.get_headers() if k.lower() != 'content-type'}
        return _error(exc.code, code, headers)

    return app
