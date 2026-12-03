"""The server's mobile auth replies against the shared fixtures the apps test with.

contracts/fixtures/token-pair.v1.json, login-url.v1.json and
auth-callback.v1.json are read by the Kotlin tests as they are. These tests
check that the real endpoints still produce those shapes. Each scenario runs
in a fresh interpreter (app_harness), and replaces tokens, codes and nonces
with the fixtures' synthetic values before anything reaches this process.
"""

import json
import os
import sys
import textwrap
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'ui'))

from app_harness import result as _result, run as _run  # noqa: E402

FIXTURES = os.path.join(ROOT, 'contracts', 'fixtures')
SECRET = 'test-only-signing-key-of-adequate-length-0123456789'
OIDC = dict(AUTH_MODE='oidc', OIDC_ISSUER_URL='https://idp.example.test',
            OIDC_CLIENT_ID='synthetic-client', OIDC_CLIENT_SECRET='synthetic-secret',
            OIDC_USER_GROUP='pick-a-recipe-users')


def _fixture(name):
    with open(os.path.join(FIXTURES, name), encoding='utf-8') as f:
        return json.load(f)


# Shared by both interpreters: a token reply reduced to what may leave them.
_SHAPE = """
    def shape(resp):
        body = resp.get_json() or {}
        tokens = ('access_token', 'refresh_token', 'account_id')
        return {
            'status': resp.status_code,
            'cache': resp.headers.get('Cache-Control'),
            'types': {k: type(v).__name__ for k, v in body.items()},
            'nonempty': all(isinstance(body.get(k), str) and body[k] for k in tokens),
            'synthetic': {k: ('SYNTHETIC-' + k.split('_')[0]) if k in tokens else v
                          for k, v in body.items()},
        }
"""

_LOCAL = """
    import database, passwords
    from app import app

    app.config['TESTING'] = True
    PASSWORD = 'a properly long passphrase'
    database.claim_first_local_admin('boss', passwords.hash_password(PASSWORD))
    client = app.test_client()
    login = client.post('/api/mobile/auth/login', json={
        'username': 'boss', 'password': PASSWORD, 'platform': 'android',
        'device_label': 'SYNTHETIC device'})
    refresh = client.post('/api/mobile/auth/refresh', json={
        'refresh_token': login.get_json()['refresh_token']})
    emit(login=shape(login), refresh=shape(refresh))
"""

_OIDC = """
    import re
    from unittest import mock
    from urllib.parse import parse_qsl, urlencode, urlsplit
    import app as app_module
    from app import app

    app.config['TESTING'] = True
    VERIFIER = 'dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk'
    CHALLENGE = 'E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM'
    META = {'authorization_endpoint': 'https://idp.example.test/authorize',
            'token_endpoint': 'https://idp.example.test/token',
            'userinfo_endpoint': 'https://idp.example.test/userinfo'}
    MEMBER = {'sub': 'synthetic-sub', 'preferred_username': 'cook',
              'groups': ['pick-a-recipe-users']}
    OUTSIDER = {**MEMBER, 'groups': ['strangers']}

    class Reply:
        def __init__(self, payload):
            self.payload, self.status_code = payload, 200
        def json(self):
            return self.payload
        def raise_for_status(self):
            pass

    client = app.test_client()
    meta = mock.patch.object(app_module.oidc_client, 'load_server_metadata', return_value=META)

    def login_url():
        with meta:
            return client.get('/api/mobile/auth/login-url?' + urlencode({
                'redirect': 'par://auth/callback', 'code_challenge': CHALLENGE,
                'code_challenge_method': 'S256'}))

    def callback(state, userinfo=MEMBER, query='code=SYNTHETIC-idp-code'):
        with meta, \\
             mock.patch.object(app_module.requests, 'post',
                               return_value=Reply({'access_token': 'SYNTHETIC-idp'})), \\
             mock.patch.object(app_module.requests, 'get', return_value=Reply(userinfo)):
            return client.get(f'/auth/callback?{query}&state={state}')

    def redirect(resp, state):
        location = resp.headers.get('Location', '')
        # The prefix as sent: urlsplit would lowercase the scheme.
        prefix, _, rest = location.partition('?')
        query = parse_qsl(rest.partition('#')[0], keep_blank_values=True)
        values = dict(query)
        synthetic = {'code': 'SYNTHETIC-code', 'state': 's'}
        normal = urlencode([(k, synthetic.get(k, v)) for k, v in query])
        return {
            'status': resp.status_code,
            'cache': resp.headers.get('Cache-Control'),
            'uri': f'{prefix}?{normal}',
            'fragment': '#' in location,
            'state_matches': values.get('state') == state,
            # A JWT, not just 'eyJ', which a random code or state can contain.
            'tokens': any(t in location for t in ('access_token', 'refresh_token'))
                      or re.search(r'eyJ[\\w-]*\\.[\\w-]*\\.', location) is not None,
        }, values.get('code')

    start = login_url()
    body = start.get_json()
    state = body['state']
    browser = urlsplit(body['auth_url'])
    browser_states = [v for k, v in parse_qsl(browser.query) if k == 'state']
    leaks = [x for x in (VERIFIER, CHALLENGE, 'code_challenge', 'code_verifier', 'token')
             if x in body['auth_url']]

    success, code = redirect(callback(state), state)
    replay = callback(state)

    def exchange():
        return client.post('/api/mobile/auth/token', json={
            'code': code, 'code_verifier': VERIFIER, 'platform': 'android',
            'device_label': 'SYNTHETIC device'})

    first = exchange()
    second = exchange()

    error_state = login_url().get_json()['state']
    error, _ = redirect(callback(error_state, userinfo=OUTSIDER), error_state)

    emit(
        login_url={
            'status': start.status_code,
            'types': {k: type(v).__name__ for k, v in body.items()},
            'method': body.get('code_challenge_method'),
            'browser': f'{browser.scheme}://{browser.netloc}{browser.path}',
            'browser_states': len(browser_states),
            'state_matches': browser_states == [state],
            'fragment': '#' in body['auth_url'],
            'leaks': leaks,
        },
        success=success, error=error,
        replay={'status': replay.status_code, 'location': 'Location' in replay.headers},
        exchange=shape(first),
        second={'status': second.status_code, 'keys': sorted(second.get_json() or {}),
                'error': (second.get_json() or {}).get('error') == 'invalid_grant'},
    )
"""


