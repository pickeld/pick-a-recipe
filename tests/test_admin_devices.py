"""Admin listing and revocation of an account's app sign-ins.

Forked interpreters as in test_mobile_refresh_families, with both modules'
clocks pinned so expiry boundaries are exact. Tokens are never issued in the
future, since PyJWT still checks iat against real time.
"""

import os
import sys
import textwrap
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'ui'))

from app_harness import result as _result, run as _run  # noqa: E402

SECRET = 'test-only-signing-key-of-adequate-length-0123456789'

_PRELUDE = """
    import logging, time, types
    import database, mobile_auth, mobile_devices, passwords
    from app import app

    PASSWORD = 'a properly long passphrase'
    app.config['TESTING'] = True
    T = int(time.time())
    clock = [T]
    mobile_auth.time = mobile_devices.time = types.SimpleNamespace(
        time=lambda: clock[0])

    logged = []
    class _Keep(logging.Handler):
        def emit(self, record):
            logged.append(record.getMessage())
    logging.getLogger('auth').addHandler(_Keep())

    def revoked_logs():
        return [m for m in logged if m.startswith('app sign-in revoked')]

    def bearer(access):
        return {'Authorization': 'Bearer ' + access}

    def fam(pair):
        return mobile_auth.decode_token(pair['access_token'],
                                        expected_type='access')['fam']

    def me(access):
        return app.test_client().get('/api/mobile/me',
                                     headers=bearer(access)).status_code

    def refresh(token):
        return app.test_client().post('/api/mobile/auth/refresh',
                                      json={'refresh_token': token})

    def tip(family_id):
        with database.get_db() as conn:
            return dict(conn.execute(
                'SELECT * FROM mobile_refresh_tokens WHERE family_id = ? '
                'ORDER BY issued_at DESC LIMIT 1', (family_id,)).fetchone())

    def revoked_at(family_id):
        with database.get_db() as conn:
            return sorted(r[0] for r in conn.execute(
                'SELECT revoked_at FROM mobile_refresh_tokens WHERE family_id = ?',
                (family_id,)))

    def devices(client, username, **kw):
        return client.get(f'/api/users/{username}/devices', **kw)

    def revoke(client, username, family_id, **kw):
        return client.delete(f'/api/users/{username}/devices/{family_id}', **kw)
"""

