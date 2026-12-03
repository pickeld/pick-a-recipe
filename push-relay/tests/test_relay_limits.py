import logging

import pytest

from limits import Limiter, Rate, source_keys
from relay_kit import Relay

# Many callers: IPv4 addresses, many /64s inside one /48, and many /48s.
JUNK_SOURCES = (
    [f'198.51.100.{i}' for i in range(1, 21)]
    + [f'2001:db8:1:{i:x}::1' for i in range(1, 21)]
    + [f'2001:db8:{i + 0x100:x}::1' for i in range(1, 21)]
)


def test_bucket_refills_and_reports_wait():
    now = [0.0]
    limiter = Limiter(Rate(60, 60, 2), clock=lambda: now[0])
    assert [limiter.take('a') for _ in range(3)] == [0, 0, 1]
    now[0] += 1.0
    assert limiter.take('a') == 0
    assert limiter.take('b') == 0


def test_bucket_map_evicts_the_least_recently_used_key_when_none_has_refilled():
    limiter = Limiter(Rate(1, 3600, 1), max_keys=3)
    for key in 'abc':
        limiter.take(key)
    limiter.take('a')
    limiter.take('d')
    assert len(limiter) == 3
    assert 'b' not in limiter and all(k in limiter for k in 'acd')


def test_eviction_drops_refilled_buckets_before_a_depleted_one():
    now = [0.0]
    limiter = Limiter(Rate(1, 60, 2), max_keys=3, clock=lambda: now[0])
    assert [limiter.take('a') for _ in range(2)] == [0, 0]
    limiter.take('b')
    limiter.take('c')
    now[0] = 61.0
    limiter.take('d')
    assert 'a' in limiter and 'd' in limiter
    assert 'b' not in limiter and 'c' not in limiter
    # 'a' kept its state: one token refilled, not a fresh burst of two.
    assert limiter.take('a') == 0
    assert limiter.take('a') > 0


@pytest.mark.parametrize('addr, keys', [
    ('203.0.113.7', ('203.0.113.7', None)),
    ('::ffff:203.0.113.7', ('203.0.113.7', None)),
    ('64:ff9b::cb00:7107', ('203.0.113.7', None)),
    ('64:ff9b::203.0.113.7', ('203.0.113.7', None)),
    ('64:ff9b:1::cb00:7107', ('64:ff9b:1::/64', '64:ff9b:1::/48')),
    ('2001:db8:1:2:aaaa::1', ('2001:db8:1:2::/64', '2001:db8:1::/48')),
    ('2001:db8:1:2:ffff:ffff:ffff:ffff', ('2001:db8:1:2::/64', '2001:db8:1::/48')),
    ('2001:db8:1:3::1', ('2001:db8:1:3::/64', '2001:db8:1::/48')),
    ('2001:db8:2::1', ('2001:db8:2::/64', '2001:db8:2::/48')),
    ('', ('unknown', None)),
    (None, ('unknown', None)),
    ('not an ip', ('unknown', None)),
])
def test_source_keys(addr, keys):
    assert source_keys(addr) == keys


def test_an_unparsable_remote_address_is_logged_at_debug(caplog):
    with caplog.at_level(logging.DEBUG):
        source_keys('unix:/run/relay.sock')
    assert [(r.levelno, r.getMessage()) for r in caplog.records] == [(logging.DEBUG, 'unparsable remote address')]


def test_source_limit_runs_first_on_every_route_and_spares_healthz(vapid):
    relay = Relay(source_rate=Rate(1, 3600, 2))
    assert relay.client.post('/nope').status_code == 404
    assert relay.client.post('/register', data=b'x' * 5000).status_code == 413
    for path in ('/nope', '/register'):
        resp = relay.client.post(path)
        assert (resp.status_code, resp.get_json()) == (429, {'error': 'rate_limited'})
        assert int(resp.headers['Retry-After']) > 0
    assert relay.client.get('/healthz').status_code == 200
    assert relay.register(vapid, ip='203.0.113.9').status_code == 201


def test_source_limit_covers_a_whole_ipv6_48():
    relay = Relay(source_rate=Rate(1, 3600, 2), source48_rate=Rate(1, 3600, 5))

    def codes(ip, n=1):
        return [relay.client.post('/nope', environ_base={'REMOTE_ADDR': ip}).status_code for _ in range(n)]

    assert codes('2001:db8:1:1::1', 10) == [404] * 2 + [429] * 8
    assert [codes(f'2001:db8:1:{i:x}::1')[0] for i in range(2, 6)] == [404] * 3 + [429]
    assert codes('2001:db8:2::1') == [404]


def test_registration_is_limited_per_64_and_per_48(vapid):
    relay = Relay(register_rate=Rate(10, 60, 5), register48_rate=Rate(10, 60, 8))
    codes = [relay.register(vapid, ip=f'2001:db8:0:1::{i:x}').status_code for i in range(1, 51)]
    assert codes == [201] * 5 + [429] * 45
    codes = [relay.register(vapid, ip=f'2001:db8:0:{i:x}::1').status_code for i in range(2, 6)]
    assert codes == [201] * 3 + [429]
    assert relay.register(vapid, ip='2001:db8:1::1').status_code == 201


def test_registrations_from_many_sources_cannot_refuse_another_source(vapid):
    # Valid registrations cost a caller nothing, so no budget may be shared:
    # every source spends its own allowance on valid ones first, then on junk.
    relay = Relay(register_rate=Rate(1, 3600, 2), register48_rate=Rate(1, 3600, 4))
    accepted = 0
    for ip in JUNK_SOURCES:
        accepted += sum(relay.register(vapid, ip=ip).status_code == 201 for _ in range(3))
        for raw in (b'junk', b'{}', relay.registration(vapid, token='bad')):
            relay.client.post('/register', data=raw, environ_base={'REMOTE_ADDR': ip})
    # 20 IPv4 sources and 20 /48s at 2 each, and 4 for the 20 /64s sharing one /48.
    assert accepted == 84
    codes = [relay.register(vapid, ip='203.0.113.9').status_code for _ in range(3)]
    assert codes == [201, 201, 429]


def test_forwarded_for_is_ignored_unless_a_proxy_is_trusted():
    relay = Relay(register_rate=Rate(1, 60, 1))
    spoof = {'X-Forwarded-For': '203.0.113.7'}
    assert relay.client.post('/register', data=b'{}', headers=spoof).status_code == 400
    assert relay.client.post('/register', data=b'{}', headers={'X-Forwarded-For': '1.2.3.4'}).status_code == 429
    proxied = Relay(register_rate=Rate(1, 60, 1), trusted_proxies=1)
    for ip in ('203.0.113.7', '203.0.113.8'):
        assert proxied.client.post('/register', data=b'{}', headers={'X-Forwarded-For': ip}).status_code == 400