def _run_script(script, **env):
    env.setdefault('JWT_SECRET_KEY', SECRET)
    return _result(_run(textwrap.dedent(_SHAPE) + textwrap.dedent(script), **env))


class TokenShape:
    def assertMatchesTokenFixture(self, reply):
        fixture = _fixture('token-pair.v1.json')
        self.assertEqual(reply['status'], 200)
        self.assertEqual(reply['cache'], 'no-store')
        self.assertTrue(reply['nonempty'])
        self.assertEqual(reply['types'], {k: type(v).__name__ for k, v in fixture.items()})
        self.assertEqual(reply['synthetic'], fixture)


class TestPasswordAndRefresh(TokenShape, unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.res = _run_script(_LOCAL, AUTH_MODE='local')

    def test_password_login_matches_the_token_fixture(self):
        self.assertMatchesTokenFixture(self.res['login'])

    def test_refresh_matches_the_token_fixture(self):
        self.assertMatchesTokenFixture(self.res['refresh'])


class TestBrowserSignIn(TokenShape, unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.res = _run_script(_OIDC, **OIDC)
        cls.callbacks = {row['uri']: row['expect'] for row in _fixture('auth-callback.v1.json')}

    def test_login_url_matches_the_fixture(self):
        fixture = _fixture('login-url.v1.json')
        reply = self.res['login_url']
        self.assertEqual(reply['status'], 200)
        self.assertEqual(reply['types'], {k: type(v).__name__ for k, v in fixture.items()})
        self.assertEqual(reply['method'], 'S256')
        self.assertEqual(reply['browser'], 'https://idp.example.test/authorize')
        self.assertEqual(reply['browser_states'], 1)
        self.assertTrue(reply['state_matches'])
        self.assertFalse(reply['fragment'])
        self.assertEqual(reply['leaks'], [])

    def assertAppRedirect(self, reply, kind):
        self.assertEqual(reply['status'], 302)
        self.assertEqual(reply['cache'], 'no-store')
        self.assertFalse(reply['fragment'])
        self.assertFalse(reply['tokens'])
        self.assertTrue(reply['state_matches'])
        self.assertIn(reply['uri'], self.callbacks)
        self.assertEqual(self.callbacks[reply['uri']]['kind'], kind)

    def test_success_redirect_is_a_fixture_row(self):
        self.assertAppRedirect(self.res['success'], 'code')
        self.assertEqual(self.res['success']['uri'],
                         'par://auth/callback?code=SYNTHETIC-code&state=s')

    def test_out_of_group_redirect_is_a_fixture_row(self):
        self.assertAppRedirect(self.res['error'], 'error')
        self.assertEqual(self.res['error']['uri'],
                         'par://auth/callback?error=not_authorized&state=s')

    def test_exchange_with_the_rfc_verifier_matches_the_token_fixture(self):
        self.assertMatchesTokenFixture(self.res['exchange'])

    def test_a_second_exchange_is_refused(self):
        self.assertEqual(self.res['second'], {'status': 400, 'keys': ['error'], 'error': True})

    def test_a_replayed_state_is_not_another_app_redirect(self):
        self.assertEqual(self.res['replay'], {'status': 400, 'location': False})


if __name__ == '__main__':
    unittest.main()
