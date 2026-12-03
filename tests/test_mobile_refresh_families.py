"""Refresh-token families: rotation, the grace window, reuse and revocation.

Forked local-mode interpreters, as in test_mobile_password_login. Each run
pins mobile_auth's clock, so the grace and expiry boundaries are exact rather
than racing the wall clock. PyJWT still checks iat and exp against real time,
which is why tokens are never issued in the future.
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
    import threading, time, types
    import jwt
    import database, mobile_auth, passwords
    from app import app, socketio

    PASSWORD = 'a properly long passphrase'
    app.config['TESTING'] = True
    T = int(time.time())
    clock = [T]
    mobile_auth.time = types.SimpleNamespace(time=lambda: clock[0])

    def hashed(password=PASSWORD):
        return passwords.hash_password(password)

    def login(username, password=PASSWORD, **extra):
        return app.test_client().post('/api/mobile/auth/login', json={
            'username': username, 'password': password, **extra})

    def claims(token):
        return jwt.decode(token, options={'verify_signature': False})

    def row(token):
        with database.get_db() as conn:
            found = conn.execute('SELECT * FROM mobile_refresh_tokens WHERE jti = ?',
                                 (claims(token)['jti'],)).fetchone()
        return dict(found) if found else None

    def count(sql, *params):
        with database.get_db() as conn:
            return conn.execute(sql, params).fetchone()[0]

    def me(access):
        return app.test_client().get('/api/mobile/me', headers={
            'Authorization': 'Bearer ' + access}).status_code

    def refresh(token):
        return app.test_client().post('/api/mobile/auth/refresh',
                                      json={'refresh_token': token})

    def status(result):
        return result[0].value
"""


def _run_families(script: str, **env) -> dict:
    env.setdefault('JWT_SECRET_KEY', SECRET)
    return _result(_run(textwrap.dedent(_PRELUDE) + textwrap.dedent(script), **env))


