"""Tests for mobile JWT authentication (Wave 1 of the Android app plan).

Covers:
- JWT infrastructure (issue/verify, type separation, expiry)
- GET /api/mobile/auth/login-url
- Mobile OIDC callback branch issuing a deep-link redirect
- POST /api/mobile/auth/refresh
- GET /api/mobile/me
- Dual-auth: Bearer tokens accepted on existing protected endpoints
- PKCE app sign-in: login-url challenge, callback code, POST /api/mobile/auth/token
"""

import contextlib
import hashlib
import http.client
import io
import json
import logging
import os
import re
import secrets
import sqlite3
import sys
import tempfile
import threading
import types
import unittest
from unittest import mock
from urllib.parse import parse_qs, parse_qsl, urlencode, urlsplit

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, 'ui'))

_test_dir = tempfile.mkdtemp()
os.environ['DATA_DIR'] = _test_dir
# Explicit: app-based sign-in goes through the identity provider, which is only
# registered in oidc mode. Relying on the default would tie these tests to
# whatever that default happens to be.
os.environ['AUTH_MODE'] = 'oidc'
os.environ.setdefault('JWT_SECRET_KEY', 'unit-test-secret-key')
os.environ['OIDC_CLIENT_ID'] = 'test-client-id'
os.environ['OIDC_CLIENT_SECRET'] = 'test-client-secret'
os.environ['OIDC_ISSUER_URL'] = 'https://auth.example.test/application/o/pick-a-recipe'

_META = {
    'authorization_endpoint': 'https://auth.example.test/authorize',
    'token_endpoint': 'https://auth.example.test/token',
    'userinfo_endpoint': 'https://auth.example.test/userinfo',
    'end_session_endpoint': 'https://auth.example.test/logout',
}

_USERINFO = {
    'sub': 'mobile-sub-1',
    'preferred_username': 'mobile_user',
    'email': 'mobile@example.com',
    'name': 'Mobile User',
    'groups': ['pick-a-recipe-users'],
}

# RFC 7636 Appendix B.
_RFC_VERIFIER = 'dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk'
_RFC_CHALLENGE = 'E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM'
_IDP_TOKEN = {'access_token': 'idp-access-token', 'token_type': 'Bearer'}


class _FakeResponse:
    def __init__(self, payload, status_code=200):
        self._payload = payload
        self.status_code = status_code

    def json(self):
        return self._payload

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f'HTTP {self.status_code}')


class MobileAuthTestCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from database import init_db
        init_db()
        import app as app_module
        cls.app_module = app_module
        cls.mobile_auth = app_module.mobile_auth
        app_module.app.config['TESTING'] = True
        cls.factory = app_module.app.test_client

    def _client(self):
        return self.factory()

    def _issue_pair(self, username='bearer_user'):
        from database import upsert_oidc_user, get_user
        user = get_user(username) or upsert_oidc_user(
            sub=f'{username}-sub', username=username,
            email=f'{username}@example.com', name=username.title(),
            avatar_url=None, is_admin=False,
        )
        return self.mobile_auth.start_family(username, user_id=user['id'])


class TestJwtInfrastructure(MobileAuthTestCase):
    def test_issue_and_decode_access(self):
        pair = self._issue_pair()
        payload = self.mobile_auth.decode_token(pair['access_token'], expected_type='access')
        self.assertEqual(payload['sub'], 'bearer_user')

    def test_refresh_token_rejected_as_access(self):
        pair = self._issue_pair()
        self.assertIsNone(self.mobile_auth.decode_token(pair['refresh_token'], expected_type='access'))

    def _access_expired_by(self, seconds: int) -> str:
        original = self.mobile_auth.ACCESS_TTL_SECONDS
        self.mobile_auth.ACCESS_TTL_SECONDS = -seconds
        try:
            return self._issue_pair()['access_token']
        finally:
            self.mobile_auth.ACCESS_TTL_SECONDS = original

    def test_expired_token_rejected(self):
        self.assertIsNone(self.mobile_auth.decode_token(
            self._access_expired_by(60), expected_type='access'))

    def test_clock_skew_within_the_leeway_is_tolerated(self):
        self.assertIsNotNone(self.mobile_auth.decode_token(
            self._access_expired_by(10), expected_type='access'))

    def test_tampered_signature_rejected(self):
        pair = self._issue_pair()
        tampered = pair['access_token'][:-3] + ('aaa' if not pair['access_token'].endswith('aaa') else 'bbb')
        self.assertIsNone(self.mobile_auth.decode_token(tampered, expected_type='access'))

    def test_garbage_rejected(self):
        self.assertIsNone(self.mobile_auth.decode_token('not-a-jwt', expected_type='access'))


