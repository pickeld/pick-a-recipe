import hashlib
import importlib
import json
import logging
import sys
from urllib.parse import parse_qs

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from providers import FCM_SCOPE, TOKEN_URL, build_senders
from relay import DeadToken, Permanent, PushOptions, Throttled, TooLarge, Transient
from relay_kit import FCM_TOKEN, Relay, VapidKey, ece_body, seal_keys
from security import Registration, b64url_decode, b64url_encode

PROJECT = 'pick-a-recipe-test'
SEND_URL = f'https://fcm.googleapis.com/v1/projects/{PROJECT}/messages:send'
RSA_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
PEM = RSA_KEY.private_bytes(
    serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
).decode()
ACCOUNT_JSON = json.dumps({'type': 'service_account', 'client_email': 'relay@p.iam.gserviceaccount.com',
                           'private_key_id': 'kid-1', 'private_key': PEM})
DEVICE = Registration('fcm', FCM_TOKEN, 'com.pickel.pickarecipe', None, bytes(range(16)))
ACCESS = 'ya29.secret-access-token'


def fcm_error(status, code=None, field=None, rpc_status='INVALID_ARGUMENT'):
    details = [{'@type': 'type.googleapis.com/google.firebase.fcm.v1.FcmError', 'errorCode': code}] if code else []
    if field:
        details.append({'@type': 'type.googleapis.com/google.rpc.BadRequest',
                        'fieldViolations': [{'field': field, 'description': f'upstream says {FCM_TOKEN}'}]})
    return {'error': {'code': status, 'message': f'secret upstream text {FCM_TOKEN}', 'status': rpc_status,
                      'details': details}}


class Fcm:
    """build_senders over a MockTransport that answers the token and send URLs."""

    def __init__(self, tmp_path, via_json=False, **env):
        self.requests, self.sends, self.now = [], [], 1_000_000.0
        self.token_reply = lambda: httpx.Response(200, json={'access_token': ACCESS, 'expires_in': 3599})
        if via_json:
            self.env = {'FCM_PROJECT_ID': PROJECT, 'FCM_SERVICE_ACCOUNT_JSON': ACCOUNT_JSON, **env}
        else:
            account = tmp_path / 'sa.json'
            account.write_text(ACCOUNT_JSON)
            self.env = {'FCM_PROJECT_ID': PROJECT, 'FCM_SERVICE_ACCOUNT_FILE': str(account), **env}
        self.senders = build_senders(self.env, httpx.MockTransport(self.handle), clock=lambda: self.now)
        self.sender = self.senders['fcm']

    def handle(self, request):
        self.requests.append(request)
        if str(request.url) == TOKEN_URL:
            return self.token_reply()
        assert str(request.url) == SEND_URL
        reply = self.sends.pop(0) if self.sends else httpx.Response(200, json={'name': 'projects/x/messages/1'})
        if isinstance(reply, Exception):
            raise reply
        return reply

    def token_requests(self):
        return [r for r in self.requests if str(r.url) == TOKEN_URL]

    def send(self, ciphertext=b'\xfb\xff' * 50, **options):
        self.sender.send(DEVICE, ciphertext, PushOptions(**{'ttl': 60, **options}))
        return json.loads(self.requests[-1].content)


@pytest.fixture
def fcm(tmp_path):
    return Fcm(tmp_path)


def test_exact_token_exchange_and_send(fcm):
    ciphertext = ece_body(301)
    body = fcm.send(ciphertext, ttl=90, urgency='high', topic='job-42')
    token_req, send_req = fcm.requests
    form = parse_qs(token_req.content.decode())
    assert form['grant_type'] == ['urn:ietf:params:oauth:grant-type:jwt-bearer']
    claims = jwt.decode(form['assertion'][0], RSA_KEY.public_key(), algorithms=['RS256'], audience=TOKEN_URL,
                        options={'verify_exp': False, 'verify_iat': False})
    assert claims['iss'] == 'relay@p.iam.gserviceaccount.com' and claims['scope'] == FCM_SCOPE
    assert claims['exp'] - claims['iat'] == 3600 and claims['iat'] == int(fcm.now)
    assert jwt.get_unverified_header(form['assertion'][0])['kid'] == 'kid-1'
    assert send_req.method == 'POST' and send_req.headers['Authorization'] == f'Bearer {ACCESS}'
    material = json.dumps([DEVICE.device_fingerprint(), DEVICE.vapid_fp.hex(), 'job-42']).encode()
    collapse = b64url_encode(hashlib.sha256(material).digest()[:16])
    assert body == {'message': {'token': FCM_TOKEN, 'data': {'p': b64url_encode(ciphertext)},
                                'android': {'ttl': '90s', 'priority': 'HIGH', 'collapse_key': collapse}}}
    assert '=' not in body['message']['data']['p'] and b64url_decode(body['message']['data']['p']) == ciphertext


