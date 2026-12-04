"""The admin role comes from the account row, never from the cookie (PAR-053).

Under OIDC the row records what the provider said at the last sign-in, and is
trusted for 24 hours. Forked interpreters, as in test_account_deletion: the
auth mode is fixed when `app` is imported. The provider is mocked; nothing
touches the network.
"""

import os
import sys
import textwrap
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'ui'))

from app_harness import result as _result, run as _run  # noqa: E402

SECRET = 'test-only-signing-key-of-adequate-length-0123456789'
OIDC = dict(AUTH_MODE='oidc', OIDC_ISSUER_URL='https://idp.example.test',
            OIDC_CLIENT_ID='cid', OIDC_CLIENT_SECRET='secret')
DAY = 24 * 60 * 60

_PRELUDE = """
    from unittest import mock
    import database, mobile_auth, passwords
    import app as server
    from app import app

    app.config['TESTING'] = True
    PASSWORD = 'a properly long passphrase'
    USERS, ADMINS = 'pick-a-recipe-users', 'admins'

    def idp_login(sub, username, groups, client=None):
        # /auth/callback with the provider's answer mocked out.
        client = client or app.test_client()
        userinfo = {'sub': sub, 'preferred_username': username, 'groups': groups}
        with mock.patch.object(server.oidc_client, 'authorize_access_token',
                               return_value={'userinfo': userinfo}):
            response = client.get('/auth/callback')
        assert response.status_code == 302, response.status_code
        return client

    def role(client, **kw):
        response = client.get('/api/me', **kw)
        return response.get_json()['is_admin'] if response.status_code == 200 else None

    def bearer(access):
        return {'Authorization': 'Bearer ' + access}

    def app_role(access):
        return app.test_client().get('/api/mobile/me', headers=bearer(access)).get_json()['is_admin']

    def handed_off(access):
        code = app.test_client().post('/api/mobile/web-session',
                                      headers=bearer(access)).get_json()['code']
        client = app.test_client()
        response = client.get('/auth/app-session', query_string={'code': code},
                              headers={'X-PAR-Handoff': '1'})
        assert response.status_code == 302, response.status_code
        return client

    def admin_writes(client):
        # The admin-only writes that matter: settings over the API and the form.
        return [client.post('/api/config', json={'transcription_mode': 'off'}).status_code,
                client.get('/api/config').status_code,
                client.post('/settings', data={'transcription_mode': 'off'},
                            headers={'Origin': 'http://localhost'}).status_code]

    def age(username, seconds):
        # As if `seconds` had passed since the provider last confirmed the role.
        with database.get_db() as conn:
            conn.execute('UPDATE users SET role_checked_at = role_checked_at - ? '
                         'WHERE username = ?', (seconds, username))
            conn.commit()

    def checked_at(username):
        return database.get_user(username)['role_checked_at']
"""


def _script(body: str, **env) -> dict:
    env.setdefault('JWT_SECRET_KEY', SECRET)
    return _result(_run(textwrap.dedent(_PRELUDE) + textwrap.dedent(body), **env))


