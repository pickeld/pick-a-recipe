"""Endpoint sealing and VAPID verification for the push relay.

The relay keeps no database. Each endpoint ID is an AES-SIV sealed record of
the device and the VAPID key allowed to push to it, so the same registration
under the same sealing key always yields the same endpoint.
"""

import base64
import binascii
import hashlib
import hmac
import json
import re
import time
from dataclasses import dataclass
from typing import Optional

import jwt
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.ciphers.aead import AESSIV

ID_VERSION = '1'
_MAX_ID_CHARS = 2048
# Longest record /register can seal: a 512-character FCM token and a 128-character app ID make 683 bytes.
_SEALED_PLAINTEXT = 700
_MAX_EXP_AHEAD_S = 24 * 60 * 60
_SKEW_S = 60
_KID = re.compile(r'[A-Za-z0-9]{1,16}')
_B64URL = re.compile(r'[A-Za-z0-9_-]*={0,2}')
_JWT = re.compile(r'[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]*')


class InvalidVapid(Exception):
    """The VAPID credentials are well formed but do not verify."""


def b64url_decode(text: str) -> bytes:
    if not isinstance(text, str) or not _B64URL.fullmatch(text):
        raise ValueError('not base64url')
    text = text.rstrip('=')
    try:
        return base64.urlsafe_b64decode(text + '=' * (-len(text) % 4))
    except (binascii.Error, ValueError) as exc:
        raise ValueError('not base64url') from exc


def b64url_encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b'=').decode('ascii')


def parse_p256_key(text: str) -> tuple[bytes, ec.EllipticCurvePublicKey]:
    """Decode a base64url uncompressed P-256 point, checking it is on the curve."""
    raw = b64url_decode(text)
    if len(raw) != 65 or raw[0] != 0x04:
        raise ValueError('not an uncompressed P-256 point')
    return raw, ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), raw)


def key_fingerprint(raw_key: bytes) -> bytes:
    return hashlib.sha256(raw_key).digest()[:16]


@dataclass(frozen=True)
class Registration:
    platform: str
    token: str
    app_id: str
    env: Optional[str]
    vapid_fp: bytes

    def device_fingerprint(self) -> str:
        """Stable per-device key that survives sealing-key rotation."""
        material = json.dumps([self.platform, self.token, self.app_id, self.env])
        return hashlib.sha256(material.encode()).hexdigest()


def _aad(kid: str, origin: str) -> list[bytes]:
    return [b'par-relay', ID_VERSION.encode(), kid.encode(), origin.encode()]


class KeyRing:
    """`kid:<base64 key>` pairs; the first seals, every key opens."""

    def __init__(self, spec: str):
        self._keys: dict[str, AESSIV] = {}
        self.primary = ''
        for entry in (spec or '').split(','):
            kid, sep, encoded = entry.strip().partition(':')
            if not sep or not _KID.fullmatch(kid) or kid in self._keys:
                raise ValueError('RELAY_SEAL_KEYS needs unique kid:<base64> entries')
            try:
                key = b64url_decode(encoded.strip().replace('+', '-').replace('/', '_'))
            except ValueError:
                key = b''
            if len(key) not in (32, 48, 64):
                raise ValueError('RELAY_SEAL_KEYS keys must be 32, 48 or 64 bytes')
            self._keys[kid] = AESSIV(key)
            self.primary = self.primary or kid

    def seal(self, reg: Registration, origin: str) -> str:
        record = [reg.platform, reg.token, reg.app_id, reg.env, b64url_encode(reg.vapid_fp)]
        # Padded to one size so the ID length does not reveal the token length.
        plaintext = json.dumps(record, separators=(',', ':')).encode().ljust(_SEALED_PLAINTEXT, b' ')
        sealed = self._keys[self.primary].encrypt(plaintext, _aad(self.primary, origin))
        return f'{ID_VERSION}{self.primary}.{b64url_encode(sealed)}'

    def open(self, endpoint_id: str, origin: str) -> Optional[Registration]:
        """The sealed registration, or None for anything forged, unknown or non-canonical."""
        if len(endpoint_id) > _MAX_ID_CHARS or not endpoint_id.startswith(ID_VERSION):
            return None
        kid, sep, body = endpoint_id[len(ID_VERSION):].partition('.')
        aead = self._keys.get(kid)
        if not sep or aead is None:
            return None
        try:
            sealed = b64url_decode(body)
            # One registration, one endpoint: padded or alternate spellings of the same bytes do not open.
            if b64url_encode(sealed) != body:
                return None
            record = json.loads(aead.decrypt(sealed, _aad(kid, origin)))
            platform, token, app_id, env, fp = record
            reg = Registration(platform, token, app_id, env, b64url_decode(fp))
        except (ValueError, InvalidTag, TypeError):
            return None
        if not all(isinstance(v, str) for v in (platform, token, app_id)) or not (
            env is None or isinstance(env, str)
        ):
            return None
        return reg if len(reg.vapid_fp) == 16 else None


@dataclass(frozen=True)
class VapidCredentials:
    token: str
    raw_key: bytes
    public_key: ec.EllipticCurvePublicKey


def parse_vapid_header(value: str) -> Optional[VapidCredentials]:
    """`vapid t=<jwt>,k=<key>`, or None when it is absent, another scheme or malformed."""
    scheme, _, params = (value or '').strip().partition(' ')
    if scheme.lower() != 'vapid':
        return None
    fields = {}
    for part in params.split(','):
        name, sep, val = part.strip().partition('=')
        name = name.strip().lower()
        if not sep or name in fields:
            return None
        fields[name] = val.strip()
    if set(fields) != {'t', 'k'} or not _JWT.fullmatch(fields['t']):
        return None
    try:
        raw, public_key = parse_p256_key(fields['k'])
    except ValueError:
        return None
    return VapidCredentials(fields['t'], raw, public_key)


def verify_vapid(credentials: VapidCredentials, audience: str) -> None:
    """Verify an RFC 8292 JWT for `audience` with ES256 only; raise InvalidVapid."""
    try:
        claims = jwt.decode(
            credentials.token,
            credentials.public_key,
            algorithms=['ES256'],
            audience=audience,
            leeway=_SKEW_S,
            options={'require': ['aud', 'exp'], 'strict_aud': True},
        )
    except (ValueError, jwt.PyJWTError) as exc:
        raise InvalidVapid() from exc
    exp = claims['exp']
    if type(exp) is not int or exp > time.time() + _MAX_EXP_AHEAD_S + _SKEW_S:
        raise InvalidVapid()
    sub = claims.get('sub')
    if sub is not None and not (
        isinstance(sub, str) and sub.startswith(('mailto:', 'https://')) and len(sub) <= 256
    ):
        raise InvalidVapid()


def same_key(raw_key: bytes, fingerprint: bytes) -> bool:
    return hmac.compare_digest(key_fingerprint(raw_key), fingerprint)
