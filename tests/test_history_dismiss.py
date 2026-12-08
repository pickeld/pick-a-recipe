"""Closing a failed import on Home is saved for the account, not the browser.

POST /api/history/<id>/dismiss hides the entry, and every failed entry with the
same error text, from GET /api/history?hide_dismissed=1 for that account only,
on every device (a second session of the same user sees it hidden too). The
entries are kept, so Tasks and plain history still list them.
"""

import os
import sys
import textwrap
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'ui'))

from app_harness import result as _result, run as _run  # noqa: E402

_ENV = {
    'AUTH_MODE': 'local',
    'KITCHEN_BACKFILL': 'false',
    'JWT_SECRET_KEY': 'test-only-signing-key-of-adequate-length-0123456789',
}

_APP = """
    import database, passwords
    from app import app

    app.config['TESTING'] = True
    PASSWORD = 'a properly long passphrase'
    _hash = passwords.hash_password(PASSWORD)
    database.claim_first_local_admin('admin', _hash)
    database.create_local_user('alice', _hash, is_admin=False)
    database.create_local_user('bob', _hash, is_admin=False)

    def login(username):
        client = app.test_client()
        r = client.post('/auth/local/login', json={'username': username, 'password': PASSWORD})
        assert r.status_code == 200, r.data
        return client

    n = [0]
    def entry(owner, status='failed', error='boom'):
        n[0] += 1
        url = f'https://example.com/v/{n[0]}'
        job_id = database.create_job(url, user_id=owner)
        (database.fail_job(job_id, error) if status == 'failed' else database.complete_job(job_id))
        return database.create_history_entry(
            job_id, url, 'Video', None, None, None, None, status,
            error_message=error if status == 'failed' else None, user_id=owner)

    def failed_ids(client, **params):
        q = '&'.join(f'{k}={v}' for k, v in {'status': 'failed', **params}.items())
        body = client.get('/api/history?' + q).get_json()
        return sorted(i['id'] for i in body['items']), body['total']

    def dismissed_rows(username):
        with database.get_db() as conn:
            return conn.execute('SELECT COUNT(*) FROM dismissed_failures WHERE username = ?',
                                (username,)).fetchone()[0]

    out = {}
"""


def _run_app(body: str) -> dict:
    return _result(_run(textwrap.dedent(_APP) + textwrap.dedent(body), **_ENV))


class TestDismissFailures(unittest.TestCase):
    res: dict = {}

    @classmethod
    def setUpClass(cls):
        cls.res = _run_app("""
            alice, alice2, bob = login('alice'), login('alice'), login('bob')
            a_model1 = entry('alice', error="Provider 'OpenRouter' has no model name set.")
            a_model2 = entry('alice', error="  Provider 'OpenRouter' has no model name set.")
            a_ffmpeg = entry('alice', error='ffmpeg exit 234')
            b_model = entry('bob', error="Provider 'OpenRouter' has no model name set.")
            a_ok = entry('alice', status='success')

            out['before'] = failed_ids(alice, hide_dismissed=1)[0] == sorted(
                [a_model1, a_model2, a_ffmpeg])

            r = alice.post(f'/api/history/{a_model1}/dismiss')
            out['dismiss'] = [r.status_code, r.get_json(), r.headers.get('Cache-Control')]

            hidden = failed_ids(alice, hide_dismissed=1)
            out['hides_every_copy'] = hidden[0] == [a_ffmpeg] and hidden[1] == 1
            # Another browser or device of the same account sees it hidden too.
            out['other_device'] = failed_ids(alice2, hide_dismissed=1)[0] == [a_ffmpeg]
            # Without the flag nothing is hidden, and nothing was deleted.
            out['kept'] = failed_ids(alice)[0] == sorted([a_model1, a_model2, a_ffmpeg])
            # Another account's own failure, and its view, are untouched.
            out['bob_untouched'] = failed_ids(bob, hide_dismissed=1)[0] == [b_model]
            out['bob_rows'] = dismissed_rows('bob')

            # Again is harmless.
            r = alice.post(f'/api/history/{a_model2}/dismiss')
            out['again'] = [r.status_code, dismissed_rows('alice')]

            # Not found, someone else's, not a failure: the same 404.
            out['missing'] = alice.post('/api/history/999999/dismiss').status_code
            out['others'] = alice.post(f'/api/history/{b_model}/dismiss').status_code
            out['success_row'] = alice.post(f'/api/history/{a_ok}/dismiss').status_code
            out['anon'] = app.test_client().post(f'/api/history/{a_ffmpeg}/dismiss').status_code
            out['bob_still'] = failed_ids(bob, hide_dismissed=1)[0] == [b_model]

            # Deleting the entry takes its dismissal along.
            alice.delete(f'/api/history/{a_model1}')
            out['cleanup'] = dismissed_rows('alice')

            # An admin closes what an admin can read, and only for the admin.
            admin = login('admin')
            r = admin.post(f'/api/history/{b_model}/dismiss')
            out['admin'] = [r.status_code, failed_ids(admin, hide_dismissed=1)[0] == [a_ffmpeg],
                            failed_ids(bob, hide_dismissed=1)[0] == [b_model]]

            # An account's dismissals go with the account.
            alice.post(f'/api/history/{a_ffmpeg}/dismiss')
            before = dismissed_rows('alice')
            database.delete_user('alice')
            out['account_deleted'] = [before, dismissed_rows('alice')]
            emit(**out)
        """)

    def test_flow(self):
        r = self.res
        self.assertTrue(r['before'])
        self.assertEqual(r['dismiss'][0], 200)
        self.assertEqual(r['dismiss'][1], {'status': 'dismissed', 'id': r['dismiss'][1]['id'], 'dismissed': 2})
        self.assertEqual(r['dismiss'][2], 'private, no-store')
        self.assertTrue(r['hides_every_copy'])
        self.assertTrue(r['other_device'])
        self.assertTrue(r['kept'])
        self.assertTrue(r['bob_untouched'])
        self.assertEqual(r['bob_rows'], 0)
        self.assertEqual(r['again'], [200, 2])

    def test_refusals_are_one_404(self):
        r = self.res
        self.assertEqual((r['missing'], r['others'], r['success_row']), (404, 404, 404))
        self.assertIn(r['anon'], (401, 403))
        self.assertTrue(r['bob_still'])

    def test_cleanup(self):
        self.assertEqual(self.res['cleanup'], 1)
        self.assertEqual(self.res['admin'], [200, True, True])
        self.assertEqual(self.res['account_deleted'], [2, 0])


if __name__ == '__main__':
    unittest.main()