@pytest.mark.parametrize('urgency', ['very-low', 'low', 'normal'])
def test_only_high_urgency_is_high_priority_and_topic_is_optional(fcm, urgency):
    assert fcm.send(ttl=0, urgency=urgency)['message']['android'] == {'ttl': '0s', 'priority': 'NORMAL'}


def test_collapse_key_is_per_device_and_sender_and_hides_the_topic(fcm):
    keys = set()
    for device in (DEVICE, Registration('fcm', FCM_TOKEN + 'b', DEVICE.app_id, None, DEVICE.vapid_fp),
                   Registration('fcm', FCM_TOKEN, DEVICE.app_id, None, bytes(16))):
        fcm.sender.send(device, b'x' * 100, PushOptions(60, topic='job-42'))
        keys.add(json.loads(fcm.requests[-1].content)['message']['android']['collapse_key'])
    assert len(keys) == 3 and not any('job' in k for k in keys)


def test_access_token_is_cached_until_a_minute_before_expiry(fcm):
    fcm.send()
    fcm.now += 3599 - 61
    fcm.send()
    assert len(fcm.token_requests()) == 1
    fcm.now += 2
    fcm.send()
    assert len(fcm.token_requests()) == 2


def test_a_401_drops_the_cached_token(fcm):
    fcm.send()
    fcm.sends.append(httpx.Response(401, json=fcm_error(401, 'THIRD_PARTY_AUTH_ERROR', rpc_status='UNAUTHENTICATED')))
    with pytest.raises(Transient):
        fcm.send()
    fcm.send()
    assert len(fcm.token_requests()) == 2


def test_a_late_401_keeps_the_token_that_replaced_it(fcm):
    issued = iter([ACCESS, ACCESS[:-1] + 'Z'])
    fcm.token_reply = lambda: httpx.Response(200, json={'access_token': next(issued), 'expires_in': 3599})
    fcm.send()
    old_auth = fcm.requests[-1].headers['Authorization']
    fcm.sends.append(httpx.Response(401))
    with pytest.raises(Transient):
        fcm.send()  # drops the first token
    fcm.send()  # fetches the second
    fcm.sender._token.invalidate(old_auth.removeprefix('Bearer '))  # a late 401 for the first token
    fcm.send()
    assert len(fcm.token_requests()) == 2
    assert fcm.requests[-1].headers['Authorization'] != old_auth


def test_a_failed_token_exchange_spends_no_quota(tmp_path):
    fcm = Fcm(tmp_path, RATE_FCM_PER_MINUTE='1', RATE_FCM_BURST='1')
    fcm.token_reply = lambda: httpx.Response(503)
    with pytest.raises(Transient):
        fcm.send()
    fcm.token_reply = lambda: httpx.Response(200, json={'access_token': ACCESS, 'expires_in': 3599})
    fcm.send()
    assert len(fcm.token_requests()) == 2


def test_gunicorn_error_log_redacts_endpoint_ids():
    from gunicorn.config import Config

    from gunicorn_logging import RedactingLogger

    log = RedactingLogger(Config())
    records = []
    handler = logging.Handler()
    handler.emit = lambda record: records.append(handler.format(record))
    log.error_log.addHandler(handler)
    sealed = '1k1.' + 'A' * 40
    log.warning('Invalid request from ip=1.2.3.4: Invalid Request Line %r', f'POST /push/{sealed} HTTP/9')
    try:
        raise ValueError(f'/push/{sealed}?x')
    except ValueError:
        log.exception('Error handling request %s', f'/push/{sealed}')
    assert records and all(sealed not in r for r in records)
    assert '/push/<redacted>' in records[0] and 'ValueError' in records[1]