class TestIssuanceAndRotation(unittest.TestCase):
    """What a sign-in hands out, and every way a refresh token can be spent."""

    @classmethod
    def setUpClass(cls):
        cls.res = _run_families(r"""
            database.claim_first_local_admin('boss', hashed())

            first = login('boss', device_label='  Ada\u200b phone\x07\ud800 ' + 'x' * 80,
                          platform='android')
            A = first.get_json()
            a_row = row(A['refresh_token'])
            odd = login('boss', device_label=123, platform='windows').get_json()
            blank = login('boss', device_label=' \u200b ', platform='ios').get_json()
            odd_types = [login('boss', platform=[]), login('boss', platform={},
                                                           device_label=['x'])]

            # First rotation, over HTTP.
            rotated = refresh(A['refresh_token'])
            B = rotated.get_json()
            a_spent, b_row = row(A['refresh_token']), row(B['refresh_token'])

            # Two devices' worth of threads race on the same token.
            barrier, results = threading.Barrier(2), []
            def race():
                barrier.wait()
                results.append(mobile_auth.rotate(B['refresh_token']))
            threads = [threading.Thread(target=race) for _ in range(2)]
            [t.start() for t in threads]
            [t.join() for t in threads]
            C = results[0][1]
            fam = a_row['family_id']

            replay_a = mobile_auth.rotate(A['refresh_token'])
            clock[0] = T + 59
            at_59 = mobile_auth.rotate(A['refresh_token'])
            c_alive_at_59 = me(C['access_token'])
            clock[0] = T + 60
            at_60 = mobile_auth.rotate(A['refresh_token'])
            reuse_http = refresh(A['refresh_token']).status_code
            clock[0] = T

            emit(
                status=first.status_code,
                no_store=first.headers.get('Cache-Control'),
                header=jwt.get_unverified_header(A['access_token']),
                access_claims=list(claims(A['access_token'])),
                access=claims(A['access_token']),
                refresh=claims(A['refresh_token']),
                pair_keys=sorted(A),
                expires_in=A['expires_in'],
                a_row=a_row,
                odd_row=row(odd['refresh_token']),
                blank_row=row(blank['refresh_token']),
                boss_id=database.get_user('boss')['id'],
                odd_type_codes=[r.status_code for r in odd_types],
                odd_type_rows=[row(r.get_json()['refresh_token']) for r in odd_types],
                distinct_families=len({a_row['family_id'],
                                       row(odd['refresh_token'])['family_id'],
                                       row(blank['refresh_token'])['family_id']}),
                rotated_status=rotated.status_code,
                rotated_no_store=rotated.headers.get('Cache-Control'),
                a_spent=a_spent, b_row=b_row,
                race=sorted(status(r) for r in results),
                race_identical=results[0][1] == results[1][1],
                rows_after_race=count(
                    'SELECT COUNT(*) FROM mobile_refresh_tokens WHERE family_id = ?', fam),
                live_tips=count('SELECT COUNT(*) FROM mobile_refresh_tokens '
                                'WHERE family_id = ? AND used_at IS NULL', fam),
                replay_a=status(replay_a), replay_a_is_c=replay_a[1] == C,
                at_59=status(at_59), at_59_is_c=at_59[1] == C,
                c_alive_at_59=c_alive_at_59,
                at_60=status(at_60), at_60_pair=at_60[1],
                reuse_http=reuse_http,
                c_access_after=me(C['access_token']),
                c_refresh_after=status(mobile_auth.rotate(C['refresh_token'])),
                family_revoked=count('SELECT COUNT(*) FROM mobile_refresh_tokens '
                                     'WHERE family_id = ? AND revoked_at IS NULL', fam),
                sibling_alive=me(odd['access_token']),
            )
        """)

    def test_sign_in_returns_a_pair_that_is_not_cached(self):
        self.assertEqual(self.res['status'], 200)
        self.assertEqual(self.res['no_store'], 'no-store')
        self.assertEqual(self.res['pair_keys'],
                         ['access_token', 'account_id', 'expires_in', 'refresh_token', 'token_type'])
        self.assertEqual(self.res['expires_in'], 900)

    def test_claims_are_exact_and_in_a_fixed_order(self):
        self.assertEqual(self.res['header'], {'alg': 'HS256', 'typ': 'JWT'})
        self.assertEqual(self.res['access_claims'],
                         ['sub', 'iat', 'type', 'exp', 'jti', 'fam'])
        access, refresh, row = self.res['access'], self.res['refresh'], self.res['a_row']
        self.assertEqual(refresh, {
            'sub': 'boss', 'iat': row['issued_at'], 'type': 'refresh',
            'exp': row['expires_at'], 'jti': row['jti'], 'fam': row['family_id']})
        self.assertEqual(access['jti'], row['jti'] + '.a')
        self.assertEqual(access['exp'], row['issued_at'] + 900)
        self.assertEqual(row['expires_at'], row['issued_at'] + 30 * 86400)
        self.assertEqual(row['created_at'], row['issued_at'])
        self.assertNotIn('adm', access)

    def test_device_metadata_is_sanitised(self):
        self.assertEqual(self.res['a_row']['device_label'], 'Ada phone ' + 'x' * 54)
        self.assertEqual(self.res['a_row']['platform'], 'android')
        self.assertIsNone(self.res['odd_row']['device_label'])
        self.assertEqual(self.res['odd_row']['platform'], 'other')
        self.assertIsNone(self.res['blank_row']['device_label'])
        self.assertEqual(self.res['blank_row']['platform'], 'ios')
        self.assertEqual(self.res['distinct_families'], 3)

    def test_a_platform_of_the_wrong_type_signs_in_as_other(self):
        self.assertEqual(self.res['odd_type_codes'], [200, 200])
        for stored in self.res['odd_type_rows']:
            self.assertEqual(stored['platform'], 'other')
            self.assertIsNone(stored['device_label'])

    def test_a_family_is_bound_to_the_account_id(self):
        self.assertEqual(self.res['a_row']['user_id'], self.res['boss_id'])

    def test_first_rotation_links_and_copies_the_family(self):
        self.assertEqual(self.res['rotated_status'], 200)
        self.assertEqual(self.res['rotated_no_store'], 'no-store')
        a, b = self.res['a_spent'], self.res['b_row']
        self.assertIsNotNone(a['used_at'])
        self.assertEqual(a['replaced_by'], b['jti'])
        for column in ('family_id', 'username', 'user_id', 'created_at', 'device_label',
                       'platform'):
            self.assertEqual(b[column], a[column], column)
        self.assertIsNone(b['used_at'])

    def test_a_race_on_one_token_yields_one_identical_successor(self):
        self.assertEqual(self.res['race'], ['fresh', 'grace'])
        self.assertTrue(self.res['race_identical'])
        self.assertEqual(self.res['rows_after_race'], 3)
        self.assertEqual(self.res['live_tips'], 1)

    def test_a_replay_in_the_grace_window_returns_the_current_tip(self):
        self.assertEqual(self.res['replay_a'], 'grace')
        self.assertTrue(self.res['replay_a_is_c'])
        self.assertEqual(self.res['at_59'], 'grace')
        self.assertTrue(self.res['at_59_is_c'])
        self.assertEqual(self.res['c_alive_at_59'], 200)

    def test_a_replay_after_the_window_ends_the_family(self):
        self.assertEqual(self.res['at_60'], 'reuse')
        self.assertIsNone(self.res['at_60_pair'])
        self.assertEqual(self.res['reuse_http'], 401)
        self.assertEqual(self.res['c_access_after'], 401)
        self.assertEqual(self.res['c_refresh_after'], 'revoked')
        self.assertEqual(self.res['family_revoked'], 0)
        self.assertEqual(self.res['sibling_alive'], 200)


