"""Blind Web Push relay core.

A device registers its platform token (FCM or APNs) and the VAPID public key
allowed to push to it; the relay seals both into an opaque endpoint ID and
keeps no database. A Web Push sender (pywebpush on the main server) posts an
aes128gcm record to that endpoint; the relay checks the record's shape and
the sender's VAPID signature, then hands the ciphertext unread to a platform
sender. It never holds a decryption key.

Settings for RelayConfig.from_env:

    RELAY_ORIGIN         required; canonical https origin on 443, e.g. https://relay.example
    RELAY_SEAL_KEYS      required; "k2:<base64>,k1:<base64>". The first key seals, all open
    ALLOWED_APP_IDS      required; comma-separated app IDs that may register
    TRUSTED_PROXY_COUNT  proxies whose X-Forwarded-For entry is trusted (default 0)
    TRUSTED_PROXY_IPS    comma-separated IPs or CIDRs of the proxy that connects to the relay;
                         set together with TRUSTED_PROXY_COUNT. From any other peer,
                         X-Forwarded-For is ignored and the peer is the source
    RATE_SOURCE_PER_MINUTE, RATE_SOURCE_BURST                    60, 30 per source, every route
    RATE_SOURCE_48_PER_MINUTE, RATE_SOURCE_48_BURST              300, 120 per IPv6 /48, every route
    RATE_REGISTER_PER_MINUTE, RATE_REGISTER_BURST                10, 5 per source on /register
    RATE_REGISTER_48_PER_MINUTE, RATE_REGISTER_48_BURST          30, 15 per IPv6 /48 on /register
    RATE_PUSH_DEVICE_PER_MINUTE, RATE_PUSH_DEVICE_BURST          30, 10 per device
    RATE_PUSH_VAPID_PER_HOUR, RATE_PUSH_VAPID_BURST              1000, 30 per VAPID key
    RATE_PUSH_DEVICE_PER_DAY     500 per device in any 24 hours (no separate burst)
    RATE_PUSH_VAPID_PER_DAY      10000 per VAPID key in any 24 hours
    RATE_PUSH_GLOBAL_PER_DAY     200000 delivered sends for the whole relay in any 24 hours
    RATE_CHALLENGE_DEVICE_PER_HOUR, RATE_CHALLENGE_DEVICE_BURST  6, 3 challenges per device
    REQUIRE_TOKEN_PROOF  "on" refuses /register without a proof from /register/challenge
                         (default "off": a proof is checked only when one is sent)

A source is an IPv4 address or an IPv6 /64; IPv4-mapped and NAT64 addresses
count as the IPv4 address they carry. Most buckets belong to one caller.
Registration is stateless. /push spends its VAPID-key and device buckets only
for verified, bound pushes. Three budgets are shared. The challenge bucket is
per device, so anyone who knows a token can spend it and delay that device's
next registration, but never its issued endpoints. The global daily cap counts
only sends the provider accepted, so pushes to made-up tokens cannot drain it;
the FCM breaker (providers.py) is reached only past every per-caller check.
When a provider answers 429 for a device, the relay holds that device, and
only that one, until the provider's Retry-After.

Logs carry outcome codes only: never tokens, endpoint paths, JWTs or bodies.
"""

import ipaddress
import json
import logging
import math
import re
import secrets
import time
import traceback
from dataclasses import dataclass
from typing import Callable, Mapping, Optional, Protocol

from flask import Flask, Response, jsonify, request
from werkzeug.exceptions import HTTPException
from werkzeug.middleware.proxy_fix import ProxyFix

from limits import Holds, Limiter, Rate, source_keys
from proof import PROOF_TTL_S, VALID, Proofs
from security import (
    InvalidVapid,
    KeyRing,
    Registration,
    key_fingerprint,
    parse_p256_key,
    parse_vapid_header,
    same_key,
    verify_vapid,
)

logger = logging.getLogger('push_relay')