class TestMobileEndpoints(MobileAuthTestCase):
    def test_login_url_shape(self):
        client = self._client()
        with mock.patch.object(self.app_module.oidc_client, 'load_server_metadata', return_value=_META):
            resp = client.get('/api/mobile/auth/login-url?' + urlencode({
                'redirect': 'par://auth/callback', 'code_challenge': _RFC_CHALLENGE,
                'code_challenge_method': 'S256'}))
        self.assertEqual(resp.status_code, 200)
        body = resp.get_json()
        self.assertIn(_META['authorization_endpoint'], body['auth_url'])
        self.assertIn('state=', body['auth_url'])
        self.assertIn('client_id=test-client-id', body['auth_url'])
        self.assertEqual(parse_qs(urlsplit(body['auth_url']).query)['state'], [body['state']])
        self.assertEqual(sorted(body), ['auth_url', 'code_challenge_method', 'state'])

    def test_login_url_rejects_foreign_scheme(self):
        client = self._client()
        resp = client.get('/api/mobile/auth/login-url?' + urlencode({
            'redirect': 'pap://auth/callback', 'code_challenge': _RFC_CHALLENGE,
            'code_challenge_method': 'S256'}))
        self.assertEqual(resp.status_code, 400)

    def test_refresh_happy_path(self):
        client = self._client()
        pair = self._issue_pair()
        resp = client.post('/api/mobile/auth/refresh', json={'refresh_token': pair['refresh_token']})
        self.assertEqual(resp.status_code, 200)
        body = resp.get_json()
        self.assertIn('access_token', body)
        self.assertIsNotNone(
            self.mobile_auth.decode_token(body['access_token'], expected_type='access'))

    def test_refresh_with_garbage_returns_401(self):
        client = self._client()
        resp = client.post('/api/mobile/auth/refresh', json={'refresh_token': 'garbage'})
        self.assertEqual(resp.status_code, 401)

    def test_me_requires_credentials(self):
        client = self._client()
        resp = client.get('/api/mobile/me')
        self.assertEqual(resp.status_code, 401)

    def test_me_with_bearer(self):
        client = self._client()
        pair = self._issue_pair()
        resp = client.get('/api/mobile/me', headers={'Authorization': f"Bearer {pair['access_token']}"})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.get_json().get('username'), 'bearer_user')

    def test_dual_auth_jobs_list_with_bearer(self):
        client = self._client()
        pair = self._issue_pair()
        resp = client.get('/api/jobs', headers={'Authorization': f"Bearer {pair['access_token']}"})
        self.assertEqual(resp.status_code, 200)

    def test_refresh_token_not_accepted_as_bearer_on_api(self):
        client = self._client()
        pair = self._issue_pair()
        resp = client.get('/api/jobs', headers={'Authorization': f"Bearer {pair['refresh_token']}"})
        self.assertEqual(resp.status_code, 401)


def _save_nonce(redirect='par://auth/callback', code_challenge=_RFC_CHALLENGE):
    """Save a nonce; `code_challenge=None` stands in for one saved before PKCE was required."""
    from database import save_mobile_nonce
    nonce = secrets.token_urlsafe(32)
    assert save_mobile_nonce(nonce, redirect, code_challenge=code_challenge)
    return nonce


def _nonce_count():
    from database import get_db
    with get_db() as conn:
        return conn.execute('SELECT COUNT(*) FROM mobile_auth_nonces').fetchone()[0]


