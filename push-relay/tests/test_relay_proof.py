import logging

import pytest

from limits import Rate
from proof import PROOF_TTL_S, Proofs
from relay import DeadToken, RelayConfig, Throttled, Transient
from relay_kit import APP_ID, FCM_TOKEN, Relay, VapidKey, seal_keys
from security import Registration

OTHER_TOKEN = 'eXamPle0000:APA91bH' + 'y' * 60


class Clock:
    def __init__(self, now=1_000_000.0):
        self.now = now

    def __call__(self):
        return self.now


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def strict(clock):
    return Relay(clock=clock, require_token_proof=True)


def test_challenge_sends_a_silent_nonce_to_the_token_and_never_returns_it(strict, vapid):
    resp = strict.challenge(vapid)
    assert (resp.status_code, resp.get_json()) == (202, {'expires_in': PROOF_TTL_S})
    [(device, nonce, ttl)] = strict.senders['fcm'].challenges
    assert (device.token, device.app_id, ttl) == (FCM_TOKEN, APP_ID, PROOF_TTL_S)
    assert nonce not in resp.get_data(as_text=True)
    assert strict.senders['fcm'].calls == []


def test_proof_flow_registers_the_same_endpoint_as_an_unproven_registration(clock, vapid):
    relay = Relay(clock=clock)
    unproven = relay.register(vapid)
    proven = relay.register(vapid, proof=relay.nonce(vapid))
    assert (unproven.status_code, proven.status_code) == (201, 201)
    # The proof is not sealed into the endpoint, so existing subscriptions stay valid.
    assert proven.get_json() == unproven.get_json()
    path = proven.get_json()['endpoint'][len('https://relay.example'):]
    assert relay.push(path, vapid).status_code == 201


def test_flag_on_refuses_a_registration_without_a_proof(strict, vapid):
    resp = strict.register(vapid)
    assert (resp.status_code, resp.get_json()) == (403, {'error': 'proof_required'})


def test_flag_off_keeps_the_old_registration_and_still_checks_a_sent_proof(clock, vapid):
    relay = Relay(clock=clock)
    assert relay.register(vapid).status_code == 201
    assert relay.register(vapid, proof=relay.nonce(vapid)).status_code == 201
    resp = relay.register(vapid, proof='A' * 50)
    assert (resp.status_code, resp.get_json()) == (403, {'error': 'invalid_proof'})


def test_a_wrong_nonce_is_refused(strict, vapid):
    nonce = strict.nonce(vapid)
    flipped = nonce[:-2] + ('A' if nonce[-2] != 'A' else 'B') + nonce[-1]
    for proof in (flipped, 'A' * len(nonce), nonce + 'A', nonce[:-1], 'not-a-proof'):
        resp = strict.register(vapid, proof=proof)
        assert (resp.status_code, resp.get_json()) == (403, {'error': 'invalid_proof'}), proof


@pytest.mark.parametrize('proof', ['', 'has space', 'x' * 129, '+/+/', 'AAAA='])
def test_a_malformed_proof_is_an_invalid_registration(strict, vapid, proof):
    assert strict.register(vapid, proof=proof).status_code == 400


def test_a_nonce_from_another_relay_process_is_refused(clock, vapid):
    first, second = Relay(clock=clock, require_token_proof=True), Relay(clock=clock, require_token_proof=True)
    assert second.register(vapid, proof=first.nonce(vapid)).get_json() == {'error': 'invalid_proof'}


def test_a_nonce_opens_only_the_registration_it_was_issued_for(strict, vapid):
    nonce = strict.nonce(vapid)
    for resp in (
        strict.register(VapidKey(), proof=nonce),
        strict.register(vapid, token=OTHER_TOKEN, proof=nonce),
    ):
        assert (resp.status_code, resp.get_json()) == (403, {'error': 'invalid_proof'})
    # The failed attempts did not spend it.
    assert strict.register(vapid, proof=nonce).status_code == 201


def test_an_expired_nonce_is_refused(strict, vapid, clock):
    nonce = strict.nonce(vapid)
    clock.now += PROOF_TTL_S - 1
    fresh = strict.nonce(vapid)
    assert strict.register(vapid, proof=fresh).status_code == 201
    clock.now += 1
    resp = strict.register(vapid, proof=nonce)
    assert (resp.status_code, resp.get_json()) == (403, {'error': 'proof_expired'})


def test_a_nonce_works_once(strict, vapid):
    nonce = strict.nonce(vapid)
    assert strict.register(vapid, proof=nonce).status_code == 201
    resp = strict.register(vapid, proof=nonce)
    assert (resp.status_code, resp.get_json()) == (403, {'error': 'invalid_proof'})


