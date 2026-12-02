"""Endpoint sealing for the push relay.

The relay keeps no database. Each endpoint ID is an AES-SIV sealed record of
the device and the VAPID key allowed to push to it, so the same registration
under the same sealing key always yields the same endpoint.
"""

import base64
import binascii
import hashlib
import json
import re
from dataclasses import dataclass
from typing import Optional

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.ciphers.aead import AESSIV

ID_VERSION = '1'
_MAX_ID_CHARS = 2048
_KID = re.compile(r'[A-Za-z0-9]{1,16}')
_B64URL = re.compile(r'[A-Za-z0-9_-]*={0,2}')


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
        plaintext = json.dumps(record, separators=(',', ':')).encode()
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