class TestLoginUrlPkce(MobileAuthTestCase):
    def _login_url(self, query):
        with mock.patch.object(self.app_module.oidc_client, 'load_server_metadata',
                               return_value=_META):
            return self._client().get(f'/api/mobile/auth/login-url?{query}')

    def test_challenge_is_stored_and_acknowledged(self):
        resp = self._login_url(urlencode({
            'redirect': 'par://auth/callback', 'code_challenge': _RFC_CHALLENGE,
            'code_challenge_method': 'S256'}))
        self.assertEqual(resp.status_code, 200)
        body = resp.get_json()
        self.assertEqual(body['code_challenge_method'], 'S256')
        self.assertEqual(sorted(body), ['auth_url', 'code_challenge_method', 'state'])
        query = parse_qs(urlsplit(body['auth_url']).query)
        self.assertEqual(query['state'], [body['state']])
        # The provider never sees the app's PKCE parameters.
        self.assertNotIn('code_challenge', query)
        self.assertNotIn('code_challenge_method', query)
        self.assertNotIn(_RFC_CHALLENGE, body['auth_url'])
        from database import consume_mobile_nonce
        self.assertEqual(consume_mobile_nonce(body['state']), {
            'redirect_uri': 'par://auth/callback', 'code_challenge': _RFC_CHALLENGE})

    def test_a_challenge_is_required(self):
        """An app from before PKCE sends none, and is told to update."""
        before = _nonce_count()
        resp = self._login_url('redirect=par://auth/callback')
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(resp.get_json(), {
            'error': 'Single sign-on needs a newer version of the app. Please update it.'})
        self.assertEqual(_nonce_count(), before)

    def test_invalid_pkce_parameters_are_rejected(self):
        base = [('redirect', 'par://auth/callback')]
        cases = {
            'short': [('code_challenge', _RFC_CHALLENGE[:-1]), ('code_challenge_method', 'S256')],
            'long': [('code_challenge', _RFC_CHALLENGE + 'A'), ('code_challenge_method', 'S256')],
            'charset': [('code_challenge', _RFC_CHALLENGE[:-1] + '+'),
                        ('code_challenge_method', 'S256')],
            'padded': [('code_challenge', _RFC_CHALLENGE[:-1] + '='),
                       ('code_challenge_method', 'S256')],
            'empty': [('code_challenge', ''), ('code_challenge_method', 'S256')],
            'no method': [('code_challenge', _RFC_CHALLENGE)],
            'empty method': [('code_challenge', _RFC_CHALLENGE), ('code_challenge_method', '')],
            'method only': [('code_challenge_method', 'S256')],
            'plain': [('code_challenge', _RFC_CHALLENGE), ('code_challenge_method', 'plain')],
            'lowercase': [('code_challenge', _RFC_CHALLENGE), ('code_challenge_method', 's256')],
            'repeated challenge': [('code_challenge', _RFC_CHALLENGE),
                                   ('code_challenge', _RFC_CHALLENGE),
                                   ('code_challenge_method', 'S256')],
            'repeated method': [('code_challenge', _RFC_CHALLENGE),
                                ('code_challenge_method', 'S256'),
                                ('code_challenge_method', 'S256')],
        }
        before = _nonce_count()
        for name, params in cases.items():
            with self.subTest(name):
                resp = self._login_url(urlencode(base + params))
                self.assertEqual(resp.status_code, 400)
                self.assertIn('code_challenge_method=S256', resp.get_json()['error'])
        self.assertEqual(_nonce_count(), before)

    def test_only_the_exact_callback_uri_is_allowed(self):
        for redirect in ('par://other/callback', 'par://auth/other', 'par://auth/callback/',
                         'par://auth/callback?', 'par://auth/callback#',
                         'par://auth/callback?x=1', 'par://auth/callback#x',
                         'par://auth:443/callback', 'par://u@auth/callback',
                         'par://.auth/callback', 'par:auth/callback', 'PAR://auth/callback',
                         'https://auth/callback', ''):
            with self.subTest(redirect=redirect):
                resp = self._login_url(urlencode({
                    'redirect': redirect, 'code_challenge': _RFC_CHALLENGE,
                    'code_challenge_method': 'S256'}))
                self.assertEqual(resp.status_code, 400)
                self.assertEqual(resp.get_json(),
                                 {'error': 'redirect must use an allowed app scheme'})