def test_spent_nonces_are_forgotten_after_they_expire(clock):
    proofs = Proofs(clock=clock)
    device = Registration('fcm', FCM_TOKEN, APP_ID, None, bytes(16))
    for _ in range(3):
        assert proofs.check(proofs.issue(device), device) == 'valid'
    assert len(proofs._spent) == 3
    clock.now += PROOF_TTL_S
    assert proofs.check(proofs.issue(device), device) == 'valid'
    assert len(proofs._spent) == 1


def test_the_spent_set_is_bounded(clock):
    proofs = Proofs(clock=clock, max_spent=2)
    device = Registration('fcm', FCM_TOKEN, APP_ID, None, bytes(16))
    for _ in range(5):
        assert proofs.check(proofs.issue(device), device) == 'valid'
    assert len(proofs._spent) == 2


def test_challenges_are_limited_per_device_with_retry_after(clock, vapid):
    relay = Relay(clock=clock, challenge_rate=Rate(6, 3600, 2))
    assert [relay.challenge(VapidKey(), ip=f'10.0.0.{i}').status_code for i in range(2)] == [202, 202]
    resp = relay.challenge(VapidKey(), ip='10.0.0.9')
    assert (resp.status_code, resp.get_json(), resp.headers['Retry-After']) == (429, {'error': 'rate_limited'}, '600')
    assert len(relay.senders['fcm'].challenges) == 2
    # Another device is not affected.
    assert relay.challenge(vapid, token=OTHER_TOKEN).status_code == 202


def test_challenges_spend_the_register_source_bucket(clock, vapid):
    relay = Relay(clock=clock, register_rate=Rate(10, 60, 2))
    assert relay.challenge(vapid).status_code == 202
    assert relay.register(vapid).status_code == 201
    assert relay.challenge(vapid).status_code == 429


@pytest.mark.parametrize('fields', [{'proof': 'A' * 50}, {'token': 'short'}, {'app_id': 'com.other.app'}])
def test_challenge_validates_like_register_and_takes_no_proof(strict, vapid, fields):
    resp = strict.challenge(vapid, **fields)
    assert (resp.status_code, resp.get_json()) == (400, {'error': 'invalid_registration'})
    assert strict.senders['fcm'].challenges == []


def test_challenge_without_a_sender(vapid):
    resp = Relay(platforms=('fcm',)).challenge(vapid, platform='apns')
    assert (resp.status_code, resp.get_json()) == (503, {'error': 'platform_unavailable'})


@pytest.mark.parametrize('error, status, code, retry', [
    (DeadToken(), 410, 'token_unregistered', None),
    (Throttled(30), 429, 'rate_limited', '30'),
    (Transient(), 503, 'provider_unavailable', None),
    (RuntimeError('boom'), 503, 'provider_unavailable', None),
])
def test_challenge_delivery_errors(strict, vapid, error, status, code, retry):
    strict.senders['fcm'].error = error
    resp = strict.challenge(vapid)
    assert (resp.status_code, resp.get_json(), resp.headers.get('Retry-After')) == (status, {'error': code}, retry)


def test_proof_logs_never_carry_the_nonce_or_token(strict, vapid, caplog):
    caplog.set_level(logging.DEBUG, logger='push_relay')
    nonce = strict.nonce(vapid)
    strict.register(vapid, proof=nonce)
    strict.register(vapid, proof=nonce)
    assert caplog.records
    assert nonce not in caplog.text and FCM_TOKEN not in caplog.text


@pytest.mark.parametrize('raw, expected', [(None, False), ('', False), ('off', False), (' ON ', True),
                                           ('true', True), ('0', False), ('1', True)])
def test_require_token_proof_setting(raw, expected):
    env = {'RELAY_ORIGIN': 'https://relay.example', 'RELAY_SEAL_KEYS': seal_keys('k1'), 'ALLOWED_APP_IDS': APP_ID}
    if raw is not None:
        env['REQUIRE_TOKEN_PROOF'] = raw
    config = RelayConfig.from_env(env)
    assert config.require_token_proof is expected
    assert config.challenge_rate == Rate(6, 3600, 3)


def test_require_token_proof_must_be_a_switch():
    env = {'RELAY_ORIGIN': 'https://relay.example', 'RELAY_SEAL_KEYS': seal_keys('k1'),
           'ALLOWED_APP_IDS': APP_ID, 'REQUIRE_TOKEN_PROOF': 'yes please'}
    with pytest.raises(ValueError, match='REQUIRE_TOKEN_PROOF'):
        RelayConfig.from_env(env)