def test_data_limit_counts_the_key_and_the_base64url_value(fcm):
    fcm.send(b'x' * 3071)
    assert len(fcm.requests) == 2
    with pytest.raises(TooLarge):
        fcm.send(b'x' * 3072)
    assert len(fcm.requests) == 2


@pytest.mark.parametrize('reply, error', [
    (httpx.Response(404, json=fcm_error(404, 'UNREGISTERED', rpc_status='NOT_FOUND')), DeadToken),
    (httpx.Response(400, json=fcm_error(400, 'INVALID_ARGUMENT', 'message.token')), DeadToken),
    (httpx.Response(400, json=fcm_error(400, field='message.token')), DeadToken),
    (httpx.Response(400, json=fcm_error(400, 'INVALID_ARGUMENT', 'message.android.ttl')), Permanent),
    (httpx.Response(400, json=fcm_error(400, 'INVALID_ARGUMENT')), Permanent),
    (httpx.Response(404, json=fcm_error(404, rpc_status='NOT_FOUND')), Permanent),
    (httpx.Response(403, json=fcm_error(403, 'SENDER_ID_MISMATCH', rpc_status='PERMISSION_DENIED')), Permanent),
    (httpx.Response(403, json=fcm_error(403, rpc_status='PERMISSION_DENIED')), Permanent),
    (httpx.Response(401, text='<html>no</html>'), Transient),
    (httpx.Response(400, json={'error': {'details': [{'@type': 7}, 'x', {'@type': '.FcmError', 'errorCode': []}]}}),
     Permanent),
    (httpx.Response(302, headers={'Location': 'https://elsewhere.example/'}), Permanent),
    (httpx.Response(500, json=fcm_error(500, 'INTERNAL', rpc_status='INTERNAL')), Transient),
    (httpx.Response(503, json=fcm_error(503, 'UNAVAILABLE', rpc_status='UNAVAILABLE')), Transient),
    (httpx.ConnectError('down'), Transient),
    (httpx.ReadTimeout('slow'), Transient),
])
def test_send_error_mapping(fcm, reply, error):
    fcm.sends.append(reply)
    with pytest.raises(error) as caught:
        fcm.send()
    assert type(caught.value) is error
    assert len([r for r in fcm.requests if str(r.url) == SEND_URL]) == 1


@pytest.mark.parametrize('header, wait', [({'Retry-After': '30'}, 30), ({}, 60), ({'Retry-After': 'soon'}, 60)])
def test_fcm_throttling_passes_retry_after_on(fcm, header, wait):
    fcm.sends.append(httpx.Response(429, headers=header, json=fcm_error(429, 'QUOTA_EXCEEDED')))
    with pytest.raises(Throttled) as caught:
        fcm.send()
    assert (caught.value.retry_after, caught.value.upstream) == (wait, True)


@pytest.mark.parametrize('reply, error', [
    (lambda: httpx.Response(400, json={'error': 'invalid_grant'}), Permanent),
    (lambda: httpx.Response(500), Transient),
    (lambda: httpx.Response(200, json={'access_token': ACCESS}), Transient),
    (lambda: httpx.Response(200, json={'access_token': 'a b', 'expires_in': 3599}), Transient),
    (lambda: httpx.Response(200, text='not json'), Transient),
])
def test_token_exchange_errors(fcm, reply, error):
    fcm.token_reply = reply
    with pytest.raises(error):
        fcm.send()
    assert fcm.token_requests() == fcm.requests


def test_quota_breaker_spends_one_token_per_real_send(tmp_path):
    fcm = Fcm(tmp_path, RATE_FCM_PER_MINUTE='1', RATE_FCM_BURST='2')
    with pytest.raises(TooLarge):
        fcm.send(b'x' * 4000)
    fcm.send()
    fcm.send()
    with pytest.raises(Throttled) as caught:
        fcm.send()
    assert caught.value.retry_after == 60 and len(fcm.requests) == 3
    assert not caught.value.upstream


