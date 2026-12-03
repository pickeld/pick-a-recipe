import ipaddress
import logging

import pytest

from limits import Limiter, Rate, source_keys
from relay_kit import Relay, VapidKey, seal_keys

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
    proxied = Relay(register_rate=Rate(1, 60, 1), trusted_proxies=1,
                    trusted_proxy_ips=(ipaddress.ip_network('127.0.0.1'),))
    for ip in ('203.0.113.7', '203.0.113.8'):
        assert proxied.client.post('/register', data=b'{}', headers={'X-Forwarded-For': ip}).status_code == 400


def test_forwarded_for_counts_only_when_the_peer_is_a_trusted_proxy():
    relay = Relay(register_rate=Rate(1, 60, 1), trusted_proxies=2,
                  trusted_proxy_ips=(ipaddress.ip_network('192.168.127.251'),))

    def register(peer, forwarded):
        return relay.client.post('/register', data=b'{}', headers={'X-Forwarded-For': forwarded},
                                 environ_base={'REMOTE_ADDR': peer}).status_code

    # A LAN caller straight to the port: its header is ignored and it is its own source.
    assert register('192.168.127.50', '203.0.113.1, 10.0.0.1') == 400
    assert register('192.168.127.50', '203.0.113.2, 10.0.0.1') == 429
    # Through the proxy: the second entry from the right, whatever the client put before it.
    assert register('192.168.127.251', 'forged, 203.0.113.7, 10.0.0.9') == 400
    assert register('::ffff:192.168.127.251', 'other, 203.0.113.7, 10.0.0.8') == 429
    assert register('192.168.127.251', '203.0.113.1, 10.0.0.9') == 400
    assert register('192.168.127.251', '10.0.0.9') == 400
    assert register('192.168.127.251', '') == 429


def test_pushes_from_many_sources_cannot_refuse_another_senders_push(vapid):
    # Valid pushes, each source to its own device with its own VAPID key, then
    # junk: none of it may spend anything the victim's server needs.
    relay = Relay(source_rate=Rate(1, 3600, 8), source48_rate=Rate(1, 3600, 16),
                  device_rate=Rate(1, 3600, 6))
    victim = relay.path(vapid, ip='192.0.2.1')
    accepted = 0
    for i, ip in enumerate(JUNK_SOURCES):
        key = VapidKey()
        own = relay.path(key, token=f'{i:03d}' + 'a' * 40, ip=f'100.64.{i}.1')
        accepted += sum(relay.push(own, key, ip=ip).status_code == 201 for _ in range(3))
        for kwargs in (
            {'path': '/push/junk', 'vapid': vapid},
            {'path': victim, 'body': b'x' * 200, 'vapid': vapid},
            {'path': victim, 'vapid': VapidKey()},
            {'path': victim, 'auth': vapid.auth(aud='https://other.example')},
        ):
            relay.push(ip=ip, **kwargs)
    # Well past any shared burst: 3 per IPv4 source and per /48, and the
    # 20 /64s inside one /48 share its 16 requests.
    assert accepted > 100
    codes = [relay.push(victim, vapid, ip='203.0.113.9').status_code for _ in range(4)]
    assert codes == [201] * 4


def test_push_limits_per_device_and_per_vapid_key_with_retry_after():
    vapid = VapidKey()
    relay = Relay(device_rate=Rate(1, 60, 2))
    path = relay.path(vapid)
    assert [relay.push(path, vapid).status_code for _ in range(2)] == [201, 201]
    resp = relay.push(path, vapid)
    assert (resp.status_code, resp.get_json()) == (429, {'error': 'rate_limited'})
    assert resp.headers['Retry-After'] == '60'
    assert relay.push(relay.path(vapid, platform='apns'), vapid).status_code == 201

    relay = Relay(vapid_rate=Rate(1, 3600, 2))
    paths = [relay.path(vapid), relay.path(vapid, platform='apns'), relay.path(vapid, token='z' * 40)]
    assert [relay.push(p, vapid).status_code for p in paths[:2]] == [201, 201]
    resp = relay.push(paths[2], vapid)
    assert (resp.status_code, resp.headers['Retry-After']) == (429, '3600')
    other = VapidKey()
    assert relay.push(relay.path(other), other).status_code == 201


def test_a_vapid_key_at_its_limit_spends_nothing_from_the_device_budget(vapid):
    relay = Relay(vapid_rate=Rate(1, 3600, 1), device_rate=Rate(1, 3600, 2))
    other = VapidKey()
    mine, theirs = relay.path(vapid), relay.path(other)
    assert [relay.push(mine, vapid).status_code for _ in range(3)] == [201, 429, 429]
    assert [relay.push(theirs, other).status_code for _ in range(2)] == [201, 429]


def test_refused_pushes_do_not_spend_the_device_or_vapid_buckets(vapid):
    keys = seal_keys('k1')
    relay = Relay(keys=keys, platforms=('fcm',), device_rate=Rate(1, 60, 1), vapid_rate=Rate(1, 3600, 1))
    path = relay.path(vapid)
    apns_path = Relay(keys=keys).path(vapid, platform='apns')
    for _ in range(3):
        assert relay.push(path, VapidKey()).status_code == 403
        assert relay.push(apns_path, vapid).get_json() == {'error': 'platform_unavailable'}
    assert relay.push(path, vapid).status_code == 201
