"""Account deletion: self-service (DELETE /api/me) and the admin path.

Google Play requires that a user can delete their own account and its data.
Forked interpreters, as in test_user_admin: AUTH_MODE is fixed when `app` is
imported, and both modes are exercised here.
"""

import os
import sys
import textwrap
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'ui'))

from app_harness import result as _result, run as _run  # noqa: E402

PASSWORD = 'a properly long passphrase'
SECRET = 'test-only-signing-key-of-adequate-length-0123456789'
OIDC = dict(AUTH_MODE='oidc', OIDC_ISSUER_URL='https://idp.example.test',
            OIDC_CLIENT_ID='cid', OIDC_CLIENT_SECRET='secret')

_PRELUDE = f"""
    import database, login_throttle, mobile_auth, passwords
    import app_login_codes
    from app import app

    PASSWORD = {PASSWORD!r}
    app.config['TESTING'] = True

    def hashed(password=PASSWORD):
        return passwords.hash_password(password)

    def sign_in(username):
        client = app.test_client()
        resp = client.post('/auth/local/login',
                           json={{'username': username, 'password': PASSWORD}})
        assert resp.status_code == 200, (username, resp.status_code, resp.data)
        return client

    def oidc_session(username, *, is_admin=False, sub=None):
        # What /auth/callback leaves behind: the upserted row and its session.
        user = database.upsert_oidc_user(sub=sub or 'sub-' + username,
                                         username=username, is_admin=is_admin)
        client = app.test_client()
        with client.session_transaction() as sess:
            sess['user'] = user['username']
            sess['is_admin'] = is_admin
            sess['uid'] = user['id']
        return client

    def bearer(access):
        return {{'Authorization': 'Bearer ' + access}}

    def count(sql, *params):
        with database.get_db() as conn:
            return conn.execute(sql, params).fetchone()[0]

    OWNED = {{
        'mobile_refresh_tokens': 'username', 'mobile_web_session_codes': 'username',
        'mobile_app_login_codes': 'username', 'push_subscriptions': 'username',
        'user_recipe_meta': 'username', 'cook_log': 'username',
        'ics_tokens': 'username', 'share_links': 'created_by',
        'recipe_history': 'user_id', 'recipe_jobs': 'user_id',
        'pending_uploads': 'user_id', 'users': 'username',
    }}

    def owned_rows(username):
        return {{table: count(f'SELECT COUNT(*) FROM {{table}} WHERE {{col}} = ?', username)
                for table, col in OWNED.items()}}

    def seed_data(client, username, headers=None):
        # One row in every per-user table, through the real endpoints where
        # there are any. Returns the shared recipe's id.
        headers = headers or {{}}
        rid = client.post('/api/kitchen/recipes', headers=headers, json={{
            'name': 'Soup of ' + username, 'ingredients': ['1 onion'], 'steps': ['Cook.'],
        }}).get_json()['id']
        client.put(f'/api/kitchen/recipes/{{rid}}/me', headers=headers,
                   json={{'favorite': True, 'rating': 5, 'note': 'private'}})
        client.post(f'/api/kitchen/recipes/{{rid}}/cooked', headers=headers, json={{}})
        share = client.post(f'/api/kitchen/recipes/{{rid}}/share', headers=headers).get_json()['url']
        ics = client.post('/api/kitchen/plan/ics', headers=headers).get_json()['url']
        database.save_push_subscription(username, 'https://push.test/' + username, 'k', 'a')
        job_id = database.create_job('https://example.test/' + username, user_id=username)
        database.create_history_entry(job_id, 'https://example.test/' + username, None,
                                      'Mine', None, None, None, 'success', user_id=username)
        with database.get_db() as conn:
            conn.execute("INSERT INTO pending_uploads (id, job_id, recipe_data, user_id) "
                         "VALUES (?, ?, '{{}}', ?)", ('up-' + username, job_id, username))
            conn.commit()
        user = database.get_user(username)
        app_login_codes.issue(user_id=user['id'], username=username, code_challenge='c' * 43)
        return rid, share.rsplit('/', 1)[1], ics.rsplit('/ics/', 1)[1]
"""


def _script(script: str, **env) -> dict:
    env.setdefault('JWT_SECRET_KEY', SECRET)
    env.setdefault('KITCHEN_BACKFILL', 'false')
    return _result(_run(textwrap.dedent(_PRELUDE) + textwrap.dedent(script), **env))