class TestOidcRoleFromRow(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.res = _script("""
            # A cookie that claims admin for a plain user.
            idp_login('s-cook', 'cook', [USERS])
            forged = app.test_client()
            with forged.session_transaction() as sess:
                sess.update(user='cook', uid=database.get_user('cook')['id'], is_admin=True)
            forged_role, forged_writes = role(forged), admin_writes(forged)

            # An admin, on the web and in the app.
            boss = idp_login('s-boss', 'boss', [USERS, ADMINS])
            pair = mobile_auth.start_family('boss', user_id=database.get_user('boss')['id'])
            web = handed_off(pair['access_token'])
            before = [role(boss), app_role(pair['access_token']), role(web)]
            writes_before = admin_writes(boss)
            stored = checked_at('boss')

            # Demoted at the provider, then signs in once from another browser:
            # every existing session follows at its next request.
            idp_login('s-boss', 'boss', [USERS])
            demoted = [role(boss), app_role(pair['access_token']), role(web)]
            writes_demoted = admin_writes(boss)

            # Removed from every group: the refused sign-in also drops the role.
            idp_login('s-boss', 'boss', [USERS, ADMINS])
            idp_login('s-boss', 'boss', [])
            refused = [role(boss), database.get_user('boss')['is_admin']]
            emit(forged_role=forged_role, forged_writes=forged_writes,
                 before=before, writes_before=writes_before, stored=stored,
                 demoted=demoted, writes_demoted=writes_demoted, refused=refused)
        """, **OIDC)

    def test_cookie_claiming_admin_is_not_admin(self):
        self.assertFalse(self.res['forged_role'])
        self.assertEqual(self.res['forged_writes'], [403, 403, 403])

    def test_sign_in_records_the_role_and_when(self):
        self.assertEqual(self.res['before'], [True, True, True])
        self.assertEqual(self.res['writes_before'][:2], [200, 200])
        self.assertNotEqual(self.res['writes_before'][2], 403)
        self.assertIsInstance(self.res['stored'], int)

    def test_demotion_takes_effect_at_the_next_request(self):
        self.assertEqual(self.res['demoted'], [False, False, False])
        self.assertEqual(self.res['writes_demoted'], [403, 403, 403])

    def test_a_refused_sign_in_drops_the_role(self):
        self.assertEqual(self.res['refused'], [False, 0])


class TestOidcRoleExpiry(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.res = _script(f"""
            boss = idp_login('s-boss', 'boss', [USERS, ADMINS])
            pair = mobile_auth.start_family('boss', user_id=database.get_user('boss')['id'])
            web = handed_off(pair['access_token'])

            age('boss', {DAY} - 60)
            fresh = [role(boss), app_role(pair['access_token']), role(web)]
            age('boss', 120)
            stale = [role(boss), app_role(pair['access_token']), role(web)]
            stale_writes = admin_writes(boss)
            # Still signed in, just not as an admin.
            stale_me = boss.get('/api/me').status_code

            # The next OIDC sign-in, from the same browser, restores it everywhere.
            idp_login('s-boss', 'boss', [USERS, ADMINS], client=boss)
            restored = [role(boss), app_role(pair['access_token']), role(web)]

            # A row from before the column existed counts as unchecked.
            with database.get_db() as conn:
                conn.execute("UPDATE users SET role_checked_at = NULL WHERE username = 'boss'")
                conn.commit()
            legacy = role(boss)
            emit(fresh=fresh, stale=stale, stale_writes=stale_writes, stale_me=stale_me,
                 restored=restored, legacy=legacy)
        """, **OIDC)

    def test_role_holds_within_24_hours(self):
        self.assertEqual(self.res['fresh'], [True, True, True])

    def test_role_drops_after_24_hours_without_a_sign_in(self):
        self.assertEqual(self.res['stale'], [False, False, False])
        self.assertEqual(self.res['stale_writes'], [403, 403, 403])
        self.assertEqual(self.res['stale_me'], 200)

    def test_next_sign_in_restores_it(self):
        self.assertEqual(self.res['restored'], [True, True, True])

    def test_unchecked_row_is_not_admin(self):
        self.assertFalse(self.res['legacy'])


class TestLocalModeUnchanged(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.res = _script(f"""
            database.claim_first_local_admin('boss', passwords.hash_password(PASSWORD))
            boss = app.test_client()
            assert boss.post('/auth/local/login', json={{
                'username': 'boss', 'password': PASSWORD}}).status_code == 200
            tokens = app.test_client().post('/api/mobile/auth/login', json={{
                'username': 'boss', 'password': PASSWORD}}).get_json()
            web = handed_off(tokens['access_token'])
            # No provider, no clock: local roles never expire.
            admin = [role(boss), app_role(tokens['access_token']), role(web),
                     checked_at('boss')]
            writes = admin_writes(boss)

            database.create_local_user('cook', passwords.hash_password(PASSWORD))
            forged = app.test_client()
            with forged.session_transaction() as sess:
                sess.update(user='cook', uid=database.get_user('cook')['id'], is_admin=True)
            forged_role = role(forged)

            database.create_local_user('chef', passwords.hash_password(PASSWORD), is_admin=True)
            database.set_user_admin('boss', False)
            demoted = [role(boss), app_role(tokens['access_token']), role(web)]
            emit(admin=admin, writes=writes, forged_role=forged_role, demoted=demoted,
                 demoted_writes=admin_writes(boss))
        """)

    def test_admin_from_the_row_with_no_expiry(self):
        self.assertEqual(self.res['admin'], [True, True, True, None])
        self.assertEqual(self.res['writes'][:2], [200, 200])

    def test_cookie_claim_is_ignored(self):
        self.assertFalse(self.res['forged_role'])

    def test_demotion_reaches_every_session(self):
        self.assertEqual(self.res['demoted'], [False, False, False])
        self.assertEqual(self.res['demoted_writes'], [403, 403, 403])


if __name__ == '__main__':
    unittest.main()
