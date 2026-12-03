"""The relay accepts what the main server's real Web Push sender produces."""

import json
import os
from urllib.parse import urlsplit

import http_ece
import pytest
import requests
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from pywebpush import WebPushException, webpush
from requests.structures import CaseInsensitiveDict

from relay_kit import ORIGIN, VapidKey
from security import b64url_encode


class FlaskAdapter(requests.adapters.BaseAdapter):
    """A requests transport that forwards to a Flask test client, no network."""

    def __init__(self, client):
        super().__init__()
        self.client = client

    def send(self, request, **kwargs):
        resp = self.client.open(
            urlsplit(request.url).path, method=request.method, headers=dict(request.headers), data=request.body
        )
        out = requests.Response()
        out.status_code, out.reason = resp.status_code, resp.status
        out.headers = CaseInsensitiveDict(resp.headers)
        out._content, out.url, out.request = resp.data, request.url, request
        return out

    def close(self):
        pass


@pytest.fixture
def session(relay):
    s = requests.Session()
    s.mount(ORIGIN, FlaskAdapter(relay.client))
    return s


def _send(relay, session, vapid, signer):
    receiver = ec.generate_private_key(ec.SECP256R1())
    p256dh = receiver.public_key().public_bytes(
        serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint
    )
    auth = os.urandom(16)
    endpoint = relay.register(vapid).get_json()['endpoint']
    payload = json.dumps({'title': 'Recipe ready', 'url': '/recipes/1'})
    resp = webpush(
        subscription_info={'endpoint': endpoint, 'keys': {'p256dh': b64url_encode(p256dh), 'auth': b64url_encode(auth)}},
        data=payload,
        vapid_private_key=b64url_encode(signer.private.private_numbers().private_value.to_bytes(32, 'big')),
        vapid_claims={'sub': 'mailto:ops@example.com'},
        ttl=3600,
        requests_session=session,
    )
    return resp, receiver, auth, payload


def test_pywebpush_delivers_through_the_relay(relay, session, vapid):
    resp, receiver, auth, payload = _send(relay, session, vapid, vapid)
    assert resp.status_code == 201
    assert resp.headers['TTL'] == '3600'
    [(device, ciphertext, options)] = relay.senders['fcm'].calls
    assert options.ttl == 3600
    plaintext = http_ece.decrypt(ciphertext, private_key=receiver, auth_secret=auth, version='aes128gcm')
    assert plaintext.decode() == payload


def test_pywebpush_with_the_wrong_vapid_key_is_refused(relay, session, vapid):
    with pytest.raises(WebPushException) as caught:
        _send(relay, session, vapid, VapidKey())
    assert caught.value.response.status_code == 403
    assert caught.value.response.json() == {'error': 'vapid_key_mismatch'}
    assert relay.senders['fcm'].calls == []
