"""POST /api/jobs: Idempotency-Key replays and the per-user rate limit (PAR-068).

A native share screen whose response was lost retries with the same key; the
retry must get the first answer, not a second import. Each user may queue at
most job_intake._RATE_LIMIT jobs a minute through this endpoint.
"""

import os
import sys
import textwrap
import threading
import time
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, 'ui'))

from app_harness import result as _result, run as _run  # noqa: E402
import job_intake  # noqa: E402

_ENV = {
    'AUTH_MODE': 'local',
    'KITCHEN_BACKFILL': 'false',
    'JWT_SECRET_KEY': 'test-only-signing-key-of-adequate-length-0123456789',
}

_SCRIPT = """
    import database, mobile_auth, passwords, job_intake
    import app as app_module
    from app import app

    app.config['TESTING'] = True
    database.claim_first_local_admin('admin', passwords.hash_password('a properly long passphrase'))
    database.create_local_user('bob', passwords.hash_password('another long passphrase'))
    def bearer(name):
        user = database.get_user(name)
        return {'Authorization': 'Bearer ' + mobile_auth.start_family(name, user_id=user['id'])['access_token']}
    admin = bearer('admin')
    starts = []
    app_module.get_job_manager().start_job = lambda job_id, *a, **k: starts.append(job_id)
    client = app.test_client()

    def post(headers, key=None, body=None):
        h = dict(headers)
        if key is not None:
            h['Idempotency-Key'] = key
        r = client.post('/api/jobs', headers=h, json=body or {'url': 'https://example.com/r'})
        return {'status': r.status_code, 'body': r.get_json(),
                'replayed': r.headers.get('Idempotent-Replayed'),
                'retry_after': r.headers.get('Retry-After')}

    out = {}
    first = post(admin, 'share-0001-abcdef')
    again = post(admin, 'share-0001-abcdef')
    out['first'] = first
    out['again'] = again
    out['starts_after_replay'] = len(starts)
    out['other_key'] = post(admin, 'share-0002-abcdef')['body'].get('job_id') != first['body'].get('job_id')
    out['bad_key'] = post(admin, 'no spaces!')['status']
    out['invalid_body_keeps_key'] = post(admin, 'share-0003-abcdef', body={'text': 'no link'})['status']
    out['after_invalid'] = post(admin, 'share-0003-abcdef')['status']
    bob = bearer('bob')
    out['bob_same_key'] = post(bob, 'share-0001-abcdef')['body'].get('job_id') != first['body'].get('job_id')

    # A cookie session (the web app, and the app's WebView) owns keys too, by
    # account: it used to answer 500 (KeyError 'user_id') on any key.
    import jwt
    def cookie_post(sess_values, key):
        c = app.test_client()
        with c.session_transaction() as sess:
            sess.update(sess_values)
        r = c.post('/api/jobs', headers={'Idempotency-Key': key}, json={'url': 'https://example.com/c'})
        return {'status': r.status_code, 'job_id': (r.get_json() or {}).get('job_id'),
                'replayed': r.headers.get('Idempotent-Replayed')}
    bob_row = database.get_user('bob')
    local_cookie = {'user': 'bob', 'uid': bob_row['id']}
    out['cookie_first'] = cookie_post(local_cookie, 'cookie-0001-abcdef')
    out['cookie_again'] = cookie_post(local_cookie, 'cookie-0001-abcdef')
    # The same account through Bearer sees the same key.
    r = client.post('/api/jobs', headers={**bob, 'Idempotency-Key': 'cookie-0001-abcdef'},
                    json={'url': 'https://example.com/c'})
    out['cookie_then_bearer'] = (r.status_code, r.get_json().get('job_id'), r.headers.get('Idempotent-Replayed'))
    pair = mobile_auth.start_family('bob', user_id=bob_row['id'])
    fam = jwt.decode(pair['access_token'], options={'verify_signature': False})['fam']
    out['handoff_cookie'] = cookie_post({'user': 'bob', 'fam': fam}, 'cookie-0002-abcdef')

    job_intake.reset()
    before = len(starts)
    statuses = [post(admin)['status'] for _ in range(job_intake._RATE_LIMIT + 2)]
    out['limited'] = statuses
    out['limited_starts'] = len(starts) - before
    last = post(admin, 'share-0009-abcdef')
    out['limited_with_key'] = last['status']
    out['limited_retry_after'] = last['retry_after']
    # The refused key was released, so it is not stuck as in flight.
    job_intake._starts.clear()
    out['released_key_works'] = post(admin, 'share-0009-abcdef')['status']

    # A failure before the job exists frees the key and counts nothing.
    app.config['PROPAGATE_EXCEPTIONS'] = False  # answer 500, as in production
    job_intake.reset()
    real_create = app_module.get_job_manager().create_new_job
    def failing_create(*a, **k):
        raise RuntimeError('db down')
    app_module.get_job_manager().create_new_job = failing_create
    out['create_fail'] = post(admin, 'share-0010-abcdef')['status']
    out['create_fail_counted'] = len(job_intake._starts.get('admin', ()))
    app_module.get_job_manager().create_new_job = real_create
    out['after_create_fail'] = post(admin, 'share-0010-abcdef')['status']

    # A failure after the job exists keeps the key: the retry gets that job back.
    def failing_start(job_id, *a, **k):
        starts.append(job_id)
        raise RuntimeError('broadcast failed')
    app_module.get_job_manager().start_job = failing_start
    before = len(starts)
    out['start_fail'] = post(admin, 'share-0011-abcdef')['status']
    app_module.get_job_manager().start_job = lambda job_id, *a, **k: starts.append(job_id)
    retry = post(admin, 'share-0011-abcdef')
    out['start_fail_retry'] = retry['status'], retry['replayed']
    out['start_fail_starts'] = len(starts) - before
    emit(**out)
"""


class JobIntakeHttpTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.res = _result(_run(textwrap.dedent(_SCRIPT), **_ENV))

    def test_a_retry_with_the_same_key_gets_the_first_answer(self):
        self.assertEqual(self.res['first']['status'], 200)
        self.assertEqual(self.res['again']['status'], 200)
        self.assertEqual(self.res['again']['body'], self.res['first']['body'])
        self.assertEqual(self.res['again']['replayed'], 'true')
        self.assertEqual(self.res['starts_after_replay'], 1)

    def test_another_key_queues_another_job(self):
        self.assertTrue(self.res['other_key'])

    def test_a_malformed_key_is_refused(self):
        self.assertEqual(self.res['bad_key'], 400)

    def test_a_refused_body_does_not_spend_the_key(self):
        self.assertEqual(self.res['invalid_body_keeps_key'], 400)
        self.assertEqual(self.res['after_invalid'], 200)

    def test_keys_are_per_user(self):
        self.assertTrue(self.res['bob_same_key'])

    def test_a_cookie_session_can_send_a_key(self):
        first, again = self.res['cookie_first'], self.res['cookie_again']
        self.assertEqual(first['status'], 200)
        self.assertTrue(first['job_id'])
        self.assertEqual((again['status'], again['job_id'], again['replayed']),
                         (200, first['job_id'], 'true'))

    def test_a_key_belongs_to_the_account_whichever_way_it_signed_in(self):
        self.assertEqual(tuple(self.res['cookie_then_bearer']),
                         (200, self.res['cookie_first']['job_id'], 'true'))

    def test_a_handed_off_app_session_can_send_a_key(self):
        self.assertEqual(self.res['handoff_cookie']['status'], 200)
        self.assertTrue(self.res['handoff_cookie']['job_id'])

    def test_the_rate_limit_answers_429_past_the_limit(self):
        limit = job_intake._RATE_LIMIT
        self.assertEqual(self.res['limited'][:limit], [200] * limit)
        self.assertEqual(self.res['limited'][limit:], [429, 429])
        self.assertEqual(self.res['limited_starts'], limit)
        self.assertEqual(self.res['limited_with_key'], 429)
        self.assertTrue(int(self.res['limited_retry_after']) >= 1)

    def test_a_key_refused_by_the_limit_can_be_used_again(self):
        self.assertEqual(self.res['released_key_works'], 200)


class JobIntakeFailureTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.res = JobIntakeHttpTests.res if hasattr(JobIntakeHttpTests, 'res') else \
            _result(_run(textwrap.dedent(_SCRIPT), **_ENV))

    def test_a_failure_before_the_job_exists_frees_the_key_and_counts_nothing(self):
        self.assertEqual(self.res['create_fail'], 500)
        self.assertEqual(self.res['create_fail_counted'], 0)
        self.assertEqual(self.res['after_create_fail'], 200)

    def test_a_failure_after_the_job_exists_replays_that_job(self):
        self.assertEqual(self.res['start_fail'], 500)
        self.assertEqual(tuple(self.res['start_fail_retry']), (200, 'true'))
        self.assertEqual(self.res['start_fail_starts'], 1)


class JobIntakeUnitTests(unittest.TestCase):
    def setUp(self):
        job_intake.reset()

    def test_a_concurrent_duplicate_waits_for_the_first_answer(self):
        self.assertEqual(job_intake.claim('u', 'key-00000001'), ('new', None))
        seen = []
        worker = threading.Thread(target=lambda: seen.append(job_intake.claim('u', 'key-00000001')))
        worker.start()
        time.sleep(0.1)
        job_intake.finish('u', 'key-00000001', {'job_id': 'j1'})
        worker.join(2)
        self.assertEqual(seen, [('replay', {'job_id': 'j1'})])

    def test_a_released_key_lets_the_waiting_retry_go_ahead(self):
        job_intake.claim('u', 'key-00000002')
        seen = []
        worker = threading.Thread(target=lambda: seen.append(job_intake.claim('u', 'key-00000002')))
        worker.start()
        time.sleep(0.1)
        job_intake.release('u', 'key-00000002')
        worker.join(2)
        self.assertEqual(seen, [('new', None)])

    def test_a_full_store_refuses_rather_than_forgets(self):
        job_intake._keys.update({('x', f'k{i:08d}'): [time.monotonic() + 600, {}, threading.Event()]
                                 for i in range(job_intake._MAX_KEYS)})
        self.assertEqual(job_intake.claim('u', 'key-00000004'), ('full', None))

    def test_the_rate_check_counts_nothing_by_itself(self):
        for _ in range(job_intake._RATE_LIMIT + 5):
            self.assertEqual(job_intake.rate_retry_after('u'), 0.0)
        for _ in range(job_intake._RATE_LIMIT):
            job_intake.record_start('u')
        self.assertGreater(job_intake.rate_retry_after('u'), 0.0)

    def test_a_still_running_first_request_reports_busy(self):
        job_intake.claim('u', 'key-00000003')
        self.assertEqual(job_intake.claim('u', 'key-00000003', wait=0.05), ('busy', None))


if __name__ == '__main__':
    unittest.main()
