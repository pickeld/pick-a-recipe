"""Web Push notifications for recipe outcomes.

Covers the three things that would fail silently in production: keys that are
not stable (every subscription dies on restart), dead endpoints that are never
pruned (a failed request per device per recipe, forever), and the two auth
holes in the pre-existing endpoints.
"""

import base64
import os
import sys
import tempfile
import textwrap
import unittest
from types import SimpleNamespace

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, 'ui'))

os.environ['DATA_DIR'] = tempfile.mkdtemp()

from app_harness import result as _result, run as _run  # noqa: E402


class _ImmediateExecutor:
    """Runs submitted work inline so tests do not race the thread pool."""

    def __init__(self):
        self.submitted = 0

    def submit(self, fn, *args, **kwargs):
        self.submitted += 1
        fn(*args, **kwargs)


def _clear_subscriptions():
    from database import get_db
    with get_db() as conn:
        conn.execute('DELETE FROM push_subscriptions')
        conn.commit()


class TestVapidKeys(unittest.TestCase):
    """The key pair has to survive restarts and be shaped the way browsers want."""

    def setUp(self):
        import config as config_module
        import push
        self.push = push
        self.config_module = config_module
        for var in ('VAPID_PUBLIC_KEY', 'VAPID_PRIVATE_KEY'):
            os.environ.pop(var, None)

    def test_generated_public_key_is_an_uncompressed_p256_point(self):
        public, private = self.push.ensure_keys()
        self.assertTrue(public and private)

        raw = base64.urlsafe_b64decode(public + '=' * (-len(public) % 4))
        # PushManager rejects anything else, and it does so with an opaque
        # InvalidAccessError that gives no hint about the encoding.
        self.assertEqual(len(raw), 65)
        self.assertEqual(raw[0], 0x04)

    def test_keys_are_stable_across_calls(self):
        # A second pair would invalidate every existing subscription without
        # any visible error: the sends just stop being delivered.
        self.assertEqual(self.push.ensure_keys(), self.push.ensure_keys())

    def test_persisted_key_survives_a_config_reload(self):
        public, _ = self.push.ensure_keys()
        self.config_module.config.reload()
        self.assertEqual(self.push.ensure_keys()[0], public)

    def test_environment_overrides_the_stored_pair(self):
        os.environ['VAPID_PUBLIC_KEY'] = 'env-public'
        os.environ['VAPID_PRIVATE_KEY'] = 'env-private'
        try:
            self.assertEqual(self.push.ensure_keys(), ('env-public', 'env-private'))
        finally:
            del os.environ['VAPID_PUBLIC_KEY']
            del os.environ['VAPID_PRIVATE_KEY']

    def test_private_key_is_not_hardcoded_anywhere(self):
        # The pair is a credential. It must come from the environment or be
        # generated at runtime, never from a literal in the source.
        import inspect
        source = inspect.getsource(self.push) + inspect.getsource(self.config_module)
        _, private = self.push.ensure_keys()
        self.assertNotIn(private, source)


