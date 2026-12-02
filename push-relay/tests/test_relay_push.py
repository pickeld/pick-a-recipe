import io
import json
import logging
import re
import time

import pytest
from cryptography.hazmat.primitives.asymmetric import ec

from limits import Rate
from relay import DeadToken, Permanent, Throttled, TooLarge, Transient
from relay_kit import APNS_TOKEN, FCM_TOKEN, ORIGIN, Relay, VapidKey, ece_body, post_in_chunks, seal_keys
from security import b64url_encode


def test_push_hands_identical_bytes_to_the_sender(relay, vapid):
    path = relay.path(vapid)
    body = ece_body(300)
    resp = relay.push(path, vapid, body=body, TTL='90', Urgency='high', Topic='job-42')
    assert resp.status_code == 201
    assert resp.data == b''
    assert re.fullmatch(r'/m/[A-Za-z0-9_-]{22}', resp.headers['Location'])
    assert resp.headers['TTL'] == '90'
    [(device, ciphertext, options)] = relay.senders['fcm'].calls
    assert ciphertext == body
    assert (device.platform, device.token, device.env) == ('fcm', FCM_TOKEN, None)
    assert (options.ttl, options.urgency, options.topic) == (90, 'high', 'job-42')


def test_short_reads_still_deliver_the_whole_record(relay, vapid):
    path = relay.path(vapid)
    body = ece_body(4096)
    for chunked in (False, True):
        resp = post_in_chunks(relay.client, path, body, chunked=chunked, headers=relay.push_headers(vapid))
        assert resp.status_code == 201
        assert relay.senders['fcm'].calls[-1][1] == body
    assert post_in_chunks(relay.client, path, ece_body(4097), chunked=True,
                          headers=relay.push_headers(vapid)).status_code == 413


def test_ttl_is_capped_at_28_days_and_may_be_zero(relay, vapid):
    path = relay.path(vapid)
    assert relay.push(path, vapid, TTL='99999999').headers['TTL'] == '2419200'
    assert relay.push(path, vapid, TTL='0').headers['TTL'] == '0'
    assert [call[2].ttl for call in relay.senders['fcm'].calls] == [2419200, 0]


@pytest.mark.parametrize('headers', [
    {'TTL': None}, {'TTL': '-1'}, {'TTL': '1.5'}, {'TTL': '12345678901'}, {'TTL': '1, 2'},
    {'Urgency': 'urgent'}, {'Urgency': 'High'}, {'Urgency': 'high, low'},
    {'Topic': 'a' * 33}, {'Topic': 'bad topic'}, {'Topic': 'a, b'},
])
def test_invalid_push_headers(relay, vapid, headers):
    resp = relay.push(relay.path(vapid), vapid, **headers)
    assert (resp.status_code, resp.get_json()) == (400, {'error': 'invalid_push'})


@pytest.mark.parametrize('body', [
    ece_body(102), ece_body(idlen=64), ece_body(keyid_lead=0x02), ece_body(record_size=17),
    ece_body(500, record_size=200), ece_body(86 + 19, record_size=18), b'x' * 200,
])
def test_body_must_look_like_one_aes128gcm_record(relay, vapid, body):
    assert relay.push(relay.path(vapid), vapid, body=body).get_json() == {'error': 'invalid_push'}


@pytest.mark.parametrize('body', [ece_body(103), ece_body(86 + 18, record_size=18), ece_body(86 + 200, record_size=200)])
def test_smallest_and_exactly_full_records_are_accepted(relay, vapid, body):
    assert relay.push(relay.path(vapid), vapid, body=body).status_code == 201


@pytest.mark.parametrize('encoding', [None, 'aesgcm', 'aes128gcm, gzip', 'gzip'])
def test_unsupported_encoding(relay, vapid, encoding):
    resp = relay.push(relay.path(vapid), vapid, **{'Content-Encoding': encoding})
    assert (resp.status_code, resp.get_json()) == (415, {'error': 'unsupported_encoding'})


