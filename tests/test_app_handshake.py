"""GET /api/app/handshake: what a native app checks before it shows anything.

Each auth mode needs its own interpreter, because AUTH_MODE is read when `app`
is imported. Every script turns push.is_available() into an error, since the
push flags must not depend on web push, and refuses network connections once
the app is imported, since OIDC discovery must stay lazy.
"""

import logging
import hashlib
import json
import os
import re
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'ui'))

import app_contract  # noqa: E402
from app_harness import result as _result, run as _run  # noqa: E402

CONTRACTS = os.path.join(ROOT, 'contracts')
APP_MODE_TS = os.path.join(ROOT, 'ui', 'frontend', 'src', 'lib', 'native', 'app-mode.ts')
PASSWORD = 'a properly long passphrase'
OIDC_ENV = {'AUTH_MODE': 'oidc', 'OIDC_ISSUER_URL': 'https://idp.example.test',
            'OIDC_CLIENT_ID': 'cid', 'OIDC_CLIENT_SECRET': 'secret'}

INDEX_ONE = b'<!doctype html><script src="/assets/index-Ab12Cd34.js"></script>'
INDEX_TWO = b'<!doctype html><script src="/assets/index-Xy98Zw76.js"></script>'
INDEX_OTHER = b'<!doctype html><title>second dist</title>'

IOS_UA = ('Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) PREFIX-q7Zk '
          'PickARecipeApp/26120300 (ios; bridge 1) SUFFIX-w3Jn')
ANDROID_UA = ('Mozilla/5.0 (Linux; Android 14; wv) PREFIX-q7Zk Chrome/120.0 '
              'PickARecipeApp/26120301 (android; bridge 2) SUFFIX-w3Jn')
INVALID_UAS = [
    'Mozilla/5.0 (iPhone) Mobile/15E148',
    'XPickARecipeApp/2612003 (ios; bridge 1)',
    'PickARecipeApp/2612003 (iOS; bridge 1)',
    'PickARecipeApp/2612003(ios; bridge 1)',
    'PickARecipeApp/26.12. (android; bridge 1)',
    'PickARecipeApp/2612003 (windows; bridge 1)',
    'PickARecipeApp/2612003 (ios; bridge)',
]
# Never reach the route (headers arrive latin-1 decoded), so only the pattern sees them.
NON_ASCII_UAS = [
    'PickARecipeApp/\u0661\u0662 (ios; bridge 1)',
    'PickARecipeApp/12 (android; bridge \uff13)',
]

_PREAMBLE = """
    import os, re, socket, tempfile, unittest
    import push
    import app as app_module
    from app import app

    def _refuse(*args, **kwargs):
        raise AssertionError('handshake must not call this')

    push.is_available = _refuse
    socket.socket.connect = _refuse
    discovery = []
    if app_module.oidc_client is not None:
        app_module.oidc_client.load_server_metadata = (
            lambda *a, **k: discovery.append(1) or _refuse())
    app.config['TESTING'] = True
    client = app.test_client()

    def snap(resp):
        return {'status': resp.status_code, 'json': resp.get_json(),
                'mimetype': resp.mimetype,
                'cache_control': resp.headers.getlist('Cache-Control'),
                'acao': resp.headers.get('Access-Control-Allow-Origin')}
"""

_FEATURES_SCRIPT = _PREAMBLE + """
    emit(handshake=snap(client.get('/api/app/handshake')), discovery=len(discovery))
"""

