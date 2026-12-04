import pytest

from limits import Holds, Limiter, Rate
from relay import DeadToken, RelayConfig, Throttled
from relay_kit import Relay, VapidKey, seal_keys

OTHER_TOKEN = 'eXamPle0000:APA91bH' + 'y' * 60


class Clock:
    def __init__(self, now=1_000_000.0):
        self.now = now

    def __call__(self):
        return self.now


def statuses(relay, path, vapid, n):
    return [relay.push(path, vapid).status_code for _ in range(n)]


def test_daily_device_cap_with_retry_after(vapid):
    relay = Relay(device_day_rate=Rate(500, 86400, 2))
    path = relay.path(vapid)
    assert statuses(relay, path, vapid, 2) == [201, 201]
    resp = relay.push(path, vapid)
    assert (resp.status_code, resp.get_json(), resp.headers['Retry-After']) == (429, {'error': 'rate_limited'}, '173')
    # Another device keeps its own cap.
    assert relay.push(relay.path(vapid, token=OTHER_TOKEN), vapid).status_code == 201


def test_daily_vapid_cap_spends_nothing_from_the_device(vapid):
    relay = Relay(vapid_day_rate=Rate(10_000, 86400, 1), device_day_rate=Rate(500, 86400, 1))
    path = relay.path(vapid)
    assert statuses(relay, path, vapid, 3) == [201, 429, 429]
    other = VapidKey()
    assert relay.push(relay.path(other), other).status_code == 429  # the device's one push is spent
    relay = Relay(vapid_day_rate=Rate(10_000, 86400, 1), device_day_rate=Rate(500, 86400, 2))
    path = relay.path(vapid)
    assert statuses(relay, path, vapid, 3) == [201, 429, 429]
    assert relay.push(relay.path(other), other).status_code == 201


def test_global_daily_cap_counts_only_accepted_sends(vapid):
    relay = Relay(global_day_rate=Rate(200_000, 86400, 2))
    path = relay.path(vapid)
    relay.senders['fcm'].error = DeadToken()
    assert statuses(relay, path, vapid, 5) == [410] * 5
    relay.senders['fcm'].error = None
    assert statuses(relay, path, vapid, 2) == [201, 201]
    other = VapidKey()
    resp = relay.push(relay.path(other, token=OTHER_TOKEN), other)
    assert (resp.status_code, resp.headers['Retry-After']) == (429, '1')
    assert len(relay.senders['fcm'].calls) == 2


def test_a_send_in_flight_holds_its_global_token(vapid):
    # A second push that arrives while the first is still with FCM must not see the
    # first one's token: otherwise concurrent sends could all pass the cap.
    relay = Relay(global_day_rate=Rate(200_000, 86400, 1))
    path = relay.path(vapid)
    other = VapidKey()
    other_path = relay.path(other, token=OTHER_TOKEN)
    fake = relay.senders['fcm']
    inner = []
    original = fake.send

    def send(device, ciphertext, options):
        if not inner:
            inner.append(relay.push(other_path, other).status_code)
        return original(device, ciphertext, options)

    fake.send = send
    assert relay.push(path, vapid).status_code == 201
    assert inner == [429]


def test_limiter_refund_gives_one_token_back():
    clock = Clock()
    limiter = Limiter(Rate(1, 86400, 2), clock=clock)
    assert [limiter.take('k'), limiter.take('k')] == [0, 0]
    assert limiter.take('k') > 0
    limiter.refund('k')
    assert limiter.take('k') == 0
    for _ in range(5):
        limiter.refund('k')
    assert [limiter.take('k'), limiter.take('k'), limiter.take('k') > 0] == [0, 0, True]  # capped at burst


def test_a_provider_429_holds_that_device_until_retry_after(vapid):
    clock = Clock()
    relay = Relay(clock=clock)
    path, other = relay.path(vapid), relay.path(vapid, token=OTHER_TOKEN)
    fake = relay.senders['fcm']
    fake.error = Throttled(120, upstream=True)
    assert relay.push(path, vapid).headers['Retry-After'] == '120'
    fake.error = None
    clock.now += 20
    resp = relay.push(path, vapid)
    assert (resp.status_code, resp.get_json(), resp.headers['Retry-After']) == (429, {'error': 'rate_limited'}, '100')
    assert relay.challenge(vapid).status_code == 429
    assert fake.calls == [] and fake.challenges == []
    assert relay.push(other, vapid).status_code == 201
    clock.now += 100
    assert relay.push(path, vapid).status_code == 201


def test_a_provider_429_on_a_challenge_holds_the_device(vapid):
    clock = Clock()
    relay = Relay(clock=clock)
    path = relay.path(vapid)
    relay.senders['fcm'].error = Throttled(30, upstream=True)
    assert relay.challenge(vapid).status_code == 429
    relay.senders['fcm'].error = None
    assert relay.push(path, vapid).status_code == 429
    clock.now += 30
    assert relay.push(path, vapid).status_code == 201


def test_the_relays_own_breaker_holds_no_device(vapid):
    relay = Relay()
    path = relay.path(vapid)
    relay.senders['fcm'].error = Throttled(30)
    assert relay.push(path, vapid).status_code == 429
    relay.senders['fcm'].error = None
    assert relay.push(path, vapid).status_code == 201


def test_holds_expire_and_stay_bounded():
    clock = Clock()
    holds = Holds(max_keys=2, clock=clock)
    holds.hold('a', 10)
    holds.hold('b', 5)
    holds.hold('c', 10)
    assert len(holds) == 2 and holds.wait('a') == 0 and holds.wait('c') == 10
    clock.now += 5
    assert holds.wait('b') == 0 and holds.wait('c') == 5
    clock.now += 5
    assert holds.wait('c') == 0 and len(holds) == 0


def test_limiter_wait_spends_nothing():
    clock = Clock()
    limiter = Limiter(Rate(1, 60, 1), clock=clock)
    assert limiter.wait('k') == 0 and limiter.wait('k') == 0
    assert limiter.take('k') == 0
    assert limiter.wait('k') == 60 and limiter.take('k') == 60


def test_daily_caps_defaults_and_overrides():
    env = {'RELAY_ORIGIN': 'https://relay.example', 'RELAY_SEAL_KEYS': seal_keys('k1'),
           'ALLOWED_APP_IDS': 'com.pickel.pickarecipe'}
    config = RelayConfig.from_env(env)
    assert (config.device_day_rate, config.vapid_day_rate, config.global_day_rate) == (
        Rate(500, 86400, 500), Rate(10_000, 86400, 10_000), Rate(200_000, 86400, 200_000))
    config = RelayConfig.from_env({**env, 'RATE_PUSH_DEVICE_PER_DAY': '50', 'RATE_PUSH_VAPID_PER_DAY': '60',
                                   'RATE_PUSH_GLOBAL_PER_DAY': '70'})
    assert (config.device_day_rate, config.vapid_day_rate, config.global_day_rate) == (
        Rate(50, 86400, 50), Rate(60, 86400, 60), Rate(70, 86400, 70))
    for name in ('RATE_PUSH_DEVICE_PER_DAY', 'RATE_PUSH_GLOBAL_PER_DAY'):
        with pytest.raises(ValueError):
            RelayConfig.from_env({**env, name: '0'})

