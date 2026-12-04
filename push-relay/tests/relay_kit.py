"""Shared helpers for the relay tests: keys, bodies and a wrapped app."""

import base64
import io
import json
import os
import time

import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec

from limits import Rate
from relay import RelayConfig, create_app
from security import KeyRing, b64url_encode

ORIGIN = 'https://relay.example'
APP_ID = 'com.pickel.pickarecipe'
FCM_TOKEN = 'dQw4w9WgXcQ:APA91bH' + 'x' * 60
APNS_TOKEN = 'ab' * 32
ROOMY = Rate(10_000, 60, 10_000)


def seal_keys(*kids: str) -> str:
    return ','.join(f'{kid}:{base64.b64encode(os.urandom(64)).decode()}' for kid in kids)


def ece_body(size: int = 150, idlen: int = 65, record_size: int = 4096, keyid_lead: int = 0x04) -> bytes:
    """Random bytes with a valid aes128gcm header shape."""
    header = os.urandom(16) + record_size.to_bytes(4, 'big') + bytes([idlen, keyid_lead]) + os.urandom(64)
    return header + os.urandom(size - len(header))


class ShortReads(io.RawIOBase):
    """A wsgi.input that never returns more than `chunk` bytes per read."""

    def __init__(self, data: bytes, chunk: int = 120):
        self._data, self._chunk = data, chunk

    def readable(self):
        return True

    def readinto(self, buf):
        n = min(len(buf), self._chunk, len(self._data))
        buf[:n], self._data = self._data[:n], self._data[n:]
        return n


def post_in_chunks(client, path, body: bytes, chunked=False, **kwargs):
    """POST `body` through ShortReads, with a Content-Length or as a terminated stream."""
    environ = {'wsgi.input': ShortReads(body), 'CONTENT_LENGTH': '' if chunked else str(len(body))}
    if chunked:
        environ['wsgi.input_terminated'] = True
    return client.post(path, environ_overrides=environ, **kwargs)


class VapidKey:
    def __init__(self):
        self.private = ec.generate_private_key(ec.SECP256R1())
        self.raw = self.private.public_key().public_bytes(
            serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint
        )
        self.b64 = b64url_encode(self.raw)

    def jwt(self, alg='ES256', key=None, **claims) -> str:
        claims = {'aud': ORIGIN, 'exp': int(time.time()) + 3600, 'sub': 'mailto:ops@example.com', **claims}
        claims = {k: v for k, v in claims.items() if v is not None}
        return jwt.encode(claims, self.private if key is None else key, algorithm=alg)

    def auth(self, **kwargs) -> str:
        return f'vapid t={self.jwt(**kwargs)},k={self.b64}'


class FakeSender:
    def __init__(self):
        self.calls = []
        self.challenges = []
        self.error = None

    def send(self, device, ciphertext, options):
        if self.error:
            raise self.error
        self.calls.append((device, ciphertext, options))

    def challenge(self, device, nonce, ttl):
        if self.error:
            raise self.error
        self.challenges.append((device, nonce, ttl))


class Relay:
    def __init__(self, keys=None, platforms=('fcm', 'apns'), senders=None, clock=time.time, **overrides):
        settings = dict(
            origin=ORIGIN,
            seal_keys=KeyRing(keys or seal_keys('k1')),
            allowed_app_ids=frozenset({APP_ID}),
            source_rate=ROOMY,
            source48_rate=ROOMY,
            register_rate=ROOMY,
            register48_rate=ROOMY,
            device_rate=ROOMY,
            vapid_rate=ROOMY,
            challenge_rate=ROOMY,
            device_day_rate=ROOMY,
            vapid_day_rate=ROOMY,
            global_day_rate=ROOMY,
        )
        settings.update(overrides)
        self.senders = {p: FakeSender() for p in platforms} if senders is None else senders
        self.app = create_app(RelayConfig(**settings), self.senders, clock=clock)
        self.client = self.app.test_client()

    def registration(self, vapid, platform='fcm', **fields) -> bytes:
        body = {'platform': platform, 'token': FCM_TOKEN if platform == 'fcm' else APNS_TOKEN,
                'vapid_key': vapid.b64, 'app_id': APP_ID}
        if platform == 'apns':
            body['env'] = 'production'
        body.update(fields)
        return json.dumps({k: v for k, v in body.items() if v is not None}).encode()

    def register(self, vapid, platform='fcm', ip='127.0.0.1', **fields):
        return self.client.post(
            '/register', data=self.registration(vapid, platform, **fields),
            content_type='application/json', environ_base={'REMOTE_ADDR': ip},
        )

    def challenge(self, vapid, platform='fcm', ip='127.0.0.1', **fields):
        return self.client.post(
            '/register/challenge', data=self.registration(vapid, platform, **fields),
            content_type='application/json', environ_base={'REMOTE_ADDR': ip},
        )

    def nonce(self, vapid, **fields) -> str:
        """The nonce a challenge for this registration delivered to the device."""
        resp = self.challenge(vapid, **fields)
        assert resp.status_code == 202, resp.get_json()
        return self.senders['fcm'].challenges[-1][1]

    def path(self, vapid, **fields) -> str:
        resp = self.register(vapid, **fields)
        assert resp.status_code == 201, resp.get_json()
        return resp.get_json()['endpoint'][len(ORIGIN):]

    @staticmethod
    def push_headers(vapid=None, auth=None, **headers) -> dict:
        base = {'Content-Encoding': 'aes128gcm', 'TTL': '60'}
        if vapid is not None or auth is not None:
            base['Authorization'] = auth if auth is not None else vapid.auth()
        base.update(headers)
        return {k: v for k, v in base.items() if v is not None}

    def push(self, path, vapid=None, body=None, auth=None, ip='127.0.0.1', **headers):
        return self.client.post(
            path, data=ece_body() if body is None else body, headers=self.push_headers(vapid, auth, **headers),
            environ_base={'REMOTE_ADDR': ip},
        )
