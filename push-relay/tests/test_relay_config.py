import pytest

from relay import RelayConfig
from relay_kit import seal_keys


def _env(**overrides):
    env = {
        'RELAY_ORIGIN': 'https://relay.example',
        'RELAY_SEAL_KEYS': seal_keys('k1'),
        'ALLOWED_APP_IDS': 'com.pickarecipe.app',
    }
    env.update(overrides)
    return env


def test_config_from_env():
    config = RelayConfig.from_env(_env(ALLOWED_APP_IDS=' com.a.app, com.b.app ,'))
    assert config.origin == 'https://relay.example'
    assert config.seal_keys.primary == 'k1'
    assert config.allowed_app_ids == {'com.a.app', 'com.b.app'}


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
])
def test_invalid_settings_fail_fast_without_echoing_secrets(overrides):
    env = _env(**overrides)
    with pytest.raises(ValueError) as caught:
        RelayConfig.from_env(env)
    secret = env['RELAY_SEAL_KEYS'].split(':', 1)[-1]
    assert not secret or secret not in str(caught.value)
