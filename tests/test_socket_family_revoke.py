"""Revoking an app sign-in family closes the sockets opened from it.

A socket joins family_<id> when its session was handed off from an app
sign-in family (or it connected with that family's Bearer token). Every
revocation path closes that room once it has committed, so the socket stops
getting its user room's broadcasts at once rather than at its next event.
Forked interpreters with mobile_auth's clock pinned, as in
test_mobile_web_session.
"""

import os
import sys
import textwrap
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'tests'))

from app_harness import result as _result, run as _run  # noqa: E402

SECRET = 'test-only-signing-key-of-adequate-length-0123456789'

_SCRIPT = """
    import time, types
    import jwt
    import app as app_module
    import database, mobile_auth, passwords
    from app import app, socketio

    PASSWORD = 'a properly long passphrase'
    app.config['TESTING'] = True
    T = int(time.time())
    clock = [T]
    mobile_auth.time = types.SimpleNamespace(time=lambda: clock[0])
    APP_LOAD = {'Sec-Fetch-Site': 'none', 'X-PAR-Handoff': '1'}

    def login(username, password=PASSWORD):
        return app.test_client().post('/api/mobile/auth/login', json={
            'username': username, 'password': password}).get_json()

    def bearer(pair):
        return {'Authorization': 'Bearer ' + pair['access_token']}

    def family(pair):
        return jwt.decode(pair['access_token'], options={'verify_signature': False})['fam']

    def socket_for(pair):
        code = app.test_client().post('/api/mobile/web-session',
                                      headers=bearer(pair)).get_json()['code']
        web = app.test_client()
        assert web.get('/auth/app-session', query_string={'code': code},
                       headers=APP_LOAD).status_code == 302
        return socketio.test_client(app, flask_test_client=web)

    def up(*socks):
        return [s.is_connected() for s in socks]

    database.claim_first_local_admin('boss', passwords.hash_password(PASSWORD))
    database.create_local_user('cook', passwords.hash_password(PASSWORD))
    ADMIN = login('boss')

    # App logout: only that family's socket closes.
    A, B = login('cook'), login('cook')
    a, b = socket_for(A), socket_for(B)
    logout_before = up(a, b)
    app.test_client().post('/api/mobile/auth/logout',
                           json={'refresh_token': A['refresh_token']})
    logout_after = up(a, b)

    # A Bearer socket of the family closes with it too.
    C = login('cook')
    c = socketio.test_client(app, headers=bearer(C))
    bearer_before = up(c)
    mobile_auth.logout(C['refresh_token'])
    bearer_after = up(c)

    # Refresh-token reuse after the grace window.
    R = login('cook')
    r = socket_for(R)
    app.test_client().post('/api/mobile/auth/refresh',
                           json={'refresh_token': R['refresh_token']})
    clock[0] = T + 120
    reuse = app.test_client().post('/api/mobile/auth/refresh',
                                   json={'refresh_token': R['refresh_token']}).status_code
    clock[0] = T
    reuse_after = up(r, b)

    # Changing your own password keeps the family making the change.
    M1, M2 = login('cook'), login('cook')
    m1, m2 = socket_for(M1), socket_for(M2)
    NEW = PASSWORD + '!'
    changed = app.test_client().post('/api/me/password', headers=bearer(M1), json={
        'current_password': PASSWORD, 'new_password': NEW}).status_code
    change_after = up(m1, m2, b)

    # An admin reset ends them all.
    reset = app.test_client().patch('/api/users/cook', json={'password': PASSWORD},
                                    headers=bearer(ADMIN)).status_code
    reset_after = up(m1, b)

    # An admin ending one device's sign-in.
    D, E = login('cook'), login('cook')
    d, e = socket_for(D), socket_for(E)
    revoked = app.test_client().delete(f"/api/users/cook/devices/{family(D)}",
                                       headers=bearer(ADMIN)).status_code
    device_after = up(d, e)

    # A plain browser session has no family and survives all of the above.
    plain = app.test_client()
    plain.post('/auth/local/login', json={'username': 'boss', 'password': PASSWORD})
    p = socketio.test_client(app, flask_test_client=plain)
    P = login('boss')
    pf = socket_for(P)
    gone = database.revoke_user_families('boss')
    plain_after = up(p, pf)
    plain_events = [m['name'] for m in p.get_received()]

    # Revoked after the connect check, before the socket joined its rooms: the
    # hook finds nobody, the re-check after the join refuses the connection.
    F = login('cook')
    real_check = app_module._socketio_authenticated
    def check_then_revoke():
        ok = real_check()
        mobile_auth.logout(F['refresh_token'])
        return ok
    app_module._socketio_authenticated = check_then_revoke
    raced = socket_for(F)
    app_module._socketio_authenticated = real_check
    raced_after = up(raced)
    raced_rooms = list(socketio.server.manager.get_participants(
        '/', 'family_' + family(F)))

    emit(logout_before=logout_before, logout_after=logout_after,
         bearer_before=bearer_before, bearer_after=bearer_after,
         reuse=reuse, reuse_after=reuse_after,
         changed=changed, change_after=change_after,
         reset=reset, reset_after=reset_after,
         revoked=revoked, device_after=device_after,
         gone=gone == sorted([family(ADMIN), family(P)]), plain_after=plain_after,
         plain_connected='connected' in plain_events,
         raced_after=raced_after, raced_rooms=len(raced_rooms))
"""


class TestFamilyRevocationClosesSockets(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.res = _result(_run(textwrap.dedent(_SCRIPT), JWT_SECRET_KEY=SECRET))

    def test_app_logout_closes_only_that_familys_socket(self):
        self.assertEqual(self.res['logout_before'], [True, True])
        self.assertEqual(self.res['logout_after'], [False, True])

    def test_a_bearer_socket_closes_with_its_family(self):
        self.assertEqual(self.res['bearer_before'], [True])
        self.assertEqual(self.res['bearer_after'], [False])

    def test_reuse_detection_closes_the_socket(self):
        self.assertEqual(self.res['reuse'], 401)
        self.assertEqual(self.res['reuse_after'], [False, True])

    def test_a_password_change_keeps_the_family_making_it(self):
        self.assertEqual(self.res['changed'], 200)
        self.assertEqual(self.res['change_after'], [True, False, False])

    def test_an_admin_reset_closes_every_family(self):
        self.assertEqual(self.res['reset'], 200)
        self.assertEqual(self.res['reset_after'], [False, False])

    def test_admin_device_revocation_closes_that_device_only(self):
        self.assertEqual(self.res['revoked'], 204)
        self.assertEqual(self.res['device_after'], [False, True])

    def test_a_plain_browser_session_is_unaffected(self):
        self.assertTrue(self.res['gone'])
        self.assertEqual(self.res['plain_after'], [True, False])
        self.assertTrue(self.res['plain_connected'])

    def test_a_revocation_racing_the_connect_refuses_it(self):
        self.assertEqual(self.res['raced_after'], [False])
        self.assertEqual(self.res['raced_rooms'], 0)


if __name__ == '__main__':
    unittest.main()