class TestExpiryAndRejection(unittest.TestCase):
    """Expiry, the 90-day cap, and tokens that never belonged to a family."""

    @classmethod
    def setUpClass(cls):
        cls.res = _run_families("""
            database.claim_first_local_admin('boss', hashed())

            # Expiry is judged by the clock read under the lock.
            short = login('boss').get_json()
            clock[0] = T + 30 * 86400
            expired = mobile_auth.rotate(short['refresh_token'])
            clock[0] = T

            # The family cap: created 90 days ago, less 100 seconds.
            capped = login('boss').get_json()
            with database.get_db() as conn:
                conn.execute('UPDATE mobile_refresh_tokens SET created_at = ? WHERE jti = ?',
                             (T - 90 * 86400 + 100, claims(capped['refresh_token'])['jti']))
                conn.commit()
            near_cap = mobile_auth.rotate(capped['refresh_token'])
            cap_row = row(near_cap[1]['refresh_token'])
            clock[0] = T + 100
            past_cap = mobile_auth.rotate(near_cap[1]['refresh_token'])
            clock[0] = T

            # A spent predecessor whose JWT has itself expired: no pair, and no
            # revocation either, even though it is past the grace window.
            fam = login('boss').get_json()
            successor = mobile_auth.rotate(fam['refresh_token'])[1]
            with database.get_db() as conn:
                conn.execute('UPDATE mobile_refresh_tokens SET expires_at = ?, used_at = ? '
                             'WHERE jti = ?',
                             (T - 10, T - 1000, claims(fam['refresh_token'])['jti']))
                conn.commit()
            with database.get_db() as conn:
                stale = mobile_auth._derive_pair(conn.cursor(), row(fam['refresh_token']))['refresh_token']
            stale_rotate = mobile_auth.rotate(stale)
            mobile_auth.logout(stale)
            successor_alive = me(successor['access_token'])

            live = login('boss').get_json()
            c = claims(live['refresh_token'])
            def forge(**changes):
                body = {**c, **changes}
                body = {k: v for k, v in body.items() if v is not None}
                return jwt.encode(body, mobile_auth.os.environ['JWT_SECRET_KEY'],
                                  algorithm='HS256')
            legacy_refresh = jwt.encode(
                {'sub': 'boss', 'adm': True, 'iat': T, 'type': 'refresh', 'exp': T + 600},
                mobile_auth.os.environ['JWT_SECRET_KEY'], algorithm='HS256')
            legacy_access = jwt.encode(
                {'sub': 'boss', 'adm': True, 'iat': T, 'type': 'access', 'exp': T + 600},
                mobile_auth.os.environ['JWT_SECRET_KEY'], algorithm='HS256')
            rejected = {
                'wrong_type': mobile_auth.rotate(live['access_token']),
                'legacy': mobile_auth.rotate(legacy_refresh),
                'unknown_jti': mobile_auth.rotate(forge(jti='nope')),
                'other_sub': mobile_auth.rotate(forge(sub='cook')),
                'other_fam': mobile_auth.rotate(forge(fam='other')),
                'float_iat': mobile_auth.rotate(forge(iat=float(c['iat']))),
                'no_jti': mobile_auth.rotate(forge(jti=None)),
                'garbage': mobile_auth.rotate('garbage'),
                'not_a_string': mobile_auth.rotate(12),
                'foreign_key': mobile_auth.rotate(jwt.encode(
                    c, 'some-other-key-that-is-long-enough-to-sign', algorithm='HS256')),
            }
            client = app.test_client()
            http = [
                client.post('/api/mobile/auth/refresh', json=['not', 'an', 'object']).status_code,
                client.post('/api/mobile/auth/refresh', json={'refresh_token': 5}).status_code,
                client.post('/api/mobile/auth/refresh', json={}).status_code,
                client.post('/api/mobile/auth/refresh', data='x').status_code,
            ]
            error = client.post('/api/mobile/auth/refresh', json={}).get_json()

            emit(
                expired=status(expired),
                near_cap=status(near_cap),
                cap_expires=cap_row['expires_at'] - T,
                cap_expires_in=near_cap[1]['expires_in'],
                past_cap=status(past_cap),
                stale_rotate=status(stale_rotate),
                successor_alive=successor_alive,
                rejected={k: status(v) for k, v in rejected.items()},
                rejected_pairs=[v[1] for v in rejected.values()],
                legacy_access=me(legacy_access),
                live_still_works=me(live['access_token']),
                http=http,
                error=error,
            )
        """)

    def test_expiry_is_judged_after_the_lock(self):
        self.assertEqual(self.res['expired'], 'expired')

    def test_the_family_never_outlives_ninety_days(self):
        self.assertEqual(self.res['near_cap'], 'fresh')
        self.assertEqual(self.res['cap_expires'], 100)
        # The access token is clipped to the refresh token's life as well.
        self.assertEqual(self.res['cap_expires_in'], 100)
        self.assertEqual(self.res['past_cap'], 'expired')

    def test_an_expired_token_neither_mints_nor_revokes(self):
        self.assertEqual(self.res['stale_rotate'], 'expired')
        self.assertEqual(self.res['successor_alive'], 200)

    def test_tokens_outside_a_family_are_invalid(self):
        for name, value in self.res['rejected'].items():
            self.assertEqual(value, 'invalid', name)
        self.assertEqual(self.res['rejected_pairs'], [None] * len(self.res['rejected']))
        # Installs from before families sign in again.
        self.assertEqual(self.res['legacy_access'], 401)
        self.assertEqual(self.res['live_still_works'], 200)

    def test_refresh_rejects_every_malformed_body_with_one_answer(self):
        self.assertEqual(self.res['http'], [401, 401, 401, 401])
        self.assertEqual(self.res['error'], {'error': 'Invalid or expired refresh token'})


