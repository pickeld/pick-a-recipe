"""Platform senders for the relay: FCM HTTP v1 now, APNs later.

Settings for build_senders:

    FCM_PROJECT_ID            Firebase project ID; set together with one of the next two
    FCM_SERVICE_ACCOUNT_FILE  path to the service account JSON key
    FCM_SERVICE_ACCOUNT_JSON  the key's JSON content, for hosts that pass secrets as env
    RATE_FCM_PER_MINUTE, RATE_FCM_BURST  6000, 600; quota breaker for every FCM send

The key comes from the file or the JSON setting, never both. With no FCM
setting, FCM is off and /register answers 503 platform_unavailable for it. APNs has no sender yet, so it is always off.

The quota breaker is one bucket shared by every caller, spent after the size
check and right before the provider request, so each token it hands out is a
real send. Only verified, bound pushes reach it, and those are already bounded
per VAPID key and per device, so a caller can only drain it by having the
relay actually deliver that many messages. Its job is to keep the relay under
FCM's project quota, not to share capacity fairly.

Logs carry status codes and FCM error codes only: never tokens, IDs, bodies,
credentials or upstream messages.
"""

import hashlib
import json
import logging
import re
import threading
import time
from typing import Callable, Mapping, Optional

import httpx
import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from limits import Limiter, Rate
from relay import DeadToken, Permanent, PushOptions, Sender, Throttled, TooLarge, Transient
from security import Registration, b64url_encode

logger = logging.getLogger('push_relay')

FCM_SCOPE = 'https://www.googleapis.com/auth/firebase.messaging'
TOKEN_URL = 'https://oauth2.googleapis.com/token'
FCM_SEND_URL = 'https://fcm.googleapis.com/v1/projects/{project}/messages:send'
FCM_MAX_DATA_BYTES = 4096
TOKEN_LIFETIME_S = 3600
TOKEN_REFRESH_EARLY_S = 60
TIMEOUT = httpx.Timeout(10.0, connect=5.0)
_MAX_ACCOUNT_FILE_BYTES = 64 * 1024
_PROJECT_ID = re.compile(r'[a-z][a-z0-9-]{4,28}[a-z0-9]')
_EMAIL = re.compile(r'[^@\s]{1,128}@[A-Za-z0-9.-]{1,253}')
_ACCESS_TOKEN = re.compile(r'[\x21-\x7e]{1,4096}')
_FCM_ERROR_CODES = frozenset({
    'UNSPECIFIED_ERROR', 'INVALID_ARGUMENT', 'UNREGISTERED', 'SENDER_ID_MISMATCH',
    'QUOTA_EXCEEDED', 'UNAVAILABLE', 'INTERNAL', 'THIRD_PARTY_AUTH_ERROR',
})


class ServiceAccount:
    """A Google service account key, read and checked once at startup."""

    def __init__(self, raw: Optional[bytes], setting: str):
        # Messages name the setting, never the key's contents.
        try:
            info = json.loads(raw) if raw is not None and len(raw) <= _MAX_ACCOUNT_FILE_BYTES else None
        except (ValueError, RecursionError):
            info = None
        if not isinstance(info, dict) or info.get('type') != 'service_account':
            raise ValueError(f'{setting} is not a readable service account JSON key') from None
        email, key_id, pem = info.get('client_email'), info.get('private_key_id'), info.get('private_key')
        if not isinstance(email, str) or not _EMAIL.fullmatch(email):
            raise ValueError(f'{setting} has no valid client_email')
        try:
            key = serialization.load_pem_private_key(pem.encode(), password=None)
        except (AttributeError, ValueError, TypeError):
            key = None
        if not isinstance(key, rsa.RSAPrivateKey):
            raise ValueError(f'{setting} has no valid RSA private_key') from None
        self.email = email
        self.key_id = key_id if isinstance(key_id, str) and key_id else None
        self._key = key

    @classmethod
    def from_file(cls, path: str) -> 'ServiceAccount':
        try:
            with open(path, 'rb') as f:
                raw = f.read(_MAX_ACCOUNT_FILE_BYTES + 1)
        except OSError:
            raw = None
        return cls(raw, 'FCM_SERVICE_ACCOUNT_FILE')

    def assertion(self, now: int) -> str:
        claims = {'iss': self.email, 'scope': FCM_SCOPE, 'aud': TOKEN_URL, 'iat': now, 'exp': now + TOKEN_LIFETIME_S}
        headers = {'kid': self.key_id} if self.key_id else None
        return jwt.encode(claims, self._key, algorithm='RS256', headers=headers)


