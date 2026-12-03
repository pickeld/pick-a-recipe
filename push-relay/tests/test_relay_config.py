import pytest

from limits import Rate
from relay import RelayConfig
from relay_kit import seal_keys


def _env(**overrides):
    env = {
        'RELAY_ORIGIN': 'https://relay.example',
        'RELAY_SEAL_KEYS': seal_keys('k1'),
        'ALLOWED_APP_IDS': 'com.pickel.pickarecipe',
    }
    env.update(overrides)
    return env


def test_config_from_env():
    config = RelayConfig.from_env(_env(ALLOWED_APP_IDS=' com.a.app, com.b.app ,'))
    assert config.origin == 'https://relay.example'
    assert config.seal_keys.primary == 'k1'
    assert config.allowed_app_ids == {'com.a.app', 'com.b.app'}


def test_rate_and_proxy_defaults_and_overrides():
    config = RelayConfig.from_env(_env())
    assert config.trusted_proxies == 0
    assert (config.source_rate, config.source48_rate) == (Rate(60, 60, 30), Rate(300, 60, 120))
    assert (config.register_rate, config.register48_rate) == (Rate(10, 60, 5), Rate(30, 60, 15))

    config = RelayConfig.from_env(_env(
        RATE_SOURCE_PER_MINUTE='50', RATE_SOURCE_48_BURST='40', RATE_REGISTER_BURST='2',
        RATE_REGISTER_48_PER_MINUTE='20', TRUSTED_PROXY_COUNT='1',
        TRUSTED_PROXY_IPS=' 192.168.127.251, 10.1.2.3/16 ,2001:db8::1,',
    ))
    assert (config.source_rate, config.source48_rate) == (Rate(50, 60, 30), Rate(300, 60, 40))
    assert (config.register_rate, config.register48_rate) == (Rate(10, 60, 2), Rate(20, 60, 15))
    assert config.trusted_proxies == 1
    assert [str(n) for n in config.trusted_proxy_ips] == ['192.168.127.251/32', '10.1.0.0/16', '2001:db8::1/128']
    assert not hasattr(config, 'register_global_rate')
    assert not hasattr(config, 'push_global_rate')


def test_push_rate_defaults_and_overrides():
    config = RelayConfig.from_env(_env())
    assert (config.device_rate, config.vapid_rate) == (Rate(30, 60, 10), Rate(1000, 3600, 30))
    config = RelayConfig.from_env(_env(
        RATE_PUSH_DEVICE_PER_MINUTE='12', RATE_PUSH_DEVICE_BURST='3',
        RATE_PUSH_VAPID_PER_HOUR='50', RATE_PUSH_VAPID_BURST='7',
    ))
    assert (config.device_rate, config.vapid_rate) == (Rate(12, 60, 3), Rate(50, 3600, 7))


@pytest.mark.parametrize('origin', [
    '', 'http://relay.example', 'https://relay.example/', 'https://relay.example:443',
    'https://relay.example:8443', 'https://Relay.example', 'https://user@relay.example',
    'https://relay.example/push', 'https://relay.example.', 'https://[::1]',
])
def test_origin_must_be_canonical_https(origin):
    with pytest.raises(ValueError):
        RelayConfig.from_env(_env(RELAY_ORIGIN=origin))


@pytest.mark.parametrize('overrides', [
    {'RELAY_SEAL_KEYS': ''},
    {'ALLOWED_APP_IDS': ''},
    {'ALLOWED_APP_IDS': ' , '},
    {'ALLOWED_APP_IDS': 'com.app,bad app'},
    {'RATE_SOURCE_BURST': '-1'},
    {'RATE_REGISTER_48_PER_MINUTE': '0'},
    {'TRUSTED_PROXY_COUNT': 'one'},
])
def test_invalid_settings_fail_fast_without_echoing_secrets(overrides):
    env = _env(**overrides)
    with pytest.raises(ValueError) as caught:
        RelayConfig.from_env(env)
    secret = env['RELAY_SEAL_KEYS'].split(':', 1)[-1]
    assert not secret or secret not in str(caught.value)


@pytest.mark.parametrize('overrides', [
    {'TRUSTED_PROXY_COUNT': '2'},
    {'TRUSTED_PROXY_COUNT': '2', 'TRUSTED_PROXY_IPS': ' , '},
    {'TRUSTED_PROXY_IPS': '192.168.127.251'},
    {'TRUSTED_PROXY_COUNT': '2', 'TRUSTED_PROXY_IPS': '192.168.127.251,npm.lan'},
    {'TRUSTED_PROXY_COUNT': '2', 'TRUSTED_PROXY_IPS': '192.168.127.300'},
    {'TRUSTED_PROXY_COUNT': '2', 'TRUSTED_PROXY_IPS': '10.0.0.0/33'},
])
def test_trusted_proxy_settings_are_checked_and_named(overrides):
    with pytest.raises(ValueError) as caught:
        RelayConfig.from_env(_env(**overrides))
    assert 'TRUSTED_PROXY_IPS' in str(caught.value)
    assert 'npm.lan' not in str(caught.value) and '300' not in str(caught.value)