class TestLocalSelfDeletion(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.res = _script("""
            database.claim_first_local_admin('boss', hashed())
            database.create_local_user('cook', hashed(), is_admin=False)
            boss, cook = sign_in('boss'), sign_in('cook')
            app_pair = app.test_client().post('/api/mobile/auth/login', json={
                'username': 'cook', 'password': PASSWORD}).get_json()
            web_code = app.test_client().post(
                '/api/mobile/web-session',
                headers=bearer(app_pair['access_token'])).get_json()['code']
            rid, share_token, ics_token = seed_data(cook, 'cook')
            with database.get_db() as conn:
                conn.execute("INSERT INTO recipe_history (url, status, user_id) "
                             "VALUES ('https://legacy.test', 'success', NULL)")
                conn.commit()
            before = owned_rows('cook')

            wrong = cook.delete('/api/me', json={'password': 'not it'})
            missing = cook.delete('/api/me', json={})
            survived_wrong = database.get_user('cook') is not None
            # Throttled like sign-in: after enough misses the right password waits.
            for _ in range(10):
                cook.delete('/api/me', json={'password': 'not it'})
            throttled = cook.delete('/api/me', json={'password': PASSWORD})
            throttled_retry_after = throttled.headers.get('Retry-After')
            login_throttle.clear_all()

            # A second cookie for the same account, to prove old sessions die.
            other_cookie = sign_in('cook')
            ok = cook.delete('/api/me', json={'password': PASSWORD})

            refresh = app.test_client().post(
                '/api/mobile/auth/refresh', json={'refresh_token': app_pair['refresh_token']})
            redeem = app.test_client().get('/auth/app-session', query_string={'code': web_code},
                                           headers={'X-PAR-Handoff': '1'})

            # Same name, new account: nothing of the old one carries over.
            database.create_local_user('cook', hashed(), is_admin=False)
            emit(
                before=before, wrong=wrong.status_code, missing=missing.status_code,
                survived_wrong=survived_wrong,
                throttled=throttled.status_code, throttled_retry_after=throttled_retry_after,
                ok=ok.status_code, ok_body=ok.get_json(), ok_cache=ok.headers.get('Cache-Control'),
                old_cookie=cook.get('/api/me').status_code,
                other_cookie=other_cookie.get('/api/me').status_code,
                other_cookie_after_recreate=other_cookie.get('/api/jobs').status_code,
                bearer=app.test_client().get('/api/me', headers=bearer(
                    app_pair['access_token'])).status_code,
                refresh=refresh.status_code,
                redeem_location=redeem.headers.get('Location', ''),
                after={k: v for k, v in owned_rows('cook').items() if k != 'users'},
                share=app.test_client().get('/api/public/share/' + share_token).status_code,
                ics=app.test_client().get('/ics/' + ics_token).status_code,
                recipe_kept=boss.get(f'/api/kitchen/recipes/{rid}').status_code,
                recipe_author=count('SELECT COUNT(*) FROM recipes WHERE created_by IS NULL'),
                legacy_kept=count('SELECT COUNT(*) FROM recipe_history WHERE user_id IS NULL'),
                boss_ok=boss.get('/api/me').status_code,
            )
        """, AUTH_MODE='local')

    def test_wrong_or_missing_password_is_refused(self):
        self.assertEqual(self.res['wrong'], 403)
        self.assertEqual(self.res['missing'], 403)
        self.assertTrue(self.res['survived_wrong'])

    def test_password_check_is_throttled(self):
        self.assertEqual(self.res['throttled'], 429)
        self.assertTrue(self.res['throttled_retry_after'])

    def test_right_password_deletes(self):
        self.assertEqual(self.res['ok'], 200, self.res['ok_body'])
        self.assertEqual(self.res['ok_body'], {'status': 'deleted', 'username': 'cook'})
        self.assertIn('no-store', self.res['ok_cache'])

    def test_every_owned_row_was_seeded_then_removed(self):
        self.assertTrue(all(self.res['before'].values()), self.res['before'])
        self.assertEqual(set(self.res['after'].values()), {0}, self.res['after'])

    def test_old_sessions_and_tokens_stop_working(self):
        self.assertEqual(self.res['old_cookie'], 401)
        self.assertEqual(self.res['other_cookie'], 401)
        # The cookie is bound to the account row, not just the name.
        self.assertEqual(self.res['other_cookie_after_recreate'], 401)
        self.assertEqual(self.res['bearer'], 401)
        self.assertEqual(self.res['refresh'], 401)
        self.assertIn('/login', self.res['redeem_location'])

    def test_public_links_die_but_the_shared_recipe_stays(self):
        self.assertEqual(self.res['share'], 404)
        self.assertEqual(self.res['ics'], 404)
        self.assertEqual(self.res['recipe_kept'], 200)
        self.assertEqual(self.res['recipe_author'], 1)
        self.assertEqual(self.res['legacy_kept'], 1)
        self.assertEqual(self.res['boss_ok'], 200)


class TestLocalGuardsAndBearer(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.res = _script("""
            database.claim_first_local_admin('boss', hashed())
            database.create_local_user('cook', hashed(), is_admin=False)
            boss = sign_in('boss')
            last_admin = boss.delete('/api/me', json={'password': PASSWORD})

            # Admin path: no self-delete, other accounts can go.
            admin_self = boss.delete('/api/users/boss')
            database.create_local_user('chef', hashed(), is_admin=True)
            chef_cookie = sign_in('chef')
            from app import socketio
            chef_socket = socketio.test_client(app, flask_test_client=chef_cookie)
            socket_before = chef_socket.is_connected()
            admin_other = boss.delete('/api/users/chef')
            socket_after = chef_socket.is_connected()
            chef_after = chef_cookie.get('/api/me').status_code
            not_admin = sign_in('cook').delete('/api/users/boss')

            # Bearer caller: the Android app has no cookie.
            pair = app.test_client().post('/api/mobile/auth/login', json={
                'username': 'cook', 'password': PASSWORD}).get_json()
            via_bearer = app.test_client().delete(
                '/api/me', headers=bearer(pair['access_token']), json={'password': PASSWORD})
            emit(
                last_admin=last_admin.status_code, last_admin_error=last_admin.get_json()['error'],
                boss_kept=database.get_user('boss') is not None,
                admin_self=admin_self.status_code, admin_self_error=admin_self.get_json()['error'],
                admin_other=admin_other.status_code, chef_after=chef_after,
                socket_before=socket_before, socket_after=socket_after,
                chef_gone=database.get_user('chef') is None,
                not_admin=not_admin.status_code,
                via_bearer=via_bearer.status_code,
                cook_gone=database.get_user('cook') is None,
                bearer_after=app.test_client().get(
                    '/api/mobile/me', headers=bearer(pair['access_token'])).status_code,
                anon=app.test_client().delete('/api/me', json={}).status_code,
            )
        """, AUTH_MODE='local')

    def test_last_admin_is_refused_with_a_clear_message(self):
        self.assertEqual(self.res['last_admin'], 400)
        self.assertIn('another account an admin', self.res['last_admin_error'])
        self.assertTrue(self.res['boss_kept'])

    def test_admin_path_points_self_deletion_to_settings(self):
        self.assertEqual(self.res['admin_self'], 400)
        self.assertIn('Delete my account', self.res['admin_self_error'])

    def test_admin_deletes_another_account_and_its_session(self):
        self.assertEqual(self.res['admin_other'], 200)
        self.assertTrue(self.res['chef_gone'])
        self.assertEqual(self.res['chef_after'], 401)
        self.assertEqual(self.res['not_admin'], 403)

    def test_live_sockets_are_disconnected(self):
        self.assertTrue(self.res['socket_before'])
        self.assertFalse(self.res['socket_after'])

    def test_bearer_caller_can_delete_its_account(self):
        self.assertEqual(self.res['via_bearer'], 200)
        self.assertTrue(self.res['cook_gone'])
        self.assertEqual(self.res['bearer_after'], 401)
        self.assertEqual(self.res['anon'], 401)


class TestOidcDeletion(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.res = _script("""
            boss = oidc_session('boss', is_admin=True)
            cook = oidc_session('cook')
            rid, share_token, ics_token = seed_data(cook, 'cook')
            pair = mobile_auth.start_family('cook', user_id=database.get_user('cook')['id'])
            app.test_client().post('/api/mobile/web-session', headers=bearer(pair['access_token']))
            before = owned_rows('cook')
            second_cookie = oidc_session('cook')

            wrong = cook.delete('/api/me', json={'username': 'Cook'})
            password = cook.delete('/api/me', json={'password': PASSWORD})
            ok = cook.delete('/api/me', json={'username': 'cook'})
            old_cookie = second_cookie.get('/api/me').status_code
            refresh = app.test_client().post(
                '/api/mobile/auth/refresh', json={'refresh_token': pair['refresh_token']})
            # The next SSO sign-in starts a fresh, empty account.
            fresh = oidc_session('cook')
            fresh_me = fresh.get('/api/me').status_code
            fresh_rows = {k: v for k, v in owned_rows('cook').items() if k != 'users'}

            last_admin = boss.delete('/api/me', json={'username': 'boss'})
            admin_self = boss.delete('/api/users/boss')
            chef = oidc_session('chef')
            admin_other = boss.delete('/api/users/chef')
            created = boss.post('/api/users', json={'username': 'nope', 'password': PASSWORD})
            emit(
                before=before, wrong=wrong.status_code, password=password.status_code,
                ok=ok.status_code, old_cookie=old_cookie, refresh=refresh.status_code,
                fresh_me=fresh_me, fresh_rows=fresh_rows,
                last_admin=last_admin.status_code,
                admin_self=admin_self.status_code,
                admin_other=admin_other.status_code,
                chef_after=chef.get('/api/me').status_code,
                created=created.status_code,
                recipe_kept=boss.get(f'/api/kitchen/recipes/{rid}').status_code,
            )
        """, **OIDC)

    def test_username_must_match_exactly(self):
        self.assertEqual(self.res['wrong'], 403)
        self.assertEqual(self.res['password'], 403)

    def test_typed_username_deletes_and_ends_sessions(self):
        self.assertTrue(all(self.res['before'].values()), self.res['before'])
        self.assertEqual(self.res['ok'], 200)
        self.assertEqual(self.res['old_cookie'], 401)
        self.assertEqual(self.res['refresh'], 401)
        self.assertEqual(self.res['recipe_kept'], 200)

    def test_next_sign_in_is_a_fresh_empty_account(self):
        self.assertEqual(self.res['fresh_me'], 200)
        self.assertEqual(set(self.res['fresh_rows'].values()), {0}, self.res['fresh_rows'])

    def test_admin_path_works_under_oidc(self):
        self.assertEqual(self.res['last_admin'], 400)
        self.assertEqual(self.res['admin_self'], 400)
        self.assertEqual(self.res['admin_other'], 200)
        self.assertEqual(self.res['chef_after'], 401)
        # Creating accounts is still the provider's job.
        self.assertEqual(self.res['created'], 400)


class TestOidcCookieWithoutUid(unittest.TestCase):
    """A cookie from before sessions carried 'uid' still dies with its row."""

    @classmethod
    def setUpClass(cls):
        cls.res = _script("""
            database.upsert_oidc_user(sub='s1', username='old', is_admin=False)
            database.upsert_oidc_user(sub='s0', username='boss', is_admin=True)
            client = app.test_client()
            with client.session_transaction() as sess:
                sess['user'] = 'old'
                sess['is_admin'] = False
            before = client.get('/api/me').status_code
            database.delete_user('old')
            after = client.get('/api/me').status_code
            # The provider hands the name to someone else: still not this cookie.
            database.upsert_oidc_user(sub='s2', username='old', is_admin=False)
            emit(before=before, after=after,
                 reused=client.get('/api/me').status_code)
        """, **OIDC)

    def test_cookie_stops_working(self):
        self.assertEqual(self.res['before'], 200)
        self.assertEqual(self.res['after'], 401)

    def test_cookie_used_once_is_bound_to_its_row(self):
        self.assertEqual(self.res['reused'], 401)


class TestRunningJobOfDeletedAccount(unittest.TestCase):
    """An extraction still running when its account goes writes nothing back."""

    @classmethod
    def setUpClass(cls):
        cls.res = _script("""
            import job_manager as jmmod
            database.claim_first_local_admin('boss', hashed())
            database.create_local_user('cook', hashed(), is_admin=False)
            boss = sign_in('boss')
            jm = jmmod.get_job_manager()
            job_id = jm.create_new_job('https://example.test/soup', user_id='cook')
            deleted = boss.delete('/api/users/cook').status_code
            cancelled = jm.is_cancelled(job_id)
            # The worker reaches its end anyway: neither path may write rows.
            upload = jm.open_approval(job_id, {'name': 'Secret soup'}, None, [], 'mealie')
            jm.complete_job(job_id, {'name': 'Secret soup'}, None, 'mealie')
            database.create_pending_upload('late', job_id, {'name': 'x'}, None, [],
                                           'mealie', user_id=None, require_job=True)
            emit(deleted=deleted, cancelled=cancelled, upload=upload,
                 uploads=count('SELECT COUNT(*) FROM pending_uploads WHERE job_id = ?', job_id),
                 history=count('SELECT COUNT(*) FROM recipe_history WHERE job_id = ?', job_id))
        """)

    def test_job_is_stopped_and_leaves_nothing(self):
        self.assertEqual(self.res['deleted'], 200)
        self.assertTrue(self.res['cancelled'])
        self.assertIsNone(self.res['upload'])
        self.assertEqual(self.res['uploads'], 0)
        self.assertEqual(self.res['history'], 0)


if __name__ == '__main__':
    unittest.main()