MAX_REGISTER_BYTES = 1024
MAX_PUSH_BYTES = 4096
MAX_TTL_S = 28 * 24 * 60 * 60
MAX_RETRY_AFTER_S = 60 * 60
# RFC 8291 aes128gcm header: salt (16), rs (4), idlen (1), keyid (65).
_ECE_HEADER = 86
_ECE_TAG = 16
_URGENCIES = frozenset({'very-low', 'low', 'normal', 'high'})
_TOPIC = re.compile(r'[A-Za-z0-9_-]{1,32}')
_TTL = re.compile(r'[0-9]{1,10}')
_APP_ID = re.compile(r'[A-Za-z0-9][A-Za-z0-9._-]{0,127}')
_TOKENS = {
    'fcm': re.compile(r'[A-Za-z0-9_:-]{32,512}'),
    'apns': re.compile(r'(?:[0-9A-Fa-f]{2}){32,100}'),
}
_APNS_ENVS = frozenset({'production', 'sandbox'})
_HOST = re.compile(r'(?=.{1,253}$)[a-z0-9](?:[a-z0-9-]*[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]*[a-z0-9])?)*')
_HTTP_ERROR_CODES = {413: 'payload_too_large'}
_SWITCH = {'on': True, 'true': True, '1': True, 'off': False, 'false': False, '0': False, '': False}
_PROOF = re.compile(r'[A-Za-z0-9_-]{1,128}')


@dataclass(frozen=True)
class PushOptions:
    ttl: int
    urgency: str = 'normal'
    topic: Optional[str] = None


class DeliveryError(Exception):
    """A provider refused or failed a send. Messages must not carry upstream text."""

    status = 503
    code = 'provider_unavailable'


class DeadToken(DeliveryError):
    status, code = 410, 'endpoint_gone'


class Throttled(DeliveryError):
    """`upstream`: the provider itself refused, not the relay's own breaker."""

    status, code = 429, 'rate_limited'

    def __init__(self, retry_after: int = 60, upstream: bool = False):
        super().__init__()
        self.retry_after, self.upstream = retry_after, upstream


class Transient(DeliveryError):
    pass


class Permanent(DeliveryError):
    status, code = 502, 'provider_rejected'


class TooLarge(DeliveryError):
    status, code = 413, 'payload_too_large'


class Sender(Protocol):
    def send(self, device: Registration, ciphertext: bytes, options: PushOptions) -> None: ...

    def challenge(self, device: Registration, nonce: str, ttl: int) -> None: ...


@dataclass(frozen=True)
class RelayConfig:
    origin: str
    seal_keys: KeyRing
    allowed_app_ids: frozenset
    trusted_proxies: int = 0
    trusted_proxy_ips: tuple = ()
    source_rate: Rate = Rate(60, 60, 30)
    source48_rate: Rate = Rate(300, 60, 120)
    register_rate: Rate = Rate(10, 60, 5)
    register48_rate: Rate = Rate(30, 60, 15)
    device_rate: Rate = Rate(30, 60, 10)
    vapid_rate: Rate = Rate(1000, 3600, 30)
    device_day_rate: Rate = Rate(500, 86400, 500)
    vapid_day_rate: Rate = Rate(10_000, 86400, 10_000)
    global_day_rate: Rate = Rate(200_000, 86400, 200_000)
    challenge_rate: Rate = Rate(6, 3600, 3)
    require_token_proof: bool = False

    def __post_init__(self):
        host = self.origin[len('https://'):] if self.origin.startswith('https://') else ''
        if not _HOST.fullmatch(host):
            raise ValueError('RELAY_ORIGIN must be a canonical https origin, like https://relay.example')
        if not self.allowed_app_ids:
            raise ValueError('ALLOWED_APP_IDS must list at least one app ID')
        if not all(_APP_ID.fullmatch(app_id) for app_id in self.allowed_app_ids):
            raise ValueError('ALLOWED_APP_IDS has an invalid app ID')
        if bool(self.trusted_proxies) != bool(self.trusted_proxy_ips):
            raise ValueError('TRUSTED_PROXY_COUNT and TRUSTED_PROXY_IPS must be set together')

    @classmethod
    def from_env(cls, env: Mapping[str, str]) -> 'RelayConfig':
        def number(name: str, default: int) -> int:
            raw = (env.get(name) or '').strip()
            if raw and not raw.isdigit():
                raise ValueError(f'{name} must be a whole number')
            return int(raw) if raw else default

        def rate(name: str, count: int, burst: int, unit: str = 'MINUTE', period_s: int = 60) -> Rate:
            return Rate(number(f'RATE_{name}_PER_{unit}', count), period_s, number(f'RATE_{name}_BURST', burst))

        def daily(name: str, count: int) -> Rate:
            per_day = number(f'RATE_{name}_PER_DAY', count)
            return Rate(per_day, 86400, per_day)

        proof = (env.get('REQUIRE_TOKEN_PROOF') or 'off').strip().lower()
        if proof not in _SWITCH:
            raise ValueError('REQUIRE_TOKEN_PROOF must be on or off')
        apps = (env.get('ALLOWED_APP_IDS') or '').split(',')
        return cls(
            origin=(env.get('RELAY_ORIGIN') or '').strip(),
            seal_keys=KeyRing(env.get('RELAY_SEAL_KEYS') or ''),
            allowed_app_ids=frozenset(a.strip() for a in apps if a.strip()),
            trusted_proxies=number('TRUSTED_PROXY_COUNT', 0),
            trusted_proxy_ips=_proxy_networks(env.get('TRUSTED_PROXY_IPS') or ''),
            source_rate=rate('SOURCE', 60, 30),
            source48_rate=rate('SOURCE_48', 300, 120),
            register_rate=rate('REGISTER', 10, 5),
            register48_rate=rate('REGISTER_48', 30, 15),
            device_rate=rate('PUSH_DEVICE', 30, 10),
            vapid_rate=rate('PUSH_VAPID', 1000, 30, 'HOUR', 3600),
            device_day_rate=daily('PUSH_DEVICE', 500),
            vapid_day_rate=daily('PUSH_VAPID', 10_000),
            global_day_rate=daily('PUSH_GLOBAL', 200_000),
            challenge_rate=rate('CHALLENGE_DEVICE', 6, 3, 'HOUR', 3600),
            require_token_proof=_SWITCH[proof],
        )