class TestRevocation(unittest.TestCase):
    """Logout, account deletion and password changes."""

    @classmethod
    def setUpClass(cls):
        cls.res = _run_families("""
            from contextlib import contextmanager
            import app as app_module
            database.claim_first_local_admin('boss', hashed())
            client = app.test_client()
            LOGOUT = '/api/mobile/auth/logout'

            # Logout is per family and idempotent.
            one, two = login('boss').get_json(), login('boss').get_json()
            logout_codes = [client.post(LOGOUT, json={'refresh_token': one['refresh_token']}).status_code
                            for _ in range(2)]
            after_logout = [me(one['access_token']), me(two['access_token'])]
            bad_logout = [
                client.post(LOGOUT, json={'refresh_token': ''}).status_code,
                client.post(LOGOUT, json={'refresh_token': 7}).status_code,
                client.post(LOGOUT, json=['x']).status_code,
                client.post(LOGOUT, json={'refresh_token': 'garbage'}).status_code,
            ]
            bad_logout_error = client.post(LOGOUT, json={}).get_json()

            # A spent predecessor can still sign its device out.
            three = login('boss').get_json()
            three_next = mobile_auth.rotate(three['refresh_token'])[1]
            clock[0] = T + 3600
            mobile_auth.logout(three['refresh_token'])
            clock[0] = T
            predecessor_logout = me(three_next['access_token'])

            # Deleting and recreating an account does not revive its sign-ins.
            database.create_local_user('cook', hashed())
            stale_user = database.get_user('cook')
            cook = login('cook').get_json()
            database.delete_user('cook')
            database.create_local_user('cook', hashed())
            recreated = [me(cook['access_token']), refresh(cook['refresh_token']).status_code]
            stale_start = mobile_auth.start_family('cook', user_id=stale_user['id'])
            real_auth = app_module._authenticate_password
            app_module._authenticate_password = lambda username, password: stale_user
            stale_login = login('cook')
            app_module._authenticate_password = real_auth
            fresh_cook = me(login('cook').get_json()['access_token'])

            # An account row removed behind the app's back, without
            # delete_user, so nothing revokes its families.
            database.create_local_user('baker', hashed())
            baker_id = database.get_user('baker')['id']
            spent = login('baker').get_json()
            tip = mobile_auth.rotate(spent['refresh_token'])[1]
            with database.get_db() as conn:
                conn.execute("DELETE FROM users WHERE username = 'baker'")
                conn.commit()
            baker_gone = [status(mobile_auth.rotate(tip['refresh_token'])),
                          status(mobile_auth.rotate(spent['refresh_token'])),
                          me(tip['access_token'])]
            database.create_local_user('baker', hashed())
            baker_new_id = database.get_user('baker')['id']
            baker_back = [status(mobile_auth.rotate(tip['refresh_token'])),
                          refresh(tip['refresh_token']).status_code,
                          me(tip['access_token'])]
            baker_unrevoked = count(
                "SELECT COUNT(*) FROM mobile_refresh_tokens "
                "WHERE username = 'baker' AND revoked_at IS NULL")
            baker_fresh = me(login('baker').get_json()['access_token'])

            # Self-service change from the app keeps the caller's own family.
            mine, other = login('boss').get_json(), login('boss').get_json()
            changed = client.post('/api/me/password', json={
                'current_password': PASSWORD, 'new_password': PASSWORD + '!'},
                headers={'Authorization': 'Bearer ' + mine['access_token']})
            after_change = [me(mine['access_token']), me(other['access_token']),
                            me(two['access_token'])]
            NEW = PASSWORD + '!'

            # From a browser session, every app sign-in ends.
            browser = app.test_client()
            with browser.session_transaction() as s:
                s['user'] = 'boss'
            browser.post('/api/me/password', json={
                'current_password': NEW, 'new_password': PASSWORD})
            after_browser_change = me(mine['access_token'])

            # An admin reset ends all of the other account's sign-ins.
            k1, k2 = login('cook').get_json(), login('cook').get_json()
            admin = login('boss').get_json()
            reset = client.patch('/api/users/cook', json={'password': NEW},
                                 headers={'Authorization': 'Bearer ' + admin['access_token']})
            after_reset = [me(k1['access_token']), me(k2['access_token']),
                           me(admin['access_token'])]

            # One Bearer read per request, hits and misses alike.
            reads = []
            real_get_db = mobile_auth.get_db
            mobile_auth.get_db = lambda: (reads.append(1), real_get_db())[1]
            header = {'Authorization': 'Bearer ' + admin['access_token']}
            jobs = client.get('/api/jobs', headers=header).status_code
            hit_reads = len(reads)
            del reads[:]
            denied = client.get('/api/jobs', headers={
                'Authorization': 'Bearer ' + one['access_token']}).status_code
            miss_reads = len(reads)
            mobile_auth.get_db = real_get_db

            # The Socket.IO handshake goes through the same check.
            live_socket = socketio.test_client(app, headers=header)
            live_connected = live_socket.is_connected()
            live_socket.disconnect()
            mobile_auth.logout(admin['refresh_token'])
            dead_socket = socketio.test_client(app, headers=header)

            emit(
                logout_codes=logout_codes, after_logout=after_logout,
                bad_logout=bad_logout, bad_logout_error=bad_logout_error,
                predecessor_logout=predecessor_logout,
                recreated=recreated, stale_start=stale_start,
                stale_login=[stale_login.status_code, stale_login.get_json()],
                fresh_cook=fresh_cook,
                baker_gone=baker_gone, baker_back=baker_back,
                baker_new_id=baker_new_id != baker_id,
                baker_unrevoked=baker_unrevoked, baker_fresh=baker_fresh,
                cook_rows_left=count(
                    "SELECT COUNT(*) FROM mobile_refresh_tokens WHERE jti = ?",
                    claims(cook['refresh_token'])['jti']),
                changed=changed.status_code, after_change=after_change,
                after_browser_change=after_browser_change,
                reset=reset.status_code, after_reset=after_reset,
                jobs=jobs, hit_reads=hit_reads, denied=denied, miss_reads=miss_reads,
                live_connected=live_connected,
                dead_connected=dead_socket.is_connected(),
            )
        """)

    def test_logout_is_idempotent_and_ends_only_that_family(self):
        self.assertEqual(self.res['logout_codes'], [204, 204])
        self.assertEqual(self.res['after_logout'], [401, 200])

    def test_logout_needs_a_token_string_and_never_says_more(self):
        self.assertEqual(self.res['bad_logout'], [400, 400, 400, 204])
        self.assertEqual(self.res['bad_logout_error'],
                         {'error': 'Invalid or expired refresh token'})

    def test_a_spent_predecessor_can_log_its_family_out(self):
        self.assertEqual(self.res['predecessor_logout'], 401)

    def test_a_recreated_account_does_not_inherit_sign_ins(self):
        self.assertEqual(self.res['recreated'], [401, 401])
        # delete_user deletes the rows rather than revoking them.
        self.assertEqual(self.res['cook_rows_left'], 0)
        self.assertIsNone(self.res['stale_start'])
        self.assertEqual(self.res['stale_login'],
                         [401, {'error': 'Invalid username or password.'}])
        self.assertEqual(self.res['fresh_cook'], 200)

    def test_a_family_dies_with_its_account_row_even_unrevoked(self):
        self.assertEqual(self.res['baker_gone'], ['invalid', 'invalid', 401])
        self.assertTrue(self.res['baker_new_id'])
        self.assertEqual(self.res['baker_back'], ['invalid', 401, 401])
        # Nothing revoked these rows; the account id alone refuses them.
        self.assertEqual(self.res['baker_unrevoked'], 2)
        self.assertEqual(self.res['baker_fresh'], 200)

    def test_a_password_change_signs_out_the_other_devices(self):
        self.assertEqual(self.res['changed'], 200)
        self.assertEqual(self.res['after_change'], [200, 401, 401])
        self.assertEqual(self.res['after_browser_change'], 401)

    def test_an_admin_reset_signs_out_every_device_of_that_account(self):
        self.assertEqual(self.res['reset'], 200)
        self.assertEqual(self.res['after_reset'], [401, 401, 200])

    def test_a_bearer_request_reads_the_database_once(self):
        self.assertEqual(self.res['jobs'], 200)
        self.assertEqual(self.res['hit_reads'], 1)
        self.assertEqual(self.res['denied'], 401)
        self.assertEqual(self.res['miss_reads'], 1)

    def test_a_revoked_family_cannot_open_a_socket(self):
        self.assertTrue(self.res['live_connected'])
        self.assertFalse(self.res['dead_connected'])


