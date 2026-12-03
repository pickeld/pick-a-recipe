"""POST /api/kitchen/shopping/sync keeps an offline edit's own time (last-write-wins).

The web outbox queues `{op, id, patch, client_ts}`: the time is on the op, not
in the patch. A replay must be judged by that time, so a late replay of an
older edit loses to a newer one, such as a native offline check-off sent with
PATCH /api/kitchen/shopping/items/<id>. A replayed delete is judged the same way:
it cannot erase an item edited after the delete was queued.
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
    import time
    from datetime import datetime, timedelta, timezone
    import database, passwords
    from app import app
    app.config['TESTING'] = True

    database.claim_first_local_admin('boss', passwords.hash_password({PASSWORD!r}))
    client = app.test_client()
    assert client.post('/auth/local/login', json={{'username': 'boss', 'password': {PASSWORD!r}}}).status_code == 200

    from kitchen import shopping

    def checked(item_id):
        rows = [r for r in shopping.list_items(shopping.default_list_id()) if r['id'] == item_id]
        return bool(rows[0]['checked']) if rows else None

    added = client.post('/api/kitchen/shopping/items', json={{'food': 'milk'}}).get_json()
    item = added.get('id') or added.get('item', {{}}).get('id')
    other = client.post('/api/kitchen/shopping/items', json={{'food': 'bread'}}).get_json()
    other = other.get('id') or other.get('item', {{}}).get('id')

    # Times after the item was created, and not in the future (the server caps those).
    time.sleep(0.2)
    base = datetime.now(timezone.utc)
    def at(ms):
        return (base + timedelta(milliseconds=ms)).strftime('%Y-%m-%dT%H:%M:%S.%f')[:-3] + 'Z'
    def ts(label):
        return {{'queued': at(100), 'native': at(200), 'inner': at(150), 'newer': at(300), 'op': at(400)}}[label]
    time.sleep(0.5)

    out = {{}}
    # A newer edit lands first (the native app).
    out['native'] = client.patch(f'/api/kitchen/shopping/items/{{item}}',
                                 json={{'checked': True, 'client_ts': ts('native')}}).status_code
    # The web outbox replays an older edit (queued before it) afterwards.
    late = client.post('/api/kitchen/shopping/sync', json={{'ops': [
        {{'op': 'update', 'id': item, 'patch': {{'checked': False}}, 'client_ts': ts('queued')}},
    ]}}).get_json()
    out['late_stale'] = late['results'][0].get('stale')
    out['after_late'] = checked(item)
    # A replay newer than the server's copy still applies.
    newer = client.post('/api/kitchen/shopping/sync', json={{'ops': [
        {{'op': 'update', 'id': item, 'patch': {{'checked': False}}, 'client_ts': ts('newer')}},
    ]}}).get_json()
    out['newer_stale'] = newer['results'][0].get('stale')
    out['after_newer'] = checked(item)
    # A time inside the patch still wins over the op's own.
    inner = client.post('/api/kitchen/shopping/sync', json={{'ops': [
        {{'op': 'update', 'id': item, 'patch': {{'checked': True, 'client_ts': ts('inner')}},
          'client_ts': ts('op')}},
    ]}}).get_json()
    out['inner_stale'] = inner['results'][0].get('stale')
    # A delete queued before a newer edit does not erase that edit; one queued after it does.
    client.patch(f'/api/kitchen/shopping/items/{{other}}', json={{'note': 'rye', 'client_ts': ts('native')}})
    old_delete = client.post('/api/kitchen/shopping/sync', json={{'ops': [
        {{'op': 'delete', 'id': other, 'client_ts': ts('queued')}},
    ]}}).get_json()
    out['old_delete_stale'] = old_delete['results'][0].get('stale')
    out['kept_after_old_delete'] = checked(other) is not None
    new_delete = client.post('/api/kitchen/shopping/sync', json={{'ops': [
        {{'op': 'delete', 'id': other, 'client_ts': ts('op')}},
    ]}}).get_json()
    out['new_delete_stale'] = new_delete['results'][0].get('stale')
    out['gone_after_new_delete'] = checked(other) is None
    emit(**out)
"""


class ShoppingSyncClientTsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.res = _result(_run(textwrap.dedent(_SCRIPT), AUTH_MODE='local', KITCHEN_BACKFILL='false'))

    def test_a_late_replay_of_an_older_edit_loses(self):
        self.assertEqual(self.res['native'], 200)
        self.assertTrue(self.res['late_stale'])
        self.assertTrue(self.res['after_late'])

    def test_a_newer_replay_applies(self):
        self.assertFalse(self.res['newer_stale'])
        self.assertFalse(self.res['after_newer'])

    def test_the_patch_time_wins_over_the_op_time(self):
        self.assertTrue(self.res['inner_stale'])

    def test_a_delete_queued_before_a_newer_edit_keeps_the_item(self):
        self.assertTrue(self.res['old_delete_stale'])
        self.assertTrue(self.res['kept_after_old_delete'])

    def test_a_delete_queued_after_the_last_edit_applies(self):
        self.assertFalse(self.res['new_delete_stale'])
        self.assertTrue(self.res['gone_after_new_delete'])


if __name__ == '__main__':
    unittest.main()