class TestMobileCallback(MobileAuthTestCase):
    def _save_nonce(self, redirect='par://auth/callback', code_challenge=_RFC_CHALLENGE):
        return _save_nonce(redirect, code_challenge=code_challenge)

    def test_persisted_nonce_with_disallowed_target_is_rejected(self):
        """A nonce saved before the exact check must not redirect anywhere."""
        client = self._client()
        for challenge in (_RFC_CHALLENGE, None):
            with self.subTest(challenge=challenge):
                nonce = self._save_nonce('par://evil.example/callback', challenge)
                with mock.patch.object(self.app_module.requests, 'post') as post:
                    resp = client.get(f'/auth/callback?code=real-code&state={nonce}')
                self.assertEqual(resp.status_code, 400)
                self.assertNotIn('Location', resp.headers)
                post.assert_not_called()

    def test_nonce_without_challenge_is_refused_before_the_provider(self):
        """A nonce saved before PKCE was required gets no code, family or token."""
        for query in ('code=real-code', 'error=access_denied', 'error=%3Cscript%3E', ''):
            with self.subTest(query=query):
                nonce = self._save_nonce(code_challenge=None)
                before = _family_count('mobile_user')
                stdout = io.StringIO()
                with contextlib.redirect_stdout(stdout), \
                     mock.patch.object(self.app_module.oidc_client,
                                       'load_server_metadata') as discovery, \
                     mock.patch.object(self.app_module.requests, 'post') as post, \
                     mock.patch.object(self.app_module.requests, 'get') as get, \
                     mock.patch.object(self.mobile_auth, 'start_family') as start_family, \
                     mock.patch.object(self.app_module.app_login_codes, 'issue') as issue:
                    resp = self._client().get(f'/auth/callback?{query}&state={nonce}')
                self.assertEqual(resp.status_code, 302)
                self.assertEqual(resp.headers['Location'],
                                 f'par://auth/callback?error=invalid_request&state={nonce}')
                self.assertEqual(resp.headers.get('Cache-Control'), 'no-store')
                for called in (discovery, post, get, start_family, issue):
                    called.assert_not_called()
                self.assertEqual(_family_count('mobile_user'), before)
                # The PKCE guard refused it, not some later check.
                self.assertIn('without a PKCE challenge', stdout.getvalue())
                self.assertNotIn(nonce, stdout.getvalue())
                # Spent all the same: a replay is the usual JSON 400.
                replay = self._client().get(f'/auth/callback?{query}&state={nonce}')
                self.assertEqual(replay.status_code, 400)

    def test_idp_error_travels_back_over_the_deep_link(self):
        """An error during app sign-in must not land on the web login page.

        Redirecting to /login would leave the user stranded in a browser while
        the app waits indefinitely, having been told nothing.
        """
        client = self._client()
        nonce = self._save_nonce()
        resp = client.get(f'/auth/callback?error=access_denied&state={nonce}')
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(
            resp.headers['Location'],
            f'par://auth/callback?error=access_denied&state={nonce}',
        )
        self.assertEqual(resp.headers.get('Cache-Control'), 'no-store')

    def test_unrecognised_idp_error_is_not_reflected(self):
        """Only RFC 6749 codes pass through; anything else is reported generically."""
        client = self._client()
        nonce = self._save_nonce()
        resp = client.get(
            f'/auth/callback?error=%3Cscript%3Ealert(1)%3C/script%3E&state={nonce}'
        )
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(
            resp.headers['Location'],
            f'par://auth/callback?error=server_error&state={nonce}',
        )
        self.assertEqual(resp.headers.get('Cache-Control'), 'no-store')

    def test_web_flow_errors_still_flash_and_redirect(self):
        """The browser flow keeps its existing behaviour when there is no nonce."""
        client = self._client()
        resp = client.get('/auth/callback?error=access_denied&state=not-a-nonce')
        self.assertEqual(resp.status_code, 302)
        self.assertIn('/login', resp.headers['Location'])

    def test_nonce_is_single_use(self):
        client = self._client()
        nonce = self._save_nonce()
        token_payload = {'access_token': 'idp-access-token', 'token_type': 'Bearer'}
        with mock.patch.object(self.app_module.requests, 'post', return_value=_FakeResponse(token_payload)), \
             mock.patch.object(self.app_module.requests, 'get', return_value=_FakeResponse(_USERINFO)):
            first = client.get(f'/auth/callback?code=real-code&state={nonce}')
        self.assertEqual(first.status_code, 302)
        second = client.get(f'/auth/callback?code=real-code&state={nonce}')
        self.assertEqual(second.status_code, 400)

    def test_unknown_state_falls_through_to_web_flow_error(self):
        client = self._client()
        token_payload = {'access_token': 'x'}
        with mock.patch.object(self.app_module.requests, 'post', return_value=_FakeResponse(token_payload)):
            resp = client.get('/auth/callback?code=x&state=not-a-nonce')
        self.assertEqual(resp.status_code, 302)
        self.assertFalse(resp.headers['Location'].startswith('par://'))


def _family_count(username):
    from database import get_db
    with get_db() as conn:
        return conn.execute(
            'SELECT COUNT(DISTINCT family_id) FROM mobile_refresh_tokens WHERE username = ?',
            (username,)).fetchone()[0]


class PkceTestCase(MobileAuthTestCase):
    def _callback(self, query, *, meta=None, token=_IDP_TOKEN, userinfo=_USERINFO,
                  token_status=200, userinfo_status=200):
        meta = meta or {'return_value': _META}
        with mock.patch.object(self.app_module.oidc_client, 'load_server_metadata', **meta), \
             mock.patch.object(self.app_module.requests, 'post',
                               return_value=_FakeResponse(token, token_status)), \
             mock.patch.object(self.app_module.requests, 'get',
                               return_value=_FakeResponse(userinfo, userinfo_status)):
            return self._client().get(f'/auth/callback?{query}')

    def _app_code(self, userinfo=_USERINFO, challenge=_RFC_CHALLENGE):
        nonce = _save_nonce(code_challenge=challenge)
        resp = self._callback(f'code=idp-code&state={nonce}',
                              userinfo=userinfo)
        self.assertEqual(resp.status_code, 302)
        return dict(parse_qsl(urlsplit(resp.headers['Location']).query))['code']

    def _exchange(self, code, verifier=_RFC_VERIFIER, **extra):
        return self._client().post('/api/mobile/auth/token', json={
            'code': code, 'code_verifier': verifier, **extra})

    def _user(self, username):
        from database import get_user, upsert_oidc_user
        return get_user(username) or upsert_oidc_user(
            sub=f'{username}-sub', username=username, email=None, name=None,
            avatar_url=None, is_admin=False)