class TestSubscriptionOwnership(unittest.TestCase):
    """Endpoints arrive from the client, so deletes must be owner-scoped."""

    def setUp(self):
        _clear_subscriptions()

    def test_scoped_delete_refuses_another_users_endpoint(self):
        from database import (
            delete_push_subscription, get_push_subscriptions,
            save_push_subscription,
        )
        save_push_subscription('alice', 'https://push.example/alice', 'p', 'a')

        removed = delete_push_subscription(
            'https://push.example/alice', username='bob',
        )

        self.assertFalse(removed)
        self.assertEqual(len(get_push_subscriptions('alice')), 1)

    def test_scoped_delete_removes_your_own_endpoint(self):
        from database import (
            delete_push_subscription, get_push_subscriptions,
            save_push_subscription,
        )
        save_push_subscription('alice', 'https://push.example/alice', 'p', 'a')

        removed = delete_push_subscription(
            'https://push.example/alice', username='alice',
        )

        self.assertTrue(removed)
        self.assertEqual(get_push_subscriptions('alice'), [])


    def test_another_user_cannot_take_over_an_endpoint_without_its_keys(self):
        # Regression: ON CONFLICT(endpoint) moved the row to whoever posted it,
        # so quoting a victim's endpoint silently stopped their notifications.
        from database import get_push_subscriptions, save_push_subscription
        endpoint = 'https://push.example/alice'
        self.assertTrue(save_push_subscription('alice', endpoint, 'p', 'a'))

        self.assertIsNone(save_push_subscription('mallory', endpoint, 'other-p', 'other-a'))
        self.assertIsNone(save_push_subscription('mallory', endpoint, 'p', 'other-a'))

        self.assertEqual(get_push_subscriptions('alice'),
                         [{'endpoint': endpoint, 'p256dh': 'p', 'auth': 'a', 'lang': None}])
        self.assertEqual(get_push_subscriptions('mallory'), [])

    def test_the_same_browser_subscription_moves_to_the_new_user(self):
        # A shared browser keeps its subscription across sign-ins: the same
        # keys prove the caller holds it.
        from database import get_push_subscriptions, save_push_subscription
        endpoint = 'https://push.example/shared'
        save_push_subscription('alice', endpoint, 'p', 'a')

        self.assertTrue(save_push_subscription('bob', endpoint, 'p', 'a'))

        self.assertEqual(get_push_subscriptions('alice'), [])
        self.assertEqual(len(get_push_subscriptions('bob')), 1)

    def test_the_owner_can_refresh_their_own_keys(self):
        from database import get_push_subscriptions, save_push_subscription
        endpoint = 'https://push.example/alice'
        save_push_subscription('alice', endpoint, 'p', 'a')

        self.assertTrue(save_push_subscription('alice', endpoint, 'p2', 'a2'))

        self.assertEqual(get_push_subscriptions('alice'),
                         [{'endpoint': endpoint, 'p256dh': 'p2', 'auth': 'a2', 'lang': None}])

class TestAddColumnMigration(unittest.TestCase):
    """A migration that could not run must stop startup, not be skipped."""

    def _cursor(self, message):
        import sqlite3

        class _Cursor:
            def execute(self, statement):
                raise sqlite3.OperationalError(message)
        return _Cursor()

    def test_an_existing_column_counts_as_done(self):
        from database import _add_column
        _add_column(self._cursor('duplicate column name: lang'), 'ALTER TABLE t ADD COLUMN lang TEXT')

    def test_a_locked_database_fails_startup(self):
        import sqlite3

        from database import _add_column
        with self.assertRaises(sqlite3.OperationalError):
            _add_column(self._cursor('database is locked'), 'ALTER TABLE t ADD COLUMN lang TEXT')

