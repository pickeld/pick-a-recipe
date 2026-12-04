import io
import logging
import re

import pytest

from relay_kit import APNS_TOKEN, FCM_TOKEN, Relay, VapidKey, post_in_chunks
from security import KeyRing


def test_healthz(relay):
    resp = relay.client.get('/healthz')
    assert (resp.status_code, resp.get_json()) == (200, {'status': 'ok'})


def test_registration_is_deterministic_per_device_and_key(relay, vapid):
    first = relay.register(vapid)
    assert first.status_code == 201
    endpoint = first.get_json()['endpoint']
    assert re.fullmatch(r'https://relay\.example/push/1k1\.[A-Za-z0-9_-]+', endpoint)
    assert relay.register(vapid).get_json() == {'endpoint': endpoint}
    assert relay.register(VapidKey()).get_json()['endpoint'] != endpoint
    assert relay.register(vapid, platform='apns').get_json()['endpoint'] != endpoint


def test_apns_token_case_does_not_change_the_endpoint(relay, vapid):
    lower = relay.register(vapid, platform='apns', token=APNS_TOKEN.lower())
    upper = relay.register(vapid, platform='apns', token=APNS_TOKEN.upper())
    assert lower.get_json() == upper.get_json()


@pytest.mark.parametrize('fields', [
    {'platform': 'gcm'},
    {'token': 'short'},
    {'token': FCM_TOKEN + ' '},
    {'token': 12345},
    {'app_id': 'com.other.app'},
    {'vapid_key': 'AAAA'},
    {'vapid_key': 'BA' + 'A' * 85},
    {'env': 'production'},
    {'extra': 'x'},
    {'app_id': None},
])
def test_invalid_fcm_registration(relay, vapid, fields):
    resp = relay.register(vapid, **fields)
    assert (resp.status_code, resp.get_json()) == (400, {'error': 'invalid_registration'})


@pytest.mark.parametrize('fields', [{'env': None}, {'env': 'staging'}, {'token': 'ab' * 31}, {'token': 'a' * 65}])
def test_invalid_apns_registration(relay, vapid, fields):
    assert relay.register(vapid, platform='apns', **fields).status_code == 400


@pytest.mark.parametrize('raw', [b'not json', b'[]', b'\xff\xfe', b'{"platform": ["fcm"]}', b'[' * 1000])
def test_registration_must_be_a_json_object(relay, raw):
    resp = relay.client.post('/register', data=raw)
    assert (resp.status_code, resp.get_json()) == (400, {'error': 'invalid_registration'})


def test_registration_over_one_kib_with_and_without_content_length(relay, vapid):
    resp = relay.register(vapid, token='a' * 1024)
    assert (resp.status_code, resp.get_json()) == (413, {'error': 'payload_too_large'})
    resp = relay.client.post(
        '/register', input_stream=io.BytesIO(relay.registration(vapid, token='a' * 1024)),
        environ_overrides={'wsgi.input_terminated': True},
    )
    assert (resp.status_code, resp.get_json()) == (413, {'error': 'payload_too_large'})


def test_short_reads_still_deliver_the_whole_registration(relay, vapid):
    body = relay.registration(vapid)
    assert len(body) > 240
    expected = relay.register(vapid).get_json()
    for chunked in (False, True):
        resp = post_in_chunks(relay.client, '/register', body, chunked=chunked)
        assert (resp.status_code, resp.get_json()) == (201, expected)
    big = relay.registration(vapid, token='a' * 1024)
    assert post_in_chunks(relay.client, '/register', big, chunked=True).status_code == 413


def test_registration_without_a_sender(vapid):
    resp = Relay(platforms=('fcm',)).register(vapid, platform='apns')
    assert (resp.status_code, resp.get_json()) == (503, {'error': 'platform_unavailable'})


def test_unrouted_requests_get_json_errors(relay):
    for path in ('/push/a/b', '/nope', '//register', '/register/'):
        resp = relay.client.post(path)
        assert (resp.status_code, resp.get_json()) == (404, {'error': 'not_found'}), path
    resp = relay.client.get('/register')
    assert (resp.status_code, resp.get_json()) == (405, {'error': 'method_not_allowed'})
    assert 'POST' in resp.headers['Allow']
    assert [rule.endpoint for rule in relay.app.url_map.iter_rules()] == ['healthz', 'challenge', 'register', 'push']


def test_unhandled_errors_are_json_and_log_frames_only(relay, vapid, caplog, monkeypatch):
    def explode(*_args):
        raise RuntimeError(f'leaked {FCM_TOKEN}')

    monkeypatch.setattr(KeyRing, 'seal', explode)
    with caplog.at_level(logging.DEBUG):
        resp = relay.register(vapid)
    assert (resp.status_code, resp.get_json()) == (500, {'error': 'internal_server_error'})
    assert 'unhandled RuntimeError' in caplog.text
    assert 'in register' in caplog.text
    assert FCM_TOKEN not in caplog.text
    assert '/register' not in caplog.text


def test_logs_never_contain_tokens_or_endpoints(caplog, vapid):
    relay = Relay()
    with caplog.at_level(logging.DEBUG):
        fcm = relay.register(vapid).get_json()['endpoint']
        apns = relay.register(vapid, platform='apns').get_json()['endpoint']
        relay.register(vapid, token=FCM_TOKEN + '!')
    assert caplog.records
    for secret in (FCM_TOKEN, APNS_TOKEN, fcm.rsplit('/', 1)[1], apns.rsplit('/', 1)[1]):
        assert secret not in caplog.text