class AccessToken:
    """An OAuth2 access token for the account, refreshed TOKEN_REFRESH_EARLY_S before expiry."""

    def __init__(self, account: ServiceAccount, client: httpx.Client, clock: Callable[[], float] = time.time):
        self._account, self._client, self._clock = account, client, clock
        self._lock = threading.Lock()
        self._token: Optional[str] = None
        self._refresh_at = 0.0

    def get(self) -> str:
        # Held across the exchange, so a burst of sends at expiry makes one request.
        with self._lock:
            now = self._clock()
            if self._token is None or now >= self._refresh_at:
                self._token, lifetime = self._exchange(int(now))
                self._refresh_at = now + lifetime - TOKEN_REFRESH_EARLY_S
            return self._token

    def invalidate(self, token: str) -> None:
        """Drop `token` if it is still the cached one; a late 401 must not drop its replacement."""
        with self._lock:
            if self._token == token:
                self._token = None

    def _exchange(self, now: int) -> tuple[str, int]:
        form = {'grant_type': 'urn:ietf:params:oauth:grant-type:jwt-bearer', 'assertion': self._account.assertion(now)}
        try:
            resp = self._client.post(TOKEN_URL, data=form)
        except httpx.HTTPError as exc:
            logger.warning('fcm token exchange failed: %s', type(exc).__name__)
            raise Transient() from None
        if resp.status_code != 200:
            logger.warning('fcm token exchange failed: status %d', resp.status_code)
            raise (Transient() if resp.status_code == 429 or resp.status_code >= 500 else Permanent())
        try:
            body = resp.json()
            token, lifetime = body['access_token'], body['expires_in']
        except (ValueError, KeyError, TypeError):
            token = lifetime = None
        if not isinstance(token, str) or not _ACCESS_TOKEN.fullmatch(token) or type(lifetime) is not int:
            logger.warning('fcm token exchange failed: malformed response')
            raise Transient()
        return token, max(lifetime, TOKEN_REFRESH_EARLY_S)


def _retry_after(resp: httpx.Response) -> int:
    value = resp.headers.get('Retry-After', '').strip()
    return int(value) if value.isdigit() else 60


def _fcm_error(resp: httpx.Response) -> tuple[Optional[str], bool]:
    """The FCM error code, if known, and whether a field violation names the token."""
    try:
        error = resp.json()['error']
        details = [d for d in error.get('details', []) if isinstance(d, dict) and isinstance(d.get('@type'), str)]
        codes = [d.get('errorCode') for d in details if d['@type'].endswith('.FcmError')]
        code = next((c for c in codes + [error.get('status')] if isinstance(c, str) and c in _FCM_ERROR_CODES), None)
        violations = [
            v for d in details if d['@type'].endswith('google.rpc.BadRequest')
            for v in (d.get('fieldViolations') or []) if isinstance(v, dict)
        ]
        return code, any(v.get('field') == 'message.token' for v in violations)
    except (ValueError, KeyError, TypeError, AttributeError):
        return None, False


