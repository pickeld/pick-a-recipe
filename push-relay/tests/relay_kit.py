"""Shared helpers for the relay tests: keys and a wrapped app."""

import base64
import io
import json
import os

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec

from limits import Rate
from relay import RelayConfig, create_app
from security import KeyRing, b64url_encode

ORIGIN = 'https://relay.example'
APP_ID = 'com.pickarecipe.app'
FCM_TOKEN = 'dQw4w9WgXcQ:APA91bH' + 'x' * 60
APNS_TOKEN = 'ab' * 32
ROOMY = Rate(10_000, 60, 10_000)


def seal_keys(*kids: str) -> str:
    return ','.join(f'{kid}:{base64.b64encode(os.urandom(64)).decode()}' for kid in kids)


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


class FakeSender:
    def __init__(self):
        self.calls = []
        self.error = None

    def send(self, device, ciphertext, options):
        if self.error:
            raise self.error
        self.calls.append((device, ciphertext, options))


class Relay:
    def __init__(self, keys=None, platforms=('fcm', 'apns'), **overrides):
        settings = dict(
            origin=ORIGIN,
            seal_keys=KeyRing(keys or seal_keys('k1')),
            allowed_app_ids=frozenset({APP_ID}),
            source_rate=ROOMY,
            source48_rate=ROOMY,
            register_rate=ROOMY,
            register48_rate=ROOMY,
        )
        settings.update(overrides)
        self.senders = {p: FakeSender() for p in platforms}
        self.app = create_app(RelayConfig(**settings), self.senders)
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