def test_oversized_push_with_and_without_content_length(relay, vapid):
    path = relay.path(vapid)
    assert relay.push(path, vapid, body=ece_body(4097)).status_code == 413
    resp = relay.client.post(
        path, input_stream=io.BytesIO(ece_body(5000)), headers=relay.push_headers(vapid),
        environ_overrides={'wsgi.input_terminated': True},
    )
    assert (resp.status_code, resp.get_json()) == (413, {'error': 'payload_too_large'})
    assert relay.push(path, vapid, body=ece_body(4096)).status_code == 201


def test_forged_or_unknown_endpoints(relay, vapid):
    sealed = relay.path(vapid)[len('/push/'):]
    for bad in (sealed[:-3] + ('A' if sealed[-3] != 'A' else 'B') + sealed[-2:], sealed + '=', 'junk'):
        resp = relay.push('/push/' + bad, vapid)
        assert (resp.status_code, resp.get_json()) == (404, {'error': 'unknown_endpoint'})
    resp = relay.client.get('/push/' + sealed)
    assert (resp.status_code, resp.get_json()) == (405, {'error': 'method_not_allowed'})


def test_a_percent_encoded_endpoint_is_the_same_id(relay, vapid):
    sealed = relay.path(vapid)[len('/push/'):]
    assert relay.push('/push/' + ''.join(f'%{ord(c):02X}' for c in sealed), vapid).status_code == 201
    assert relay.push('/push/' + sealed.replace('.', '%2E', 1), vapid).status_code == 201


def test_removing_an_app_id_refuses_without_looking_gone(vapid):
    keys = seal_keys('k1')
    path = Relay(keys=keys).path(vapid)
    resp = Relay(keys=keys, allowed_app_ids=frozenset({'com.other'})).push(path, vapid)
    assert (resp.status_code, resp.get_json()) == (403, {'error': 'app_not_allowed'})


def test_push_to_a_platform_without_a_sender(vapid):
    keys = seal_keys('k1')
    path = Relay(keys=keys).path(vapid, platform='apns')
    resp = Relay(keys=keys, platforms=('fcm',)).push(path, vapid)
    assert (resp.status_code, resp.get_json()) == (503, {'error': 'platform_unavailable'})


def _unsigned(vapid):
    def part(obj):
        return b64url_encode(json.dumps(obj).encode())

    token = f"{part({'alg': 'none', 'typ': 'JWT'})}.{part({'aud': ORIGIN, 'exp': int(time.time()) + 600})}."
    return f'vapid t={token},k={vapid.b64}'


def test_missing_or_malformed_vapid_is_a_challenge(relay, vapid):
    path = relay.path(vapid)
    token = vapid.jwt()
    for auth in ('', 'Bearer abc', 'WebPush ' + token, 'vapid', f'vapid t={token}', f'vapid k={vapid.b64}',
                 f'vapid t={token},k={vapid.b64},k={vapid.b64}', f'vapid t={token},k=AAAA',
                 f'vapid t=,k={vapid.b64}', f'vapid t=not-a-jwt,k={vapid.b64}', f'vapid t={token},k',
                 f'vapid t={token},k={vapid.b64[:-2]}'):
        resp = relay.push(path, auth=auth)
        assert (resp.status_code, resp.get_json()) == (401, {'error': 'vapid_required'}), auth
        assert resp.headers['WWW-Authenticate'] == 'vapid'


def _bad_auth(vapid):
    other = VapidKey()
    now = int(time.time())
    yield f'vapid t={other.jwt()},k={vapid.b64}'
    yield f'vapid t={vapid.jwt(alg="HS256", key=vapid.b64)},k={vapid.b64}'
    yield f'vapid t={vapid.jwt(alg="ES384", key=ec.generate_private_key(ec.SECP384R1()))},k={vapid.b64}'
    yield _unsigned(vapid)
    yield vapid.auth(aud=ORIGIN + '/')
    yield vapid.auth(aud=[ORIGIN])
    yield vapid.auth(aud='https://other.example')
    yield vapid.auth(aud=None)
    yield vapid.auth(exp=now - 120)
    yield vapid.auth(exp=now + 25 * 3600)
    yield vapid.auth(exp=float(now + 600))
    yield vapid.auth(exp=None)
    yield vapid.auth(sub='ops@example.com')
    yield vapid.auth(sub='http://example.com')