class FcmSender:
    def __init__(self, project_id: str, token: AccessToken, client: httpx.Client, quota: Limiter):
        self._url = FCM_SEND_URL.format(project=project_id)
        self._token, self._client, self._quota = token, client, quota

    @staticmethod
    def message(device: Registration, ciphertext: bytes, options: PushOptions) -> dict:
        data = {'p': b64url_encode(ciphertext)}
        if sum(len(k.encode()) + len(v.encode()) for k, v in data.items()) > FCM_MAX_DATA_BYTES:
            raise TooLarge()
        android = {'ttl': f'{options.ttl}s', 'priority': 'HIGH' if options.urgency == 'high' else 'NORMAL'}
        if options.topic:
            # Hashed with the device and the VAPID key: the raw Topic is the sender's, and
            # another sender bound to the same device must not replace its messages.
            material = json.dumps([device.device_fingerprint(), device.vapid_fp.hex(), options.topic])
            android['collapse_key'] = b64url_encode(hashlib.sha256(material.encode()).digest()[:16])
        return {'message': {'token': device.token, 'data': data, 'android': android}}

    @staticmethod
    def challenge_message(device: Registration, nonce: str, ttl: int) -> dict:
        # High priority so it arrives while the app waits; one per registration, which is rare.
        android = {'ttl': f'{ttl}s', 'priority': 'HIGH'}
        return {'message': {'token': device.token, 'data': {'c': nonce}, 'android': android}}

    def send(self, device: Registration, ciphertext: bytes, options: PushOptions) -> None:
        self._post(self.message(device, ciphertext, options))

    def challenge(self, device: Registration, nonce: str, ttl: int) -> None:
        self._post(self.challenge_message(device, nonce, ttl))

    def _post(self, body: dict) -> None:
        # The token first: a failed OAuth exchange sends nothing, so it spends no quota.
        access = self._token.get()
        wait = self._quota.take('fcm')
        if wait:
            logger.warning('fcm quota breaker refused a send')
            raise Throttled(wait)
        headers = {'Authorization': f'Bearer {access}'}
        try:
            resp = self._client.post(self._url, json=body, headers=headers)
        except httpx.HTTPError as exc:
            logger.warning('fcm send failed: %s', type(exc).__name__)
            raise Transient() from None
        if resp.status_code == 200:
            return
        status = resp.status_code
        code, token_field = _fcm_error(resp)
        logger.warning('fcm send failed: status %d, %s', status, code or 'no error code')
        if status == 404 and code == 'UNREGISTERED':
            raise DeadToken()
        if status == 400 and code == 'INVALID_ARGUMENT' and token_field:
            raise DeadToken()
        if status == 401:
            # Expired or revoked access token: the next send fetches a new one, so retry later.
            self._token.invalidate(access)
            raise Transient()
        if status == 429:
            raise Throttled(_retry_after(resp), upstream=True)
        if status >= 500:
            raise Transient()
        raise Permanent()


def _number(env: Mapping[str, str], name: str, default: int) -> int:
    raw = (env.get(name) or '').strip()
    if raw and not raw.isdigit():
        raise ValueError(f'{name} must be a whole number')
    return int(raw) if raw else default


def build_senders(
    env: Mapping[str, str],
    transport: Optional[httpx.BaseTransport] = None,
    clock: Callable[[], float] = time.time,
) -> dict[str, Sender]:
    """Senders for every configured platform; raises ValueError on partial or bad settings."""
    project = (env.get('FCM_PROJECT_ID') or '').strip()
    account_file = (env.get('FCM_SERVICE_ACCOUNT_FILE') or '').strip()
    account_json = (env.get('FCM_SERVICE_ACCOUNT_JSON') or '').strip()
    quota = Rate(_number(env, 'RATE_FCM_PER_MINUTE', 6000), 60, _number(env, 'RATE_FCM_BURST', 600))
    if account_file and account_json:
        raise ValueError('Set FCM_SERVICE_ACCOUNT_FILE or FCM_SERVICE_ACCOUNT_JSON, not both')
    if not project and not (account_file or account_json):
        return {}
    if not project or not (account_file or account_json):
        raise ValueError(
            'FCM_PROJECT_ID and FCM_SERVICE_ACCOUNT_FILE (or FCM_SERVICE_ACCOUNT_JSON) must be set together'
        )
    if not _PROJECT_ID.fullmatch(project):
        raise ValueError('FCM_PROJECT_ID is not a valid project ID')
    if account_json:
        account = ServiceAccount(account_json.encode(), 'FCM_SERVICE_ACCOUNT_JSON')
    else:
        account = ServiceAccount.from_file(account_file)
    # No redirects and no retries (httpx retries nothing by default): every URL is fixed.
    client = httpx.Client(transport=transport, timeout=TIMEOUT, follow_redirects=False)
    return {'fcm': FcmSender(project, AccessToken(account, client, clock), client, Limiter(quota))}