class TestPkceCallback(PkceTestCase):
    def assertNoTokens(self, location):
        for leak in ('#', 'access_token', 'refresh_token'):
            self.assertNotIn(leak, location)
        # A JWT's shape (base64url never contains '.'), not the bare 'eyJ'
        # substring, which a random 43-character code or state can contain.
        self.assertIsNone(re.search(r'eyJ[\w-]*\.[\w-]*\.', location))
        keys = {k for k, _ in parse_qsl(urlsplit(location).query)}
        self.assertLessEqual(keys, {'code', 'error', 'state'})

    def test_success_sends_a_code_and_opens_no_family(self):
        nonce = _save_nonce(code_challenge=_RFC_CHALLENGE)
        before = _family_count('mobile_user')
        resp = self._callback(f'code=idp-code&state={nonce}')
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(resp.headers.get('Cache-Control'), 'no-store')
        location = resp.headers['Location']
        self.assertNoTokens(location)
        parts = urlsplit(location)
        self.assertEqual((parts.scheme, parts.netloc, parts.path, parts.fragment),
                         ('par', 'auth', '/callback', ''))
        query = parse_qsl(parts.query, keep_blank_values=True)
        self.assertEqual([key for key, _ in query], ['code', 'state'])
        self.assertEqual(query[1][1], nonce)
        self.assertRegex(query[0][1], r'^[A-Za-z0-9_-]{43}$')
        self.assertEqual(_family_count('mobile_user'), before)

    def test_every_failure_goes_back_in_the_query(self):
        no_sub = {k: v for k, v in _USERINFO.items() if k != 'sub'}
        outsider = {**_USERINFO, 'groups': ['strangers']}
        cases = {
            'missing code': ('', {}, 'invalid_request'),
            'discovery': ('code=c', {'meta': {'side_effect': RuntimeError('SYNTH-DISCOVERY')}},
                          'server_misconfigured'),
            'exchange': ('code=c', {'token_status': 500}, 'token_exchange_failed'),
            'userinfo': ('code=c', {'userinfo_status': 500}, 'token_exchange_failed'),
            'no idp token': ('code=c', {'token': {}}, 'invalid_grant'),
            'no subject': ('code=c', {'userinfo': no_sub}, 'invalid_identity'),
            'group': ('code=c', {'userinfo': outsider}, 'not_authorized'),
            'idp error': ('error=access_denied', {}, 'access_denied'),
            'odd idp error': ('error=%3Cscript%3E', {}, 'server_error'),
        }
        for name, (query, kwargs, error) in cases.items():
            with self.subTest(name):
                nonce = _save_nonce(code_challenge=_RFC_CHALLENGE)
                stdout = io.StringIO()
                with contextlib.redirect_stdout(stdout):
                    resp = self._callback(f'{query}&state={nonce}', **kwargs)
                for secret in ('SYNTH', _USERINFO['sub'], 'strangers', nonce):
                    self.assertNotIn(secret, stdout.getvalue())
                self.assertEqual(resp.status_code, 302)
                self.assertEqual(resp.headers['Location'],
                                 f'par://auth/callback?error={error}&state={nonce}')
                self.assertEqual(resp.headers.get('Cache-Control'), 'no-store')
                self.assertNoTokens(resp.headers['Location'])

    def test_code_storage_failure_goes_back_in_the_query(self):
        nonce = _save_nonce(code_challenge=_RFC_CHALLENGE)
        with mock.patch.object(self.app_module.app_login_codes, 'issue',
                               side_effect=sqlite3.OperationalError('SYNTH-DB')):
            resp = self._callback(f'code=c&state={nonce}')
        self.assertEqual(resp.headers['Location'],
                         f'par://auth/callback?error=server_error&state={nonce}')
        self.assertEqual(resp.headers.get('Cache-Control'), 'no-store')

    def test_disabled_mobile_auth_goes_back_in_the_query(self):
        nonce = _save_nonce(code_challenge=_RFC_CHALLENGE)
        with mock.patch.object(self.mobile_auth, 'mobile_auth_enabled', return_value=False):
            resp = self._callback(f'code=c&state={nonce}')
        self.assertEqual(resp.headers['Location'],
                         f'par://auth/callback?error=server_misconfigured&state={nonce}')

    def test_pkce_nonce_is_single_use(self):
        nonce = _save_nonce(code_challenge=_RFC_CHALLENGE)
        self.assertEqual(self._callback(f'code=c&state={nonce}').status_code, 302)
        self.assertEqual(self._callback(f'code=c&state={nonce}').status_code, 400)

    def test_no_callback_location_carries_a_token(self):
        paths = {
            'success': ('code=c', {}),
            'missing code': ('', {}),
            'idp error': ('error=access_denied', {}),
            'odd idp error': ('error=%3Cscript%3E', {}),
            'discovery': ('code=c', {'meta': {'side_effect': RuntimeError('discovery')}}),
            'exchange': ('code=c', {'token_status': 500}),
            'no idp token': ('code=c', {'token': {}}),
            'group': ('code=c', {'userinfo': {**_USERINFO, 'groups': ['strangers']}}),
        }
        for challenge in (_RFC_CHALLENGE, None):
            for name, (query, kwargs) in paths.items():
                with self.subTest(name, challenge=challenge):
                    nonce = _save_nonce(code_challenge=challenge)
                    resp = self._callback(f'{query}&state={nonce}', **kwargs)
                    self.assertEqual(resp.status_code, 302)
                    self.assertNoTokens(resp.headers['Location'])
                    replay = self._callback(f'{query}&state={nonce}', **kwargs)
                    self.assertNotIn('Location', replay.headers)