_LOCAL_SCRIPT = _PREAMBLE + f"""
    import database, passwords

    ORIGIN = {{'Origin': 'https://evil.example'}}
    out = {{'before': snap(client.get('/api/app/handshake', headers=ORIGIN)),
            'setup_required': client.get('/api/auth/status').get_json()['setup_required']}}
    database.claim_first_local_admin('alice', passwords.hash_password({PASSWORD!r}))
    out['after'] = snap(client.get('/api/app/handshake', headers=ORIGIN))
    preflight = client.options('/api/app/handshake', headers={{**ORIGIN,
        'Access-Control-Request-Method': 'GET'}})
    out['preflight_acao'] = preflight.headers.get('Access-Control-Allow-Origin')
    out['setup_done'] = not client.get('/api/auth/status').get_json()['setup_required']

    def build():
        return client.get('/api/app/handshake').get_json()['web_build']

    def write(path, data):
        with open(path, 'wb') as fh:
            fh.write(data)

    root = tempfile.mkdtemp()
    dist_a, dist_b = os.path.join(root, 'a'), os.path.join(root, 'b')
    os.makedirs(os.path.join(dist_a, 'assets'))
    os.makedirs(dist_b)
    index_a = os.path.join(dist_a, 'index.html')
    app_module.FRONTEND_DIST = dist_a
    builds = {{'missing': build()}}
    write(index_a, {INDEX_ONE!r})
    builds['created'] = build()
    write(os.path.join(dist_a, 'assets', 'index-Ab12Cd34.js'), b'console.log(2)')
    builds['asset_edit'] = build()
    # A rebuild keeps the length; its mtime moves on, as it would seconds later.
    before = os.stat(index_a).st_mtime_ns
    write(index_a, {INDEX_TWO!r})
    os.utime(index_a, ns=(before + 10**9, before + 10**9))
    builds['rewritten'] = build()
    write(os.path.join(dist_b, 'index.html'), {INDEX_OTHER!r})
    app_module.FRONTEND_DIST = dist_b
    builds['switched'] = build()
    os.remove(os.path.join(dist_b, 'index.html'))
    builds['removed'] = build()
    out['builds'] = builds

    tc = unittest.TestCase()
    logged = {{}}
    for ua in ({IOS_UA!r}, {ANDROID_UA!r}):
        with tc.assertLogs('app-handshake', 'DEBUG') as cm:
            status = client.get('/api/app/handshake', headers={{'User-Agent': ua}}).status_code
        logged[ua] = {{'status': status, 'messages': [r.getMessage() for r in cm.records],
                      'levels': [r.levelno for r in cm.records]}}
    quiet = {{}}
    for ua in {INVALID_UAS!r} + ['', None]:
        headers = {{}} if ua is None else {{'User-Agent': ua}}
        with tc.assertNoLogs('app-handshake', 'DEBUG'):
            quiet[repr(ua)] = client.get('/api/app/handshake', headers=headers).status_code
    pattern = app_module.APP_UA_PATTERN
    out.update(
        logged=logged, quiet=quiet, discovery=len(discovery),
        pattern=pattern.pattern, ascii=bool(pattern.flags & re.ASCII),
        non_ascii=[pattern.search(ua) is not None for ua in {NON_ASCII_UAS!r}],
        dotted=pattern.search('x PickARecipeApp/1.10.0 (android; bridge 1)').groups(),
    )
    emit(**out)
"""


def _read(name, mode='r'):
    with open(os.path.join(CONTRACTS, name), mode) as fh:
        return fh.read()


def _path_config_version():
    """The compiler's version over every served level, which the golden also carries."""
    api_level = json.loads(_read('bridge-contract.json'))['api_level']
    version, _ = app_contract.load_path_configs(app_contract.PARITY_YAML, api_level)
    golden = json.loads(_read(os.path.join('generated', 'path-config.json')))
    if golden['settings']['version'] != version:
        raise AssertionError('stale golden: run python scripts/export_path_config.py')
    return version


def _expected_compat():
    compat = json.loads(_read('app-compat.json'))
    return {
        'bridge_api': {'min': compat['bridge_api_min'],
                       'max': json.loads(_read('bridge-contract.json'))['api_level']},
        'min_app_build': compat['min_app_build'],
        'path_config_version': _path_config_version(),
    }


class _HandshakeAssertions(unittest.TestCase):
    def assert_same_shape(self, actual, expected, path='$'):
        """Same keys at every level and the same JSON type, so true is not 1."""
        self.assertIs(type(actual), type(expected), path)
        if isinstance(expected, dict):
            self.assertEqual(sorted(actual), sorted(expected), path)
            for key in expected:
                self.assert_same_shape(actual[key], expected[key], f'{path}.{key}')

    def assert_valid(self, snap):
        self.assertEqual(snap['status'], 200)
        self.assertEqual(snap['mimetype'], 'application/json')
        self.assertEqual(snap['cache_control'], ['no-store'])
        self.assertIsNone(snap['acao'])
        body = snap['json']
        self.assert_same_shape(body, json.loads(_read(os.path.join('fixtures', 'handshake.v1.json'))))
        self.assertEqual(body['schema'], 1)
        for key, value in _expected_compat().items():
            self.assertEqual(body[key], value, key)
        return body