class TestDelivery(unittest.TestCase):
    """Fan-out, pruning, and the guarantee that a push never breaks a recipe."""

    def setUp(self):
        import push
        from database import save_push_subscription
        self.push = push
        _clear_subscriptions()
        save_push_subscription('alice', 'https://fcm.googleapis.com/fcm/send/one', 'p1', 'a1')
        save_push_subscription('alice', 'https://fcm.googleapis.com/fcm/send/two', 'p2', 'a2')

        self._real_webpush = push.webpush
        self._real_executor = push._executor
        push._executor = _ImmediateExecutor()

    def tearDown(self):
        self.push.webpush = self._real_webpush
        self.push._executor = self._real_executor

    def _capture(self, side_effect=None):
        calls = []

        def fake_webpush(**kwargs):
            calls.append(kwargs)
            if side_effect:
                side_effect(kwargs)

        self.push.webpush = fake_webpush
        return calls

    def test_notifies_every_device_the_user_registered(self):
        calls = self._capture()

        self.push.notify_user(
            'alice', title='Recipe saved', body='Shakshuka', url='/jobs/abc',
        )

        self.assertEqual(len(calls), 2)
        endpoints = {c['subscription_info']['endpoint'] for c in calls}
        self.assertEqual(
            endpoints, {'https://fcm.googleapis.com/fcm/send/one', 'https://fcm.googleapis.com/fcm/send/two'},
        )

    def test_payload_carries_title_body_and_deep_link(self):
        import json
        calls = self._capture()

        self.push.notify_user(
            'alice', title='Recipe saved', body='Shakshuka', url='/jobs/abc',
            tag='job-abc',
        )

        payload = json.loads(calls[0]['data'])
        self.assertEqual(payload['title'], 'Recipe saved')
        self.assertEqual(payload['body'], 'Shakshuka')
        self.assertEqual(payload['url'], '/jobs/abc')
        self.assertEqual(payload['tag'], 'job-abc')

    def test_each_device_gets_the_message_in_its_language(self):
        import json
        from database import save_push_subscription
        save_push_subscription('alice', 'https://fcm.googleapis.com/fcm/send/two', 'p2', 'a2', 'he')
        calls = self._capture()

        self.push.notify_user(
            'alice', message='recipe_saved',
            params={'recipe': 'שקשוקה', 'target': 'Library & Mealie'}, url='/jobs/abc',
        )

        by_endpoint = {c['subscription_info']['endpoint'].rsplit('/', 1)[1]: json.loads(c['data'])
                       for c in calls}
        self.assertEqual((by_endpoint['one']['title'], by_endpoint['one']['body']),
                         ('Recipe saved', 'שקשוקה was added to Library & Mealie.'))
        self.assertEqual((by_endpoint['two']['title'], by_endpoint['two']['body']),
                         ('המתכון נשמר', 'המתכון שקשוקה נוסף ל־ספריית המתכונים ו־Mealie.'))

    def test_every_message_renders_in_every_language(self):
        params = {'recipe': '', 'target': 'Library', 'error': 'boom {recipe}'}
        for message in self.push._MESSAGES:
            for lang in self.push.PUSH_LANGUAGES:
                with self.subTest(message=message, lang=lang):
                    title, body = self.push._render(message, lang, params)
                    self.assertTrue(title and body)
                    self.assertNotIn('{', title + body.replace('boom {recipe}', ''))
        # The fallback recipe name is localized, and params are never templates.
        self.assertEqual(' '.join(self.push._render('recipe_needs_approval', 'he', params)[1].split()),
                         'המתכון מוכן לבדיקה.')
        self.assertEqual(self.push._render('recipe_failed', 'en', params)[1], 'boom {recipe}')

    def test_gone_endpoint_is_pruned(self):
        from database import get_push_subscriptions

        def reject_first(kwargs):
            if kwargs['subscription_info']['endpoint'].endswith('/one'):
                exc = self.push.WebPushException('gone')
                exc.response = SimpleNamespace(status_code=410)
                raise exc

        self._capture(side_effect=reject_first)
        self.push.notify_user('alice', title='t', body='b')

        remaining = {s['endpoint'] for s in get_push_subscriptions('alice')}
        self.assertEqual(remaining, {'https://fcm.googleapis.com/fcm/send/two'})

    def test_transient_failure_keeps_the_subscription(self):
        from database import get_push_subscriptions

        def server_error(_kwargs):
            exc = self.push.WebPushException('boom')
            exc.response = SimpleNamespace(status_code=503)
            raise exc

        self._capture(side_effect=server_error)
        self.push.notify_user('alice', title='t', body='b')

        # A push service having a bad day must not cost the user their devices.
        self.assertEqual(len(get_push_subscriptions('alice')), 2)

    def test_delivery_failure_never_propagates(self):
        def explode(_kwargs):
            raise RuntimeError('network on fire')

        self._capture(side_effect=explode)

        # Called from the worker thread mid-completion: raising here would
        # fail a recipe that actually succeeded.
        self.push.notify_user('alice', title='t', body='b')

    def test_anonymous_job_sends_nothing(self):
        calls = self._capture()
        self.push.notify_user(None, title='t', body='b')
        self.assertEqual(calls, [])

    def test_offline_devices_still_get_the_notification(self):
        calls = self._capture()

        self.push.notify_user('alice', title='t', body='b')

        # pywebpush defaults ttl to 0, which tells the push service to discard
        # anything it cannot deliver this instant -- i.e. exactly the case this
        # feature exists for, since extraction finishes after the user leaves.
        self.assertGreater(calls[0]['ttl'], 0)

    def test_long_bodies_are_truncated(self):
        import json
        calls = self._capture()

        self.push.notify_user('alice', title='t', body='x' * 5000)

        body = json.loads(calls[0]['data'])['body']
        self.assertLessEqual(len(body), self.push._MAX_BODY_CHARS)
        self.assertTrue(body.endswith('…'))
        self.assertLessEqual(len(calls[0]['data'].encode('utf-8')), 2048)

    def test_payload_is_compact_utf8_json(self):
        calls = self._capture()

        self.push.notify_user('alice', title='מתכון', body='נשמר')

        # Escaped, Hebrew costs 6 bytes a letter and eats the size budget.
        self.assertIsInstance(calls[0]['data'], str)
        self.assertIn('מתכון', calls[0]['data'])
        self.assertNotIn(', ', calls[0]['data'])