class TestCodeExchange(PkceTestCase):
    def test_rfc7636_vector(self):
        self.assertEqual(self.app_module._s256_challenge(_RFC_VERIFIER), _RFC_CHALLENGE)

    def test_end_to_end_sign_in(self):
        client = self._client()
        verifier = secrets.token_urlsafe(48)
        challenge = self.app_module._s256_challenge(verifier)
        with mock.patch.object(self.app_module.oidc_client, 'load_server_metadata',
                               return_value=_META):
            start = client.get('/api/mobile/auth/login-url?' + urlencode({
                'redirect': 'par://auth/callback', 'code_challenge': challenge,
                'code_challenge_method': 'S256'})).get_json()
        before = _family_count('mobile_user')
        callback = self._callback(f"code=idp-code&state={start['state']}")
        code = dict(parse_qsl(urlsplit(callback.headers['Location']).query))['code']
        self.assertEqual(_family_count('mobile_user'), before)

        resp = self._exchange(code, verifier, device_label='Pixel 9', platform='android')
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.headers.get('Cache-Control'), 'no-store')
        pair = resp.get_json()
        self.assertEqual(sorted(pair),
                         ['access_token', 'account_id', 'expires_in', 'refresh_token', 'token_type'])
        self.assertEqual(_family_count('mobile_user'), before + 1)
        jti = self.mobile_auth.decode_token(pair['refresh_token'], expected_type='refresh')['jti']
        from database import get_db
        with get_db() as conn:
            row = conn.execute('SELECT device_label, platform FROM mobile_refresh_tokens '
                               'WHERE jti = ?', (jti,)).fetchone()
        self.assertEqual(tuple(row), ('Pixel 9', 'android'))
        me = client.get('/api/mobile/me',
                        headers={'Authorization': f"Bearer {pair['access_token']}"})
        self.assertEqual(me.status_code, 200)
        self.assertEqual(me.get_json(), {'username': 'mobile_user', 'is_admin': False,
                                         'account_id': pair['account_id']})

    def assertInvalidGrant(self, resp):
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(resp.get_json(), {'error': 'invalid_grant'})

    def test_code_is_single_use(self):
        code = self._app_code()
        self.assertEqual(self._exchange(code).status_code, 200)
        self.assertInvalidGrant(self._exchange(code))

    def test_wrong_verifier_burns_the_code(self):
        code = self._app_code()
        self.assertInvalidGrant(self._exchange(code, 'A' * 43))
        self.assertInvalidGrant(self._exchange(code))

    def test_malformed_verifier_burns_the_code(self):
        for verifier in (_RFC_VERIFIER[:42], 'a' * 129, _RFC_VERIFIER[:-1] + '+',
                         'é' * 43, '', None, 12345, [_RFC_VERIFIER]):
            with self.subTest(verifier=verifier):
                code = self._app_code()
                self.assertInvalidGrant(self._exchange(code, verifier))
                self.assertInvalidGrant(self._exchange(code))

    def test_unknown_or_malformed_code(self):
        for code in (secrets.token_urlsafe(32), '', 'x' * 500, None, 42, {'a': 1}):
            with self.subTest(code=code):
                self.assertInvalidGrant(self._exchange(code))
        self.assertInvalidGrant(self._client().post('/api/mobile/auth/token', data='junk'))

    def test_code_expires_after_60_seconds(self):
        codes = self.app_module.app_login_codes
        clock = [1_900_000_000]
        user = self._user('clock_user')
        with mock.patch.object(codes, 'time', types.SimpleNamespace(time=lambda: clock[0])):
            alive = codes.issue(user_id=user['id'], username='clock_user',
                                code_challenge=_RFC_CHALLENGE)
            dead = codes.issue(user_id=user['id'], username='clock_user',
                               code_challenge=_RFC_CHALLENGE)
            clock[0] += 59
            self.assertEqual(self._exchange(alive).status_code, 200)
            clock[0] += 1
            self.assertInvalidGrant(self._exchange(dead))

    def test_deleted_or_recreated_account_cannot_redeem(self):
        from database import delete_user
        for recreate in (False, True):
            with self.subTest(recreate=recreate):
                username = f'gone_{int(recreate)}'
                user = self._user(username)
                code = self.app_module.app_login_codes.issue(
                    user_id=user['id'], username=username, code_challenge=_RFC_CHALLENGE)
                self.assertTrue(delete_user(username))
                if recreate:
                    self.assertNotEqual(self._user(username)['id'], user['id'])
                self.assertInvalidGrant(self._exchange(code))
                self.assertEqual(_family_count(username), 0)

    def test_disabled_mobile_auth_is_503(self):
        with mock.patch.object(self.mobile_auth, 'mobile_auth_enabled', return_value=False):
            resp = self._exchange('anything')
        self.assertEqual(resp.status_code, 503)

    def test_storage_errors_are_not_reported_as_invalid_grant(self):
        with mock.patch.object(self.app_module.app_login_codes, 'redeem',
                               side_effect=sqlite3.OperationalError('disk I/O error')):
            with self.assertRaises(sqlite3.OperationalError):
                self._exchange('anything')