def _proxy_networks(raw: str) -> tuple:
    networks = []
    for entry in raw.split(','):
        if entry.strip():
            try:
                networks.append(ipaddress.ip_network(entry.strip(), strict=False))
            except ValueError:
                raise ValueError('TRUSTED_PROXY_IPS must list IP addresses or CIDR ranges') from None
    return tuple(networks)


class _TrustedProxies:
    """X-Forwarded-For through ProxyFix, but only on requests whose direct peer is a listed proxy."""

    def __init__(self, app, count: int, networks: tuple):
        self._app, self._networks = app, networks
        self._fixed = ProxyFix(app, x_for=count, x_proto=0, x_host=0)

    def _trusted(self, peer: Optional[str]) -> bool:
        try:
            ip = ipaddress.ip_address(peer or '')
        except ValueError:
            return False
        if ip.version == 6 and ip.ipv4_mapped:
            ip = ip.ipv4_mapped
        return any(ip in network for network in self._networks)

    def __call__(self, environ, start_response):
        app = self._fixed if self._trusted(environ.get('REMOTE_ADDR')) else self._app
        return app(environ, start_response)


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


def _ece_shape_ok(body: bytes) -> bool:
    if len(body) <= _ECE_HEADER + _ECE_TAG:
        return False
    record_size = int.from_bytes(body[16:20], 'big')
    single_record = 18 <= record_size and len(body) - _ECE_HEADER <= record_size
    return single_record and body[20] == 65 and body[21] == 0x04


def _push_options() -> Optional[PushOptions]:
    # WSGI servers join repeated headers with ", ", which the patterns below reject.
    ttl = request.headers.getlist('TTL')
    urgency = request.headers.getlist('Urgency')
    topic = request.headers.getlist('Topic')
    if len(ttl) != 1 or len(urgency) > 1 or len(topic) > 1:
        return None
    if not _TTL.fullmatch(ttl[0].strip()):
        return None
    urgency_value = urgency[0].strip() if urgency else 'normal'
    topic_value = topic[0].strip() if topic else None
    if urgency_value not in _URGENCIES or (topic and not _TOPIC.fullmatch(topic_value)):
        return None
    return PushOptions(min(int(ttl[0]), MAX_TTL_S), urgency_value, topic_value)