def test_relay_routes_through_the_fcm_sender(tmp_path, vapid):
    fcm = Fcm(tmp_path, RATE_FCM_PER_MINUTE='2', RATE_FCM_BURST='2')
    relay = Relay(senders=fcm.senders)
    path = relay.path(vapid)
    assert relay.push(path, vapid).status_code == 201
    fcm.sends.append(httpx.Response(404, json=fcm_error(404, 'UNREGISTERED', rpc_status='NOT_FOUND')))
    assert relay.push(path, vapid).get_json() == {'error': 'endpoint_gone'}
    resp = relay.push(path, vapid)
    assert (resp.status_code, resp.get_json(), resp.headers['Retry-After']) == (429, {'error': 'rate_limited'}, '30')
    assert relay.register(vapid, platform='apns').get_json() == {'error': 'platform_unavailable'}


def test_fcm_is_off_without_settings_and_apns_is_never_on():
    assert build_senders({}) == {}
    assert Relay(senders=build_senders({})).register(VapidKey()).get_json() == {'error': 'platform_unavailable'}


@pytest.mark.parametrize('change', [
    {'FCM_SERVICE_ACCOUNT_FILE': ''},
    {'FCM_PROJECT_ID': ''},
    {'FCM_PROJECT_ID': 'Bad_Project'},
    {'FCM_SERVICE_ACCOUNT_FILE': '/nonexistent/sa.json'},
    {'RATE_FCM_BURST': 'many'},
    {'RATE_FCM_PER_MINUTE': '0'},
    {'account': 'not json ' + PEM},
    {'account': json.dumps({'type': 'authorized_user', 'private_key': PEM})},
    {'account': json.dumps({'type': 'service_account', 'client_email': 'a@b.c', 'private_key': PEM[:200]})},
    {'account': json.dumps({'type': 'service_account', 'client_email': 'nobody', 'private_key': PEM})},
])
def test_partial_or_invalid_settings_fail_startup_without_secrets(tmp_path, change):
    account = tmp_path / 'sa.json'
    account.write_text(change.pop('account', json.dumps(
        {'type': 'service_account', 'client_email': 'a@b.c', 'private_key': PEM})))
    env = {'FCM_PROJECT_ID': PROJECT, 'FCM_SERVICE_ACCOUNT_FILE': str(account), **change}
    with pytest.raises(ValueError) as caught:
        build_senders(env)
    assert 'PRIVATE KEY' not in str(caught.value) and PEM[100:140] not in str(caught.value)
    assert caught.value.__cause__ is None


def test_service_account_json_signs_like_the_file(tmp_path):
    fcm = Fcm(tmp_path, via_json=True)
    fcm.send()
    assertion = parse_qs(fcm.token_requests()[0].content.decode())['assertion'][0]
    claims = jwt.decode(assertion, RSA_KEY.public_key(), algorithms=['RS256'], audience=TOKEN_URL,
                        options={'verify_exp': False, 'verify_iat': False})
    assert claims['iss'] == 'relay@p.iam.gserviceaccount.com' and claims['scope'] == FCM_SCOPE
    assert jwt.get_unverified_header(assertion)['kid'] == 'kid-1'
    assert fcm.requests[-1].headers['Authorization'] == f'Bearer {ACCESS}'


def test_service_account_json_and_file_together_fail_naming_only_the_settings(tmp_path):
    account = tmp_path / 'sa.json'
    account.write_text(ACCOUNT_JSON)
    env = {'FCM_PROJECT_ID': PROJECT, 'FCM_SERVICE_ACCOUNT_FILE': str(account), 'FCM_SERVICE_ACCOUNT_JSON': ACCOUNT_JSON}
    with pytest.raises(ValueError) as caught:
        build_senders(env)
    message = str(caught.value)
    assert 'FCM_SERVICE_ACCOUNT_FILE' in message and 'FCM_SERVICE_ACCOUNT_JSON' in message
    assert str(account) not in message and 'PRIVATE KEY' not in message and 'relay@' not in message