class TestAppLoginCodeStorage(PkceTestCase):
    def test_schema_creation_is_idempotent(self):
        from database import get_db
        codes = self.app_module.app_login_codes
        with get_db() as conn:
            codes.ensure_schema(conn)
            codes.ensure_schema(conn)
            names = {row[0] for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE tbl_name = 'mobile_app_login_codes'")}
        self.assertEqual(names, {'mobile_app_login_codes', 'idx_mobile_app_login_codes_expiry',
                                 'sqlite_autoindex_mobile_app_login_codes_1'})

    def test_only_the_hash_is_stored(self):
        from database import get_db
        code = self._app_code()
        with get_db() as conn:
            rows = [tuple(row) for row in conn.execute('SELECT * FROM mobile_app_login_codes')]
        self.assertTrue(rows)
        self.assertFalse(any(code in str(value) for row in rows for value in row))
        digest = hashlib.sha256(code.encode()).hexdigest()
        self.assertIn(digest, {row[0] for row in rows})

    def test_prune_drops_expired_codes(self):
        from database import get_db
        codes = self.app_module.app_login_codes
        clock = [2_000_000_000]
        user = self._user('prune_user')

        def present(code):
            with get_db() as conn:
                return conn.execute('SELECT 1 FROM mobile_app_login_codes WHERE code_hash = ?',
                                    (hashlib.sha256(code.encode()).hexdigest(),)).fetchone()

        with mock.patch.object(codes, 'time', types.SimpleNamespace(time=lambda: clock[0])):
            code = codes.issue(user_id=user['id'], username='prune_user',
                               code_challenge=_RFC_CHALLENGE)
            clock[0] += 59
            codes.prune()
            self.assertIsNotNone(present(code))
            clock[0] += 1
            self.assertGreaterEqual(codes.prune(), 1)
            self.assertIsNone(present(code))


class _Collect(logging.Handler):
    def __init__(self):
        super().__init__(logging.DEBUG)
        self.lines = []

    def emit(self, record):
        self.lines.append(record.getMessage())


class TestSignInLogging(PkceTestCase):
    """Request and app logs of a real sign-in carry no credential material."""

    def test_logs_carry_no_credentials(self):
        from werkzeug.serving import make_server
        server = make_server('127.0.0.1', 0, self.app_module.app)
        self.addCleanup(server.server_close)

        def call(method, path, body=None):
            worker = threading.Thread(target=server.handle_request)
            worker.start()
            conn = http.client.HTTPConnection('127.0.0.1', server.server_port, timeout=10)
            headers = {'Content-Type': 'application/json'} if body else {}
            conn.request(method, path, body=body, headers=headers)
            resp = conn.getresponse()
            payload = resp.read()
            conn.close()
            worker.join(10)
            return resp, payload

        verifier = 'SYNTHVERIFIER' + 'v' * 40
        challenge = self.app_module._s256_challenge(verifier)
        idp_code = 'SYNTHIDPCODE'
        handler = _Collect()
        loggers = [logging.getLogger(name) for name in
                   ('', 'werkzeug', 'auth', 'pick-a-recipe.mobile-auth')]
        for logger in loggers:
            logger.addHandler(handler)
            self.addCleanup(logger.removeHandler, handler)
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout), \
             mock.patch.object(self.app_module.oidc_client, 'load_server_metadata',
                               return_value=_META), \
             mock.patch.object(self.app_module.requests, 'post',
                               return_value=_FakeResponse(_IDP_TOKEN)), \
             mock.patch.object(self.app_module.requests, 'get',
                               return_value=_FakeResponse(_USERINFO)):
            _, raw = call('GET', '/api/mobile/auth/login-url?' + urlencode({
                'redirect': 'par://auth/callback', 'code_challenge': challenge,
                'code_challenge_method': 'S256'}))
            state = json.loads(raw)['state']
            resp, _ = call('GET', f'/auth/callback?code={idp_code}&state={state}')
            app_code = dict(parse_qsl(urlsplit(resp.getheader('Location')).query))['code']
            resp, raw = call('POST', '/api/mobile/auth/token', json.dumps({
                'code': app_code, 'code_verifier': verifier}))
            self.assertEqual(resp.status, 200)
            pair = json.loads(raw)

        captured = '\n'.join(handler.lines) + '\n' + stdout.getvalue()
        self.assertIn('/auth/callback', captured)
        self.assertIn('/api/mobile/auth/login-url', captured)
        for secret in ('SYNTH', challenge, state, app_code, verifier,
                       pair['access_token'], pair['refresh_token'], 'mobile_user',
                       _USERINFO['sub']):
            self.assertNotIn(secret, captured)