class TestJobLifecycleHooks(unittest.TestCase):
    """Each user-visible outcome has to reach the owner."""

    def setUp(self):
        import job_manager
        self.job_manager = job_manager
        self.sent = []

        def record(username, **kwargs):
            # Rendered in English, as a device with no language receives it.
            if kwargs.get('message'):
                import push
                kwargs['title'], kwargs['body'] = push._render(
                    kwargs['message'], 'en', kwargs.get('params') or {})
            self.sent.append((username, kwargs))

        self._real_notify = job_manager.notify_user
        job_manager.notify_user = record

        class _Socket:
            def emit(self, *args, **kwargs):
                pass

        self.jm = job_manager.JobManager(_Socket())

    def tearDown(self):
        self.job_manager.notify_user = self._real_notify

    def _job(self, user_id='alice'):
        from database import create_job
        return create_job('https://example.com/v', user_id=user_id)

    def test_completion_names_the_recipe_and_its_destination(self):
        job_id = self._job()

        self.jm.complete_job(job_id, {'name': 'Shakshuka'}, None, 'mealie')

        username, kwargs = self.sent[-1]
        self.assertEqual(username, 'alice')
        self.assertEqual(kwargs['title'], 'Recipe saved')
        self.assertIn('Shakshuka', kwargs['body'])
        self.assertIn('mealie', kwargs['body'])
        self.assertEqual(kwargs['url'], f'/jobs/{job_id}')

    def test_failure_carries_the_error(self):
        job_id = self._job()

        self.jm.fail_job(job_id, 'Transcription timed out')

        username, kwargs = self.sent[-1]
        self.assertEqual(username, 'alice')
        self.assertEqual(kwargs['title'], 'Recipe failed')
        self.assertIn('Transcription timed out', kwargs['body'])

    def test_approval_asks_for_a_review_without_a_deadline(self):
        job_id = self._job()
        self.jm.transition(job_id, self.job_manager.RUNNING)

        self.jm.open_approval(
            job_id, {'name': 'Shakshuka'}, None, [], 'mealie',
        )

        username, kwargs = self.sent[-1]
        self.assertEqual(username, 'alice')
        self.assertIn('approval', kwargs['title'].lower())
        self.assertIn('Shakshuka', kwargs['body'])
        self.assertNotIn('expires', kwargs['body'].lower())
        self.assertNotIn('ttl', kwargs)

    def test_all_three_collapse_onto_one_notification_per_job(self):
        job_id = self._job()
        self.jm.transition(job_id, self.job_manager.RUNNING)
        self.jm.open_approval(job_id, {'name': 'S'}, None, [], 'mealie')
        self.jm.complete_job(job_id, {'name': 'S'}, None, 'mealie')

        tags = {kwargs['tag'] for _, kwargs in self.sent}
        self.assertEqual(tags, {f'job-{job_id}'})


_PRELUDE = """
    import database, mobile_auth
    from app import app

    app.config['TESTING'] = True

    def bearer(username):
        # The account has to exist: _bearer_identity re-reads it from the
        # database rather than trusting the token's claims.
        user = database.upsert_oidc_user(
            sub='sub-' + username, username=username, is_admin=False,
        )
        pair = mobile_auth.start_family(username, user_id=user['id'])
        return {'Authorization': 'Bearer ' + pair['access_token']}

    SUB = {
        'endpoint': 'https://fcm.googleapis.com/fcm/send/alice',
        'keys': {'p256dh': 'p', 'auth': 'a'},
    }
"""


def _run_app(script: str, **env) -> dict:
    env.setdefault('JWT_SECRET_KEY', 'test-only-signing-key-of-adequate-length-0123456789')
    return _result(_run(textwrap.dedent(_PRELUDE) + textwrap.dedent(script), **env))