class TestPruningAndMigration(unittest.TestCase):
    """Rows go once past expiry plus the grace margin, and re-running init is safe."""

    @classmethod
    def setUpClass(cls):
        cls.res = _run_families("""
            NOW = T
            database.time = types.SimpleNamespace(time=lambda: NOW)
            with database.get_db() as conn:
                for jti, expires in (('gone', NOW - 60), ('kept', NOW - 59), ('live', NOW + 10)):
                    conn.execute(
                        '''INSERT INTO mobile_refresh_tokens
                               (jti, family_id, username, user_id, platform,
                                created_at, issued_at, expires_at)
                           VALUES (?, ?, 'boss', 1, 'other', ?, ?, ?)''',
                        (jti, 'fam-' + jti, NOW - 100, NOW - 100, expires))
                conn.commit()
            database.init_db()
            database.init_db()
            with database.get_db() as conn:
                left = [r[0] for r in conn.execute(
                    'SELECT jti FROM mobile_refresh_tokens ORDER BY jti')]
                indexes = sorted(r[0] for r in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'index' "
                    "AND tbl_name = 'mobile_refresh_tokens' AND name LIKE 'idx_%'"))
            emit(left=left, indexes=indexes,
                 pruned_again=database.delete_expired_mobile_refresh_tokens())
        """)

    def test_rows_go_at_the_retention_boundary_and_not_before(self):
        self.assertEqual(self.res['left'], ['kept', 'live'])
        self.assertEqual(self.res['pruned_again'], 0)

    def test_the_migration_is_idempotent(self):
        self.assertEqual(self.res['indexes'], [
            'idx_mobile_refresh_expiry', 'idx_mobile_refresh_family',
            'idx_mobile_refresh_tip', 'idx_mobile_refresh_user'])


class TestDisabled(unittest.TestCase):
    def test_refresh_and_logout_are_unavailable_without_a_signing_key(self):
        res = _run_families("""
            client = app.test_client()
            emit(codes=[client.post(path, json={'refresh_token': 'x'}).status_code
                        for path in ('/api/mobile/auth/refresh', '/api/mobile/auth/logout')])
        """, JWT_SECRET_KEY='')
        self.assertEqual(res['codes'], [503, 503])


if __name__ == '__main__':
    unittest.main()