class TestOidcProviderCompat(MobileAuthTestCase):
    """Providers that keep claims out of the ID token, and that accept only
    client_secret_basic (Authelia's defaults)."""

    def _web_callback(self, token, userinfo_response):
        get = mock.Mock(side_effect=userinfo_response) if isinstance(userinfo_response, Exception) \
            else mock.Mock(return_value=userinfo_response)
        client = self._client()
        with mock.patch.object(self.app_module.oidc_client, 'load_server_metadata', return_value=_META), \
             mock.patch.object(self.app_module.oidc_client, 'authorize_access_token', return_value=token), \
             mock.patch.object(self.app_module.requests, 'get', get):
            return client.get('/auth/callback?code=c&state=not-a-nonce'), get

    def test_web_sign_in_reads_groups_from_userinfo(self):
        from database import get_user
        token = {'access_token': 'idp-access', 'userinfo': {'sub': 'thin-id-token-sub'}}
        resp, get = self._web_callback(token, _FakeResponse({
            'sub': 'thin-id-token-sub', 'preferred_username': 'thin_user',
            'groups': ['pick-a-recipe-users']}))
        self.assertEqual(resp.status_code, 302)
        self.assertNotIn('/login', resp.headers['Location'])
        self.assertEqual(get.call_args.kwargs['headers'], {'Authorization': 'Bearer idp-access'})
        self.assertIsNotNone(get_user('thin_user'))

    def test_web_sign_in_refuses_a_different_userinfo_subject(self):
        from database import get_user
        token = {'access_token': 'idp-access', 'userinfo': {'sub': 'real-sub'}}
        resp, _ = self._web_callback(token, _FakeResponse({
            'sub': 'someone-else', 'preferred_username': 'impostor',
            'groups': ['pick-a-recipe-users']}))
        self.assertIn('/login', resp.headers['Location'])
        self.assertIsNone(get_user('impostor'))

    def test_web_sign_in_keeps_id_token_claims_when_userinfo_fails(self):
        token = {'access_token': 'idp-access', 'userinfo': {
            'sub': 'full-sub', 'preferred_username': 'full_user',
            'groups': ['pick-a-recipe-users']}}
        resp, _ = self._web_callback(token, RuntimeError('userinfo down'))
        self.assertEqual(resp.status_code, 302)
        self.assertNotIn('/login', resp.headers['Location'])

    def test_web_sign_in_keeps_id_token_when_userinfo_omits_subject(self):
        from database import get_user
        token = {'access_token': 'idp-access', 'userinfo': {
            'sub': 'kept-sub', 'preferred_username': 'kept_user',
            'groups': ['pick-a-recipe-users']}}
        resp, _ = self._web_callback(token, _FakeResponse({
            'preferred_username': 'injected', 'groups': ['admins']}))
        self.assertEqual(resp.status_code, 302)
        self.assertNotIn('/login', resp.headers['Location'])
        user = get_user('kept_user')
        self.assertIsNotNone(user)
        self.assertEqual(user['is_admin'], 0)
        self.assertIsNone(get_user('injected'))

    def test_app_token_request_uses_client_secret_basic(self):
        post = mock.Mock(return_value=_FakeResponse({'access_token': 'idp-access'}))
        with mock.patch.object(self.app_module.oidc_client, 'load_server_metadata', return_value=_META), \
             mock.patch.object(self.app_module.requests, 'post', post), \
             mock.patch.object(self.app_module.requests, 'get', return_value=_FakeResponse(_USERINFO)):
            resp = self._client().get(f'/auth/callback?code=c&state={_save_nonce()}')
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(post.call_args.kwargs['auth'], ('test-client-id', 'test-client-secret'))
        self.assertNotIn('client_secret', post.call_args.kwargs['data'])
        self.assertNotIn('client_id', post.call_args.kwargs['data'])

    def test_client_credentials_are_form_encoded(self):
        with mock.patch.object(self.app_module, 'OIDC_CLIENT_ID', 'id:with space'), \
             mock.patch.object(self.app_module, 'OIDC_CLIENT_SECRET', 's3cr+t/='):
            self.assertEqual(self.app_module._oidc_client_auth(),
                             ('id%3Awith%20space', 's3cr%2Bt%2F%3D'))


if __name__ == '__main__':
    unittest.main()