_LOCAL = r"""
    def login(username, **extra):
        return app.test_client().post('/api/mobile/auth/login', json={
            'username': username, 'password': PASSWORD, **extra}).get_json()

    def sign_in(username):
        client = app.test_client()
        assert client.post('/auth/local/login', json={
            'username': username, 'password': PASSWORD}).status_code == 200
        return client

    hashed = passwords.hash_password(PASSWORD)
    database.claim_first_local_admin('boss', hashed)
    database.create_local_user('cook', hashed, is_admin=False)
    admin, cook = sign_in('boss'), sign_in('cook')

    # 1. Listing: newest sign-in first, live tips only.
    clock[0] = T - 400
    X = login('boss', device_label='Soon')
    clock[0] = T - 300
    A0 = login('boss', device_label='Pixel', platform='android')
    clock[0] = T - 200
    B0 = login('boss', device_label='iPad', platform='ios')
    clock[0] = T - 150
    L = login('boss')
    app.test_client().post('/api/mobile/auth/logout',
                           json={'refresh_token': L['refresh_token']})
    clock[0] = T - 120
    R = login('boss')
    with database.get_db() as conn:
        conn.execute('UPDATE mobile_refresh_tokens SET revoked_at = ? '
                     'WHERE family_id = ?', (T - 110, fam(R)))
        conn.commit()
    before = devices(admin, 'boss')
    clock[0] = T - 100
    A1 = refresh(A0['refresh_token']).get_json()
    after = devices(admin, 'boss').get_json()['devices']
    x_expiry = tip(fam(X))['expires_at']
    clock[0] = x_expiry - 1
    at_minus_1 = [d['id'] for d in devices(admin, 'boss').get_json()['devices']]
    clock[0] = x_expiry
    at_expiry = [d['id'] for d in devices(admin, 'boss').get_json()['devices']]

    # 2. Revoking B while its spent token is still inside the grace window.
    clock[0] = T
    C = login('cook')
    B1 = refresh(B0['refresh_token']).get_json()
    grace_before = refresh(B0['refresh_token']).status_code
    first = revoke(admin, 'boss', fam(B0))
    stamped = revoked_at(fam(B0))
    after_revoke = dict(
        access=me(B1['access_token']),
        refresh=refresh(B1['refresh_token']).status_code,
        grace=refresh(B0['refresh_token']).status_code,
        other_access=me(A1['access_token']),
    )
    clock[0] = T + 5
    second = revoke(admin, 'boss', fam(B0))
    clock[0] = T

    # 3. Unknown and foreign targets.
    unknown_user = devices(admin, 'ghost')
    queried = []
    real_revoke = mobile_devices.revoke_family
    def counting_revoke(family_id, **kw):
        queried.append(family_id)
        return real_revoke(family_id, **kw)
    mobile_devices.revoke_family = counting_revoke
    misses = [revoke(admin, *args) for args in (
        ('boss', 'A' * 24), ('ghost', fam(A1)), ('boss', 'short'),
        ('boss', 'A' * 23 + '!'), ('boss', fam(C)))]
    mobile_devices.revoke_family = real_revoke

    # Expired but not yet pruned: still revocable (204); once pruned: 404.
    E = login('boss')
    with database.get_db() as conn:
        conn.execute('UPDATE mobile_refresh_tokens SET expires_at = ? '
                     'WHERE family_id = ?', (T - 1, fam(E)))
        conn.commit()
    expired_status = revoke(admin, 'boss', fam(E)).status_code
    with database.get_db() as conn:
        conn.execute('DELETE FROM mobile_refresh_tokens WHERE family_id = ?', (fam(E),))
        conn.commit()
    pruned_status = revoke(admin, 'boss', fam(E)).status_code

    # 4. Who may call it.
    anon = app.test_client()
    gates = dict(
        anon=[devices(anon, 'boss').status_code,
              revoke(anon, 'boss', fam(A1)).status_code],
        cook_cookie=[devices(cook, 'boss').status_code,
                     revoke(cook, 'boss', fam(A1)).status_code],
        cook_bearer=[devices(anon, 'boss', headers=bearer(C['access_token'])).status_code,
                     revoke(anon, 'boss', fam(A1),
                            headers=bearer(C['access_token'])).status_code],
    )
    as_bearer = devices(anon, 'boss', headers=bearer(A1['access_token'])).get_json()
    as_both = devices(admin, 'boss', headers=bearer(A1['access_token'])).get_json()
    self_revoke = revoke(anon, 'boss', fam(A1), headers=bearer(A1['access_token']))
    after_self = devices(anon, 'boss', headers=bearer(A1['access_token'])).status_code

    # 5. A recreated username does not inherit a predecessor's family.
    database.create_local_user('temp', hashed, is_admin=False)
    old_id = database.get_user('temp')['id']
    Z = login('temp')
    database.create_local_user('later', hashed, is_admin=False)
    # Removed behind the app's back: delete_user would delete the family's rows.
    with database.get_db() as conn:
        conn.execute("DELETE FROM users WHERE username = 'temp'")
        conn.commit()
    database.create_local_user('temp', hashed, is_admin=False)
    with database.get_db() as conn:
        conn.execute('UPDATE mobile_refresh_tokens SET revoked_at = NULL '
                     'WHERE family_id = ?', (fam(Z),))
        conn.commit()
    orphan = dict(
        ids_differ=old_id != database.get_user('temp')['id'],
        listed=devices(admin, 'temp').get_json(),
        revoked=revoke(admin, 'temp', fam(Z)).status_code,
        still_live=tip(fam(Z))['revoked_at'] is None,
    )

    emit(
        before=before.get_json()['devices'], before_cache=before.headers.get('Cache-Control'),
        after=after, ids=dict(X=fam(X), A=fam(A0), B=fam(B0), C=fam(C)),
        times=dict(T=T, x_expiry=x_expiry, a_expiry=tip(fam(A1))['expires_at']),
        at_minus_1=at_minus_1, at_expiry=at_expiry,
        grace_before=grace_before, first_status=first.status_code,
        first_body=first.get_data(as_text=True), stamped=stamped,
        after_revoke=after_revoke, second_status=second.status_code,
        stamped_again=revoked_at(fam(B0)), logs=revoked_logs(),
        unknown_user=[unknown_user.status_code, unknown_user.get_json()],
        misses=[[r.status_code, r.get_json()] for r in misses],
        queried=queried, expired_status=expired_status, pruned_status=pruned_status,
        cook_live=me(C['access_token']),
        gates=gates, as_bearer=as_bearer['devices'], as_both=as_both['devices'],
        self_revoke=self_revoke.status_code, after_self=after_self, orphan=orphan,
    )
"""