class LocalModeTests(_HandshakeAssertions):
    @classmethod
    def setUpClass(cls):
        cls.res = _result(_run(_LOCAL_SCRIPT, JWT_SECRET_KEY='x' * 40, LOG_LEVEL='debug'))

    def test_open_before_and_after_first_run_setup(self):
        self.assertTrue(self.res['setup_required'])
        self.assertTrue(self.res['setup_done'])
        for name in ('before', 'after'):
            with self.subTest(name):
                features = self.assert_valid(self.res[name])['features']
                self.assertEqual(features, {'local_auth': True, 'oidc': False, 'mobile_auth': True,
                                            'push_relay': False, 'unifiedpush': False})
        # Requests carried an Origin header; a preflight gets no CORS grant either.
        self.assertIsNone(self.res['preflight_acao'])

    def test_web_build_follows_index_html(self):
        def digest(data):
            return hashlib.sha256(data).hexdigest()[:16]
        self.assertEqual(self.res['builds'], {
            'missing': 'dev',
            'created': digest(INDEX_ONE),
            'asset_edit': digest(INDEX_ONE),
            'rewritten': digest(INDEX_TWO),
            'switched': digest(INDEX_OTHER),
            'removed': 'dev',
        })

    def test_pattern_is_the_frontend_pattern(self):
        with open(APP_MODE_TS, encoding='utf-8') as fh:
            literal = re.search(r'^export const APP_UA_PATTERN = /(.+)/$', fh.read(), re.M)
        self.assertIsNotNone(literal, 'APP_UA_PATTERN literal not found in app-mode.ts')
        self.assertEqual(self.res['pattern'].encode(), literal.group(1).encode())
        self.assertTrue(self.res['ascii'])
        self.assertEqual(self.res['non_ascii'], [False] * len(NON_ASCII_UAS))
        self.assertEqual(self.res['dotted'], ['1.10.0', 'android', '1'])

    def test_app_user_agents_are_logged_without_the_rest_of_the_ua(self):
        expected = {IOS_UA: ('ios', '26120300', '1'), ANDROID_UA: ('android', '26120301', '2')}
        for ua, (platform, build, bridge) in expected.items():
            with self.subTest(platform):
                entry = self.res['logged'][ua]
                self.assertEqual(entry['status'], 200)
                self.assertEqual(len(entry['messages']), 1)
                self.assertEqual(entry['levels'], [logging.DEBUG])
                message = entry['messages'][0]
                for field in (f'platform={platform}', f'build={build}', f'bridge={bridge}'):
                    self.assertIn(field, message)
                for marker in ('PREFIX-q7Zk', 'SUFFIX-w3Jn', 'Mozilla', 'PickARecipeApp'):
                    self.assertNotIn(marker, message)

    def test_other_user_agents_are_answered_and_not_logged(self):
        self.assertEqual(self.res['quiet'], {repr(ua): 200 for ua in INVALID_UAS + ['', None]})


class FeatureFlagTests(_HandshakeAssertions):
    def features(self, **env):
        res = _result(_run(_FEATURES_SCRIPT, **env))
        self.assertEqual(res['discovery'], 0)
        return self.assert_valid(res['handshake'])['features']

    def test_configured_oidc_without_mobile_auth(self):
        self.assertEqual(self.features(**OIDC_ENV, JWT_SECRET_KEY=''), {
            'local_auth': False, 'oidc': True, 'mobile_auth': False,
            'push_relay': False, 'unifiedpush': False})

    def test_oidc_missing_configuration(self):
        self.assertEqual(self.features(AUTH_MODE='oidc', JWT_SECRET_KEY='x' * 40), {
            'local_auth': False, 'oidc': False, 'mobile_auth': True,
            'push_relay': False, 'unifiedpush': False})

    def test_local_without_jwt_secret(self):
        self.assertEqual(self.features(JWT_SECRET_KEY=''), {
            'local_auth': True, 'oidc': False, 'mobile_auth': False,
            'push_relay': False, 'unifiedpush': False})

    def test_push_defaults_advertise_nothing(self):
        res = _result(_run(_FEATURES_SCRIPT, PUSH_RELAY_ORIGINS='', PUSH_UNIFIEDPUSH='',
                           UNIFIEDPUSH_ORIGINS=''))
        body = self.assert_valid(res['handshake'])
        self.assertEqual((body['features']['push_relay'], body['features']['unifiedpush'],
                          body['push_relay_origins']), (False, False, []))

    def test_configured_push_transports_are_advertised(self):
        res = _result(_run(
            _FEATURES_SCRIPT,
            PUSH_RELAY_ORIGINS='https://Relay.example.com:443/, http://bad.example.com',
            PUSH_UNIFIEDPUSH='true', UNIFIEDPUSH_ORIGINS='https://ntfy.example.com',
        ))
        body = self.assert_valid(res['handshake'])
        self.assertTrue(body['features']['push_relay'])
        self.assertTrue(body['features']['unifiedpush'])
        self.assertEqual(body['push_relay_origins'], ['https://relay.example.com'])
        self.assertEqual(res['discovery'], 0)

    def test_unifiedpush_needs_its_switch(self):
        res = _result(_run(_FEATURES_SCRIPT, PUSH_UNIFIEDPUSH='',
                           UNIFIEDPUSH_ORIGINS='https://ntfy.example.com'))
        self.assertFalse(self.assert_valid(res['handshake'])['features']['unifiedpush'])


if __name__ == '__main__':
    unittest.main()