class TestPushEndpoints(unittest.TestCase):
    """HTTP surface, in a forked interpreter so the Flask app imports cleanly."""

    def test_subscribe_accepts_a_bearer_identity(self):
        # Regression: the handler read session['user'] directly, so every
        # subscribe from the Android app raised KeyError -> 500.
        out = _run_app("""
            client = app.test_client()
            resp = client.post('/api/push/subscribe',
                               json={'subscription': SUB},
                               headers=bearer('alice'))
            owners = [s['endpoint'] for s in database.get_push_subscriptions('alice')]
            emit(status=resp.status_code, owners=owners)
        """)
        self.assertEqual(out['status'], 200)
        self.assertEqual(out['owners'], ['https://fcm.googleapis.com/fcm/send/alice'])

    def test_ending_an_app_sign_in_deletes_its_subscriptions(self):
        # Review of P2-9: an app that signed out offline never sent its unsubscribe, so the
        # row kept receiving and blocked the next account with push_endpoint_taken.
        out = _run_app("""
            client = app.test_client()
            user = database.upsert_oidc_user(sub='sub-alice', username='alice', is_admin=False)
            pair = mobile_auth.start_family('alice', user_id=user['id'])
            app_sub = {'endpoint': 'https://fcm.googleapis.com/fcm/send/app', 'keys': {'p256dh': 'p', 'auth': 'a'}}
            client.post('/api/push/subscribe', json={'subscription': app_sub},
                        headers={'Authorization': 'Bearer ' + pair['access_token']})
            # A browser's row has no family and outlives the app's sign-in.
            database.save_push_subscription('alice', 'https://fcm.googleapis.com/fcm/send/web', 'p', 'a')
            client.post('/api/mobile/auth/logout', json={'refresh_token': pair['refresh_token']})
            left = sorted(s['endpoint'] for s in database.get_push_subscriptions('alice'))
            resp = client.post('/api/push/subscribe',
                               json={'subscription': {**app_sub, 'keys': {'p256dh': 'p2', 'auth': 'a2'}}},
                               headers=bearer('bob'))
            emit(left=left, bob=resp.status_code)
        """)
        self.assertEqual(out['left'], ['https://fcm.googleapis.com/fcm/send/web'])
        self.assertEqual(out['bob'], 200)

    def test_revoking_a_device_deletes_only_its_subscriptions(self):
        out = _run_app("""
            user = database.upsert_oidc_user(sub='sub-alice', username='alice', is_admin=False)
            one = mobile_auth.start_family('alice', user_id=user['id'])
            two = mobile_auth.start_family('alice', user_id=user['id'])
            fam = [mobile_auth.decode_token(p['refresh_token'], expected_type='refresh')['fam'] for p in (one, two)]
            database.save_push_subscription('alice', 'https://p/one', 'p', 'a', family_id=fam[0])
            database.save_push_subscription('alice', 'https://p/two', 'p', 'a', family_id=fam[1])
            database.families_revoked([fam[0]])
            emit(left=[s['endpoint'] for s in database.get_push_subscriptions('alice')])
        """)
        self.assertEqual(out['left'], ['https://p/two'])

    def test_a_sign_out_during_subscribe_does_not_bring_the_row_back(self):
        # Review of P2-9: the request authenticated, then the family was revoked (and its
        # rows deleted) before the save ran. The save must see the revocation and refuse.
        out = _run_app("""
            import sys
            client = app.test_client()
            user = database.upsert_oidc_user(sub='sub-alice', username='alice', is_admin=False)
            pair = mobile_auth.start_family('alice', user_id=user['id'])
            real_save = sys.modules['app'].save_push_subscription

            def save_after_sign_out(*a, **k):
                mobile_auth.logout(pair['refresh_token'])
                return real_save(*a, **k)

            sys.modules['app'].save_push_subscription = save_after_sign_out
            resp = client.post('/api/push/subscribe', json={'subscription': SUB},
                               headers={'Authorization': 'Bearer ' + pair['access_token']})
            emit(status=resp.status_code, body=resp.get_json(),
                 left=[s['endpoint'] for s in database.get_push_subscriptions('alice')])
        """)
        self.assertEqual(out['status'], 401)
        self.assertEqual(out['body'], {'error': 'Authentication required'})
        self.assertEqual(out['left'], [])

    def test_cleanup_deletes_the_rows_of_expired_and_missing_families(self):
        out = _run_app("""
            import time
            user = database.upsert_oidc_user(sub='sub-alice', username='alice', is_admin=False)
            live, expired = (mobile_auth.start_family('alice', user_id=user['id']) for _ in range(2))
            fam = {name: mobile_auth.decode_token(p['refresh_token'], expected_type='refresh')['fam']
                   for name, p in (('live', live), ('expired', expired))}
            database.save_push_subscription('alice', 'https://p/live', 'p', 'a', family_id=fam['live'])
            database.save_push_subscription('alice', 'https://p/expired', 'p', 'a',
                                            family_id=fam['expired'])
            database.save_push_subscription('alice', 'https://p/web', 'p', 'a')
            with database.get_db() as conn:
                # The family ran out without a revocation, past the grace margin, and an
                # orphan row names a family that has no rows left at all.
                conn.execute('UPDATE mobile_refresh_tokens SET expires_at = ? WHERE family_id = ?',
                             (int(time.time()) - 3600, fam['expired']))
                conn.execute("INSERT INTO push_subscriptions (username, endpoint, p256dh, auth, "
                             "family_id) VALUES ('alice', 'https://p/orphan', 'p', 'a', 'gone')")
                conn.commit()
            database.delete_expired_mobile_refresh_tokens()
            emit(left=sorted(s['endpoint'] for s in database.get_push_subscriptions('alice')))
        """)
        self.assertEqual(out['left'], ['https://p/live', 'https://p/web'])

    def test_unsubscribe_cannot_silence_another_users_device(self):
        out = _run_app("""
            client = app.test_client()
            client.post('/api/push/subscribe', json={'subscription': SUB},
                        headers=bearer('alice'))

            resp = client.post('/api/push/unsubscribe',
                               json={'endpoint': SUB['endpoint']},
                               headers=bearer('mallory'))

            emit(status=resp.status_code,
                 alice_still_subscribed=len(database.get_push_subscriptions('alice')))
        """)
        self.assertEqual(out['alice_still_subscribed'], 1)

    def test_subscribe_stores_a_supported_language_only(self):
        out = _run_app("""
            client = app.test_client()
            auth = bearer('alice')
            client.post('/api/push/subscribe', json={'subscription': SUB, 'lang': 'he'}, headers=auth)
            he = [s['lang'] for s in database.get_push_subscriptions('alice')]
            client.post('/api/push/subscribe', json={'subscription': SUB, 'lang': 'xx'}, headers=auth)
            other = [s['lang'] for s in database.get_push_subscriptions('alice')]
            emit(he=he, other=other)
        """)
        self.assertEqual(out['he'], ['he'])
        self.assertEqual(out['other'], [None])

    def test_language_changes_only_the_callers_own_row(self):
        # Re-posting the subscription would move a shared browser's row to
        # whoever switched language; the language route never moves a row.
        out = _run_app("""
            client = app.test_client()
            client.post('/api/push/subscribe', json={'subscription': SUB},
                        headers=bearer('alice'))
            bob = client.post('/api/push/language', json={'endpoint': SUB['endpoint'], 'lang': 'he'},
                              headers=bearer('bob'))
            after_bob = database.get_push_subscriptions('alice')
            alice = client.post('/api/push/language', json={'endpoint': SUB['endpoint'], 'lang': 'he'},
                                headers=bearer('alice'))
            bad = client.post('/api/push/language', json={'endpoint': SUB['endpoint'], 'lang': 'xx'},
                              headers=bearer('alice'))
            emit(bob=bob.status_code, after_bob=[s['lang'] for s in after_bob],
                 bob_rows=len(database.get_push_subscriptions('bob')),
                 alice=alice.status_code, bad=bad.status_code,
                 lang=[s['lang'] for s in database.get_push_subscriptions('alice')])
        """)
        self.assertEqual((out['bob'], out['after_bob'], out['bob_rows']), (404, [None], 0))
        self.assertEqual((out['alice'], out['bad'], out['lang']), (200, 400, ['he']))

    def test_subscribe_answers_409_for_another_users_endpoint(self):
        out = _run_app("""
            client = app.test_client()
            client.post('/api/push/subscribe', json={'subscription': SUB},
                        headers=bearer('alice'))
            forged = {**SUB, 'keys': {'p256dh': 'mallory-p', 'auth': 'mallory-a'}}
            resp = client.post('/api/push/subscribe', json={'subscription': forged},
                               headers=bearer('mallory'))
            emit(status=resp.status_code, body=resp.get_json(),
                 alice=len(database.get_push_subscriptions('alice')),
                 mallory=len(database.get_push_subscriptions('mallory')))
        """)
        self.assertEqual(out['status'], 409)
        self.assertEqual(out['body'], {'error': 'push_endpoint_taken'})
        self.assertEqual((out['alice'], out['mallory']), (1, 0))

    def test_subscribe_moves_a_row_only_when_both_keys_match(self):
        out = _run_app("""
            client = app.test_client()
            client.post('/api/push/subscribe', json={'subscription': SUB},
                        headers=bearer('alice'))
            codes = []
            for keys in ({**SUB['keys'], 'auth': 'other'}, {**SUB['keys'], 'p256dh': 'other'}, SUB['keys']):
                resp = client.post('/api/push/subscribe', json={'subscription': {**SUB, 'keys': keys}},
                                   headers=bearer('bob'))
                codes.append(resp.status_code)
            emit(codes=codes, alice=len(database.get_push_subscriptions('alice')),
                 bob=len(database.get_push_subscriptions('bob')))
        """)
        self.assertEqual(out['codes'], [409, 409, 200])
        self.assertEqual((out['alice'], out['bob']), (0, 1))

    def test_subscribe_accepts_a_flat_subscription_from_the_session_cookie(self):
        out = _run_app("""
            # Local mode re-reads the session's account, so it needs a password.
            database.create_local_user('alice', 'unused-hash')
            client = app.test_client()
            with client.session_transaction() as sess:
                sess['user'] = 'alice'
            resp = client.post('/api/push/subscribe', json=SUB)
            emit(status=resp.status_code, body=resp.get_json(),
                 stored=len(database.get_push_subscriptions('alice')))
        """)
        self.assertEqual(out['status'], 200)
        self.assertEqual(out['body'], {'status': 'subscribed'})
        self.assertEqual(out['stored'], 1)

    def test_subscribe_reports_each_failure_as_a_code(self):
        out = _run_app("""
            import sys
            client = app.test_client()
            auth = bearer('alice')

            def post(**kwargs):
                resp = client.post('/api/push/subscribe', headers=auth, **kwargs)
                return [resp.status_code, resp.get_json()]

            missing_keys = post(json={'subscription': {'endpoint': SUB['endpoint']}})
            not_json = post(data='nope', content_type='text/plain')
            a_list = post(json=[SUB])
            blocked = post(json={'subscription': dict(
                SUB, endpoint='https://attacker.example/collect')})
            blocked_stored = len(database.get_push_subscriptions('alice'))

            sys.modules['app'].save_push_subscription = lambda *a, **k: False
            store_failed = post(json={'subscription': SUB})
            emit(missing_keys=missing_keys, not_json=not_json, a_list=a_list,
                 blocked=blocked, blocked_stored=blocked_stored,
                 store_failed=store_failed)
        """)
        invalid = [400, {'error': 'invalid_subscription'}]
        self.assertEqual(out['missing_keys'], invalid)
        self.assertEqual(out['not_json'], invalid)
        self.assertEqual(out['a_list'], invalid)
        self.assertEqual(out['blocked'], [400, {'error': 'push_endpoint_not_allowed'}])
        self.assertEqual(out['blocked_stored'], 0)
        # Was a 200 {"status": "error"}, which the browser read as success.
        self.assertEqual(out['store_failed'], [500, {'error': 'push_store_failed'}])

    def test_vapid_key_endpoint_serves_a_subscribable_key(self):
        out = _run_app("""
            resp = app.test_client().get('/api/push/vapid-key',
                                         headers=bearer('alice'))
            emit(status=resp.status_code, key=resp.get_json()['key'])
        """)
        self.assertEqual(out['status'], 200)
        raw = base64.urlsafe_b64decode(out['key'] + '=' * (-len(out['key']) % 4))
        self.assertEqual(len(raw), 65)

    def test_push_endpoints_require_authentication(self):
        out = _run_app("""
            client = app.test_client()
            emit(subscribe=client.post('/api/push/subscribe',
                                       json={'subscription': SUB}).status_code,
                 vapid=client.get('/api/push/vapid-key').status_code)
        """)
        self.assertNotEqual(out['subscribe'], 200)
        self.assertNotEqual(out['vapid'], 200)


if __name__ == '__main__':
    unittest.main()