def test_invalid_vapid(relay, vapid):
    path = relay.path(vapid)
    for auth in _bad_auth(vapid):
        resp = relay.push(path, auth=auth)
        assert (resp.status_code, resp.get_json()) == (403, {'error': 'invalid_vapid'}), auth
    assert relay.senders['fcm'].calls == []


def test_vapid_without_sub_and_with_clock_skew_is_accepted(relay, vapid):
    path = relay.path(vapid)
    assert relay.push(path, auth=vapid.auth(sub=None)).status_code == 201
    assert relay.push(path, auth=vapid.auth(exp=int(time.time()) + 24 * 3600 + 30)).status_code == 201


def test_valid_signature_from_another_key_is_a_mismatch(relay, vapid):
    resp = relay.push(relay.path(vapid), VapidKey())
    assert (resp.status_code, resp.get_json()) == (403, {'error': 'vapid_key_mismatch'})


@pytest.mark.parametrize('error, status, code', [
    (DeadToken(), 410, 'endpoint_gone'),
    (Throttled(7), 429, 'rate_limited'),
    (Transient(), 503, 'provider_unavailable'),
    (Permanent(), 502, 'provider_rejected'),
    (TooLarge(), 413, 'payload_too_large'),
    (RuntimeError('upstream said: secret detail'), 503, 'provider_unavailable'),
])
def test_delivery_errors_map_to_statuses(relay, vapid, caplog, error, status, code):
    path = relay.path(vapid)
    relay.senders['fcm'].error = error
    with caplog.at_level(logging.DEBUG):
        resp = relay.push(path, vapid)
    assert (resp.status_code, resp.get_json()) == (status, {'error': code})
    assert resp.headers.get('Retry-After') == ('7' if status == 429 else None)
    assert 'secret detail' not in caplog.text


@pytest.mark.parametrize('hint, header', [
    (0, '1'), (-5, '1'), (2.5, '3'), (10 ** 9, '3600'), (float('inf'), '60'), (float('nan'), '60'), ('soon', '60'),
])
def test_provider_retry_after_is_clamped(relay, vapid, hint, header):
    path = relay.path(vapid)
    relay.senders['fcm'].error = Throttled(hint)
    assert relay.push(path, vapid).headers['Retry-After'] == header


def test_refusals_log_below_info(caplog, vapid):
    relay = Relay(device_rate=Rate(1, 3600, 1))
    path = relay.path(vapid)
    with caplog.at_level(logging.DEBUG):
        relay.push(path, VapidKey())
        relay.push(path, auth=vapid.auth(aud='https://other.example'))
        relay.register(vapid, token='bad')
        assert [relay.push(path, vapid).status_code for _ in range(2)] == [201, 429]
    assert 'rate limited' in caplog.text
    assert all(r.levelno < logging.INFO for r in caplog.records)


def test_logs_never_contain_tokens_endpoints_or_jwts(caplog, vapid):
    relay = Relay()
    with caplog.at_level(logging.DEBUG):
        path = relay.path(vapid)
        apns_path = relay.path(vapid, platform='apns')
        token = vapid.jwt()
        relay.push(path, auth=f'vapid t={token},k={vapid.b64}')
        relay.push(path, VapidKey())
        relay.push(path, auth=f'vapid t={token}x,k={vapid.b64}')
        relay.senders['apns'].error = ValueError(APNS_TOKEN)
        relay.push(apns_path, vapid)
    assert caplog.records
    for secret in (FCM_TOKEN, APNS_TOKEN, path[len('/push/'):], apns_path[len('/push/'):], token):
        assert secret not in caplog.text