_OIDC = r"""
    import os
    database.upsert_oidc_user(sub='sub-1', username='boss', is_admin=True)
    ada = database.upsert_oidc_user(sub='sub-2', username='team/ada')
    admin = app.test_client()
    with admin.session_transaction() as sess:
        sess['user'] = 'boss'
        sess['is_admin'] = True

    pair = mobile_auth.start_family('team/ada', user_id=ada['id'])
    listed = devices(admin, 'team%2Fada').get_json()
    live_before = me(pair['access_token'])
    revoked = revoke(admin, 'team%2Fada', fam(pair))
    after = dict(access=me(pair['access_token']),
                 refresh=refresh(pair['refresh_token']).status_code,
                 listed=devices(admin, 'team/ada').get_json())

    logs, first = revoked_logs(), fam(pair)
    second = fam(mobile_auth.start_family('team/ada', user_id=ada['id']))
    del os.environ['JWT_SECRET_KEY']
    off = dict(
        known=[devices(admin, 'team%2Fada').status_code,
               devices(admin, 'team%2Fada').get_json()],
        unknown=devices(admin, 'ghost').status_code,
        revoke=revoke(admin, 'team%2Fada', second).status_code,
    )
    emit(listed=listed, live_before=live_before, revoked=revoked.status_code,
         after=after, off=off, logs=logs, fam=first)
"""


def _script(body: str, **env) -> dict:
    env.setdefault('JWT_SECRET_KEY', SECRET)
    return _result(_run(textwrap.dedent(_PRELUDE) + textwrap.dedent(body), **env))


