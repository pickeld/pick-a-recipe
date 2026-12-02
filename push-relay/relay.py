"""Blind Web Push relay core.

A device registers its platform token (FCM or APNs) and the VAPID public key
allowed to push to it; the relay seals both into an opaque endpoint ID and
keeps no database.

Settings for RelayConfig.from_env:

    RELAY_ORIGIN         required; canonical https origin on 443, e.g. https://relay.example
    RELAY_SEAL_KEYS      required; "k2:<base64>,k1:<base64>". The first key seals, all open
    ALLOWED_APP_IDS      required; comma-separated app IDs that may register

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
        apps = (env.get('ALLOWED_APP_IDS') or '').split(',')
        return cls(
            origin=(env.get('RELAY_ORIGIN') or '').strip(),
            seal_keys=KeyRing(env.get('RELAY_SEAL_KEYS') or ''),
            allowed_app_ids=frozenset(a.strip() for a in apps if a.strip()),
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

    @app.get('/healthz')
    def healthz():
        return jsonify(status='ok')

    @app.post('/register')
    def register():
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
