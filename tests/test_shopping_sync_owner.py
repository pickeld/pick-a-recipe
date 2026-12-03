"""POST /api/kitchen/shopping/sync refuses a queue that belongs to someone else.

The web outbox checks /api/me before it sends, but a sign-in switch can land
between that check and the sync request. The client names the queue's owner in
the batch, and the server refuses the whole batch with 409 when that is not the
user of the request, before applying any of it (PAR-066).
"""

import os
import sys
import textwrap
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'ui'))

from app_harness import result as _result, run as _run  # noqa: E402

PASSWORD = 'a properly long passphrase'

_SCRIPT = f"""
    import database, passwords
    from app import app
    app.config['TESTING'] = True

    database.claim_first_local_admin('boss', passwords.hash_password({PASSWORD!r}))
    client = app.test_client()
    assert client.post('/auth/local/login', json={{'username': 'boss', 'password': {PASSWORD!r}}}).status_code == 200

    from kitchen import shopping

    def foods():
        return sorted(r['food'] for r in shopping.list_items(shopping.default_list_id()))

    out = {{}}
    other = client.post('/api/kitchen/shopping/sync', json={{
        'owner': 'alice', 'ops': [{{'op': 'add', 'food': 'milk', 'temp_id': 't1'}}]}})
    out['other_status'] = other.status_code
    out['other_error'] = other.get_json().get('error')
    out['after_other'] = foods()

    mine = client.post('/api/kitchen/shopping/sync', json={{
        'owner': 'boss', 'ops': [{{'op': 'add', 'food': 'bread', 'temp_id': 't2'}}]}})
    out['mine_status'] = mine.status_code
    out['mine_ok'] = mine.get_json()['results'][0]['ok']

    # Older clients send no owner, and still sync.
    legacy = client.post('/api/kitchen/shopping/sync', json={{
        'ops': [{{'op': 'add', 'food': 'eggs', 'temp_id': 't3'}}]}})
    out['legacy_status'] = legacy.status_code
    out['after_all'] = foods()

    # A non-string owner is not the user either.
    odd = client.post('/api/kitchen/shopping/sync', json={{'owner': 0, 'ops': []}})
    out['odd_status'] = odd.status_code
    emit(**out)
"""


class ShoppingSyncOwnerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.res = _result(_run(textwrap.dedent(_SCRIPT), AUTH_MODE='local', KITCHEN_BACKFILL='false'))

    def test_another_users_queue_is_refused_before_anything_applies(self):
        self.assertEqual(self.res['other_status'], 409)
        self.assertEqual(self.res['other_error'], 'owner mismatch')
        self.assertNotIn('milk', self.res['after_other'])

    def test_the_owners_queue_applies(self):
        self.assertEqual(self.res['mine_status'], 200)
        self.assertTrue(self.res['mine_ok'])

    def test_a_batch_without_an_owner_still_syncs(self):
        self.assertEqual(self.res['legacy_status'], 200)
        self.assertEqual(self.res['after_all'], ['bread', 'eggs'])

    def test_a_non_string_owner_is_refused(self):
        self.assertEqual(self.res['odd_status'], 409)


if __name__ == '__main__':
    unittest.main()