class TestLocalDevices(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.res = _script(_LOCAL)
        cls.ids = cls.res['ids']

    def test_list_fields_order_and_cache(self):
        res, T = self.res, self.res['times']['T']
        self.assertEqual(res['before_cache'], 'private, no-store')
        self.assertEqual([d['id'] for d in res['before']],
                         [self.ids['B'], self.ids['A'], self.ids['X']])
        for device in res['before']:
            self.assertEqual(sorted(device), ['current', 'expires_at', 'id', 'label',
                                              'last_active_at', 'platform',
                                              'signed_in_at'])
            self.assertIs(device['current'], False)
            for key in ('signed_in_at', 'last_active_at', 'expires_at'):
                self.assertIs(type(device[key]), int)
        self.assertEqual(res['before'][0]['label'], 'iPad')
        self.assertEqual(res['before'][0]['platform'], 'ios')
        self.assertEqual(res['before'][1]['platform'], 'android')
        self.assertEqual(res['before'][1]['last_active_at'], T - 300)

    def test_rotation_updates_activity_in_place(self):
        res, T = self.res, self.res['times']['T']
        self.assertEqual([d['id'] for d in res['after']],
                         [self.ids['B'], self.ids['A'], self.ids['X']])
        a = res['after'][1]
        self.assertEqual(a['signed_in_at'], T - 300)
        self.assertEqual(a['last_active_at'], T - 100)
        self.assertEqual(a['expires_at'], res['times']['a_expiry'])
        self.assertGreater(a['expires_at'], res['before'][1]['expires_at'])

    def test_expiry_boundary(self):
        self.assertIn(self.ids['X'], self.res['at_minus_1'])
        self.assertNotIn(self.ids['X'], self.res['at_expiry'])
        self.assertIn(self.ids['A'], self.res['at_expiry'])

    def test_revoke_ends_the_family_only(self):
        res = self.res
        self.assertEqual(res['grace_before'], 200)
        self.assertEqual(res['first_status'], 204)
        self.assertEqual(res['first_body'], '')
        self.assertEqual(res['after_revoke'], {
            'access': 401, 'refresh': 401, 'grace': 401, 'other_access': 200})
        self.assertEqual(set(res['stamped']), {res['times']['T']})

    def test_repeat_revoke_is_quiet(self):
        res = self.res
        self.assertEqual(res['second_status'], 204)
        self.assertEqual(res['stamped_again'], res['stamped'])
        self.assertEqual(len([m for m in res['logs']
                              if self.ids['B'][:8] in m]), 1)
        self.assertEqual(res['logs'][0],
                         f"app sign-in revoked: {self.ids['B'][:8]}… for 'boss' by 'boss'")

    def test_unknown_targets_are_indistinguishable(self):
        self.assertEqual(self.res['unknown_user'], [404, {'error': 'No such account.'}])
        self.assertEqual(self.res['misses'],
                         [[404, {'error': 'No such device.'}]] * 5)
        self.assertEqual(self.res['cook_live'], 200)
        # Malformed ids ('short', 'AAA…!') are refused before any query.
        self.assertEqual(len(self.res['queried']), 2)

    def test_expired_then_pruned(self):
        self.assertEqual(self.res['expired_status'], 204)
        self.assertEqual(self.res['pruned_status'], 404)

    def test_admin_gate(self):
        self.assertEqual(self.res['gates'], {
            'anon': [401, 401], 'cook_cookie': [403, 403], 'cook_bearer': [403, 403]})

    def test_current_only_for_the_bearer_family(self):
        current = {d['id']: d['current'] for d in self.res['as_bearer']}
        self.assertEqual(current, {self.ids['A']: True, self.ids['X']: False})
        self.assertFalse(any(d['current'] for d in self.res['as_both']))

    def test_self_revoke(self):
        self.assertEqual(self.res['self_revoke'], 204)
        self.assertEqual(self.res['after_self'], 401)

    def test_recreated_account_cannot_see_predecessor(self):
        self.assertEqual(self.res['orphan'], {
            'ids_differ': True, 'listed': {'devices': []},
            'revoked': 404, 'still_live': True})


class TestOidcDevices(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.res = _script(_OIDC, AUTH_MODE='oidc',
                          OIDC_ISSUER_URL='https://idp.example.test',
                          OIDC_CLIENT_ID='id', OIDC_CLIENT_SECRET='secret')

    def test_lists_and_revokes_a_slashed_username(self):
        res = self.res
        [device] = res['listed']['devices']
        self.assertEqual((device['id'], device['label'], device['platform']),
                         (res['fam'], None, 'other'))
        self.assertEqual(res['live_before'], 200)
        self.assertEqual(res['revoked'], 204)
        self.assertEqual(res['after'], {'access': 401, 'refresh': 401,
                                        'listed': {'devices': []}})
        self.assertEqual(res['logs'],
                         [f"app sign-in revoked: {res['fam'][:8]}… for 'team/ada' by 'boss'"])

    def test_mobile_auth_off(self):
        self.assertEqual(self.res['off'], {
            'known': [200, {'devices': []}], 'unknown': 404, 'revoke': 204})


if __name__ == '__main__':
    unittest.main()