@pytest.mark.parametrize('change', [
    {'FCM_PROJECT_ID': ''},
    {'FCM_SERVICE_ACCOUNT_JSON': 'not json ' + PEM},
    {'FCM_SERVICE_ACCOUNT_JSON': json.dumps({'type': 'authorized_user', 'private_key': PEM})},
    {'FCM_SERVICE_ACCOUNT_JSON': json.dumps(
        {'type': 'service_account', 'client_email': 'a@b.c', 'private_key': PEM[:200]})},
    {'FCM_SERVICE_ACCOUNT_JSON': json.dumps(
        {'type': 'service_account', 'client_email': 'nobody', 'private_key': PEM})},
    {'FCM_SERVICE_ACCOUNT_JSON': json.dumps(
        {'type': 'service_account', 'client_email': 'a@b.c', 'private_key': PEM, 'pad': 'x' * 70000})},
    {'FCM_SERVICE_ACCOUNT_JSON': '[' * 30000 + ']' * 30000},
])
def test_invalid_service_account_json_fails_startup_without_secrets(change):
    env = {'FCM_PROJECT_ID': PROJECT, 'FCM_SERVICE_ACCOUNT_JSON': ACCOUNT_JSON, **change}
    with pytest.raises(ValueError) as caught:
        build_senders(env)
    message = str(caught.value)
    assert 'FCM_SERVICE_ACCOUNT_JSON' in message or 'FCM_PROJECT_ID' in message
    assert 'PRIVATE KEY' not in message and PEM[100:140] not in message and 'service_account' not in message
    assert caught.value.__cause__ is None


@pytest.mark.parametrize('via_json', [False, True])
def test_wsgi_builds_the_app_from_the_environment(monkeypatch, tmp_path, via_json):
    fcm = Fcm(tmp_path, via_json=via_json)
    for name, value in {**fcm.env, 'RELAY_ORIGIN': 'https://relay.example', 'RELAY_SEAL_KEYS': seal_keys('k1'),
                        'ALLOWED_APP_IDS': 'com.pickel.pickarecipe'}.items():
        monkeypatch.setenv(name, value)
    monkeypatch.delitem(sys.modules, 'wsgi', raising=False)
    app = importlib.import_module('wsgi').app
    assert app.test_client().get('/healthz').get_json() == {'status': 'ok'}
    assert app.test_client().post('/register', json={}).status_code == 400


def test_logs_never_carry_tokens_ids_bodies_or_upstream_text(tmp_path, vapid, caplog):
    caplog.set_level(logging.DEBUG)
    fcm = Fcm(tmp_path)
    relay = Relay(senders=fcm.senders)
    path = relay.path(vapid)
    body = ece_body(200)
    fcm.sends += [httpx.Response(200), httpx.Response(400, json=fcm_error(400, 'INVALID_ARGUMENT', 'message.token')),
                  httpx.Response(500, text=f'oops {FCM_TOKEN}'), httpx.ConnectError(f'refused {ACCESS}')]
    assert [relay.push(path, vapid, body=body).status_code for _ in range(4)] == [201, 410, 503, 503]
    assertion = parse_qs(fcm.token_requests()[0].content.decode())['assertion'][0]
    for secret in (FCM_TOKEN, ACCESS, assertion, path.rsplit('/', 1)[1], b64url_encode(body), 'upstream', 'refused'):
        assert secret not in caplog.text
    assert 'fcm send failed: status 400, INVALID_ARGUMENT' in caplog.text


def test_challenge_is_a_high_priority_data_message_with_only_the_nonce(fcm):
    fcm.sender.challenge(DEVICE, 'nonce-1', 300)
    assert json.loads(fcm.requests[-1].content) == {
        'message': {'token': FCM_TOKEN, 'data': {'c': 'nonce-1'}, 'android': {'ttl': '300s', 'priority': 'HIGH'}}}


def test_challenge_maps_fcm_answers_and_spends_the_quota_breaker(tmp_path):
    fcm = Fcm(tmp_path, RATE_FCM_BURST='1')
    fcm.sends.append(httpx.Response(404, json=fcm_error(404, 'UNREGISTERED', rpc_status='NOT_FOUND')))
    with pytest.raises(DeadToken):
        fcm.sender.challenge(DEVICE, 'nonce-1', 300)
    with pytest.raises(Throttled):
        fcm.sender.challenge(DEVICE, 'nonce-2', 300)