def _retry_after(value) -> str:
    """A sender's retry hint as whole seconds in [1, MAX_RETRY_AFTER_S]."""
    try:
        seconds = math.ceil(float(value))
    except (TypeError, ValueError, OverflowError):
        seconds = 60
    return str(min(max(seconds, 1), MAX_RETRY_AFTER_S))


def create_app(config: RelayConfig, senders: Mapping[str, Sender], clock: Callable[[], float] = time.time) -> Flask:
    senders = dict(senders)
    if not set(senders) <= set(_TOKENS):
        raise ValueError('senders may only be keyed by fcm or apns')

    app = _RelayFlask('push_relay', static_folder=None)
    # Merging slashes answers with an HTML redirect; an extra slash is a JSON 404 instead.
    app.url_map.merge_slashes = False
    if config.trusted_proxies:
        app.wsgi_app = _TrustedProxies(app.wsgi_app, config.trusted_proxies, config.trusted_proxy_ips)
    source_limits = (Limiter(config.source_rate), Limiter(config.source48_rate))
    register_limits = (Limiter(config.register_rate), Limiter(config.register48_rate))
    device_limit = Limiter(config.device_rate)
    vapid_limit = Limiter(config.vapid_rate)
    device_day_limit = Limiter(config.device_day_rate)
    vapid_day_limit = Limiter(config.vapid_day_rate)
    global_day_limit = Limiter(config.global_day_rate, max_keys=1)
    challenge_limit = Limiter(config.challenge_rate)
    held = Holds(clock=clock)
    proofs = Proofs(clock=clock)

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

    def parse_registration(raw: bytes, proof_allowed: bool) -> Optional[tuple[Registration, Optional[str]]]:
        try:
            body = json.loads(raw)
        except (ValueError, RecursionError):
            return None
        if not isinstance(body, dict) or not all(isinstance(v, str) for v in body.values()):
            return None
        proof = body.pop('proof', None) if proof_allowed else None
        if proof is not None and not _PROOF.fullmatch(proof):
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
        return Registration(platform, token, app_id, env, key_fingerprint(raw_key)), proof

    def read_registration(proof_allowed: bool):
        """(registration, proof) from the body, or an error response."""
        blocked = limited_source(register_limits)
        if blocked:
            return blocked
        raw = _read_capped(MAX_REGISTER_BYTES)
        if raw is None:
            return _error(413, 'payload_too_large')
        parsed = parse_registration(raw, proof_allowed)
        if parsed is None:
            logger.debug('registration rejected')
            return _error(400, 'invalid_registration')
        if parsed[0].platform not in senders:
            return _error(503, 'platform_unavailable')
        return parsed

    def on_hold(device: Registration) -> Optional[Response]:
        wait = held.wait(device.device_fingerprint())
        if not wait:
            return None
        logger.debug('device on provider hold')
        return _error(429, 'rate_limited', {'Retry-After': str(wait)})

    def delivery_error(device: Registration, exc: DeliveryError, dead_code: str = '') -> Response:
        platform = device.platform
        logger.warning('%s delivery failed: %s', platform, exc.code)
        if isinstance(exc, Throttled) and exc.upstream:
            held.hold(device.device_fingerprint(), int(_retry_after(exc.retry_after)))
        retry = {'Retry-After': _retry_after(exc.retry_after)} if isinstance(exc, Throttled) else None
        return _error(exc.status, dead_code if dead_code and isinstance(exc, DeadToken) else exc.code, retry)

    @app.before_request
    def source_rate_limit():
        if request.endpoint != 'healthz':
            return limited_source(source_limits)
        return None

    @app.get('/healthz')
    def healthz():
        return jsonify(status='ok')

    @app.post('/register/challenge')
    def challenge():
        parsed = read_registration(proof_allowed=False)
        if isinstance(parsed, Response):
            return parsed
        device = parsed[0]
        # Per device, not per caller: whoever knows a token can make the relay message it.
        blocked = on_hold(device) or limited(challenge_limit, device.device_fingerprint())
        if blocked:
            return blocked
        try:
            senders[device.platform].challenge(device, proofs.issue(device), PROOF_TTL_S)
        except DeliveryError as exc:
            return delivery_error(device, exc, 'token_unregistered')
        except Exception as exc:
            logger.error('%s sender raised %s', device.platform, type(exc).__name__)
            return _error(503, 'provider_unavailable')
        logger.info('sent a %s registration challenge', device.platform)
        return jsonify(expires_in=PROOF_TTL_S), 202

    @app.post('/register')
    def register():
        parsed = read_registration(proof_allowed=True)
        if isinstance(parsed, Response):
            return parsed
        device, proof = parsed
        if proof is not None:
            outcome = proofs.check(proof, device)
            if outcome != VALID:
                logger.debug('registration rejected: %s', outcome)
                return _error(403, outcome)
        elif config.require_token_proof:
            return _error(403, 'proof_required')
        logger.info('registered a %s device', device.platform)
        endpoint_id = config.seal_keys.seal(device, config.origin)
        return jsonify(endpoint=f'{config.origin}/push/{endpoint_id}'), 201

    @app.post('/push/<endpoint_id>')
    def push(endpoint_id: str):
        body = _read_capped(MAX_PUSH_BYTES)
        if body is None:
            return _error(413, 'payload_too_large')
        device = config.seal_keys.open(endpoint_id, config.origin)
        if device is None:
            return _error(404, 'unknown_endpoint')
        if device.app_id not in config.allowed_app_ids:
            # Not 404 or 410: senders delete subscriptions on those, and the list can be edited back.
            return _error(403, 'app_not_allowed')
        encodings = request.headers.getlist('Content-Encoding')
        if len(encodings) != 1 or encodings[0].strip().lower() != 'aes128gcm':
            return _error(415, 'unsupported_encoding')
        options = _push_options()
        if options is None or not _ece_shape_ok(body):
            return _error(400, 'invalid_push')
        credentials = parse_vapid_header(request.headers.get('Authorization', ''))
        if credentials is None:
            return _error(401, 'vapid_required', {'WWW-Authenticate': 'vapid'})
        try:
            verify_vapid(credentials, audience=config.origin)
        except InvalidVapid:
            logger.debug('push rejected: invalid_vapid')
            return _error(403, 'invalid_vapid')
        if not same_key(credentials.raw_key, device.vapid_fp):
            logger.debug('push rejected: vapid_key_mismatch')
            return _error(403, 'vapid_key_mismatch')
        sender = senders.get(device.platform)
        if sender is None:
            return _error(503, 'platform_unavailable')
        # Only verified, bound pushes get here. A sender at its key limit spends
        # nothing from the device's buckets. The provider-quota breaker is in the
        # sender, right before its request, so every token it spends is a real send;
        # the global daily cap is reserved here and given back if the send fails, so
        # it counts only accepted sends and concurrent sends cannot overshoot it.
        vapid_fp, device_fp = key_fingerprint(credentials.raw_key).hex(), device.device_fingerprint()
        blocked = (
            on_hold(device)
            or limited(vapid_limit, vapid_fp)
            or limited(vapid_day_limit, vapid_fp)
            or limited(device_limit, device_fp)
            or limited(device_day_limit, device_fp)
        )
        if blocked:
            return blocked
        wait = global_day_limit.take('all')
        if wait:
            logger.warning('global daily push cap reached')
            return _error(429, 'rate_limited', {'Retry-After': _retry_after(wait)})
        try:
            sender.send(device, body, options)
        except DeliveryError as exc:
            global_day_limit.refund('all')
            return delivery_error(device, exc)
        except Exception as exc:
            global_day_limit.refund('all')
            logger.error('%s sender raised %s', device.platform, type(exc).__name__)
            return _error(503, 'provider_unavailable')
        resp = Response(status=201)
        resp.headers['Location'] = f'/m/{secrets.token_urlsafe(16)}'
        resp.headers['TTL'] = str(options.ttl)
        return resp

    @app.errorhandler(HTTPException)
    @app.errorhandler(500)
    def http_error(exc: HTTPException):
        code = _HTTP_ERROR_CODES.get(exc.code) or re.sub(r'[^a-z]+', '_', exc.name.lower()).strip('_')
        headers = {k: v for k, v in exc.get_headers() if k.lower() != 'content-type'}
        return _error(exc.code, code, headers)

    return app
