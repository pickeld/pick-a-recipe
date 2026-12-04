"""Device-token ownership proof for /register.

The relay sends a one-time nonce to the provider token in a silent data
message, and only the app instance that owns the token receives it. Posting
the nonce back with the registration proves the caller controls that token.

A nonce is stateless: version, expiry, 16 random bytes and an HMAC over
those and the registration it was issued for (the device and the VAPID key).
It opens only for that registration, until it expires, and once. The HMAC key
is random per process and spent nonces are kept in memory until they expire,
so a restart invalidates every outstanding nonce: the app asks for a new one.
"""

import hashlib
import hmac
import secrets
import struct
import threading
import time
from collections import OrderedDict
from typing import Callable, Optional

from security import Registration, b64url_decode, b64url_encode

PROOF_VERSION = 1
PROOF_TTL_S = 300
_RANDOM = 16
_MAC = 16
_LENGTH = 1 + 4 + _RANDOM + _MAC
_MAX_SPENT = 10_000

VALID, INVALID, EXPIRED = 'valid', 'invalid_proof', 'proof_expired'


class Proofs:
    def __init__(self, ttl_s: int = PROOF_TTL_S, clock: Callable[[], float] = time.time,
                 key: Optional[bytes] = None, max_spent: int = _MAX_SPENT):
        self._key = key or secrets.token_bytes(32)
        self._ttl, self._clock, self._max_spent = ttl_s, clock, max_spent
        self._lock = threading.Lock()
        self._spent: OrderedDict[bytes, int] = OrderedDict()

    def _mac(self, head: bytes, device: Registration) -> bytes:
        bound = device.device_fingerprint().encode() + b'|' + device.vapid_fp
        return hmac.new(self._key, b'par-relay-proof|' + head + b'|' + bound, hashlib.sha256).digest()[:_MAC]

    def issue(self, device: Registration) -> str:
        head = struct.pack('>BI', PROOF_VERSION, int(self._clock()) + self._ttl) + secrets.token_bytes(_RANDOM)
        return b64url_encode(head + self._mac(head, device))

    def check(self, proof: str, device: Registration) -> str:
        """VALID once per nonce, else INVALID (forged, for another registration, reused) or EXPIRED."""
        try:
            raw = b64url_decode(proof)
        except ValueError:
            return INVALID
        if len(raw) != _LENGTH or b64url_encode(raw) != proof or raw[0] != PROOF_VERSION:
            return INVALID
        head, mac = raw[:-_MAC], raw[-_MAC:]
        if not hmac.compare_digest(mac, self._mac(head, device)):
            return INVALID
        expires = struct.unpack('>I', head[1:5])[0]
        now = int(self._clock())
        if now >= expires:
            return EXPIRED
        nonce = head[5:]
        with self._lock:
            # Roughly in expiry order. One left past its expiry is harmless: expired nonces fail above.
            while self._spent and next(iter(self._spent.values())) <= now:
                self._spent.popitem(last=False)
            if nonce in self._spent:
                return INVALID
            self._spent[nonce] = expires
            while len(self._spent) > self._max_spent:
                # Only past _MAX_SPENT proofs within one TTL. The dropped nonce could then be
                # used again, which re-registers the same device and key: the same endpoint.
                self._spent.popitem(last=False)
        return VALID
