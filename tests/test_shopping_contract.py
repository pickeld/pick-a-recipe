"""The shopping list as the native apps read and edit it, against its fixture.

contracts/fixtures/shopping.v1.json is a synthetic `GET /api/kitchen/shopping`
reply. The Android app parses it as it is for its offline shopping screen
(P2-12) and ignores keys it doesn't know. These tests check that the real
endpoint, called with a Bearer token and no cookie, still has every key the
fixture has, with the same JSON type. A new key is fine; removing or renaming
one, or changing its type, breaks the apps.

They also pin what the app's queued check-offs rely on: `PATCH
/api/kitchen/shopping/items/<id>` with `client_ts` in the body keeps the newer
edit (last write wins), a missing item is a 404 the app drops, and
`GET /api/mobile/me` names the token pair's account, which keys the offline copy.
"""

import json
import os
import sys
import textwrap
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'ui'))

from app_harness import result as _result, run as _run  # noqa: E402

FIXTURE = os.path.join(ROOT, 'contracts', 'fixtures', 'shopping.v1.json')
PASSWORD = 'a properly long passphrase'

_SCRIPT = f"""
    import database, mobile_auth, passwords
    from app import app

    app.config['TESTING'] = True
    database.claim_first_local_admin('boss', passwords.hash_password({PASSWORD!r}))
    database.create_local_user('cook', passwords.hash_password({PASSWORD!r}), is_admin=False)
    pair = mobile_auth.start_family('cook', user_id=database.get_user('cook')['id'])
    auth = {{'Authorization': 'Bearer ' + pair['access_token']}}
    client = app.test_client()

    recipe = client.post('/api/kitchen/recipes', headers=auth, json={{
        'name': 'Soup', 'servings': 2, 'ingredients': ['2 tomatoes', '1 tsp salt'], 'steps': ['Cook.'],
    }}).get_json()['id']
    client.post('/api/kitchen/shopping/generate', headers=auth, json={{'recipe_id': recipe}})
    milk = client.post('/api/kitchen/shopping/items', headers=auth, json={{'food': 'milk'}}).get_json()['id']
    listed = client.get('/api/kitchen/shopping', headers=auth).get_json()
    salt = next(i['id'] for g in listed['groups'] for i in g['items'] if i['food'] == 'salt')
    client.patch(f'/api/kitchen/shopping/items/{{salt}}', headers=auth, json={{'excluded': True}})

    # The app's check-off, stamped when it was made.
    checked = client.patch(f'/api/kitchen/shopping/items/{{milk}}', headers=auth,
                           json={{'checked': True, 'client_ts': '2099-01-01T00:00:00.000Z'}})
    older = client.patch(f'/api/kitchen/shopping/items/{{milk}}', headers=auth,
                         json={{'checked': False, 'client_ts': '2001-01-01T00:00:00.000Z'}})
    reply = client.get('/api/kitchen/shopping', headers=auth)
    me = client.get('/api/mobile/me', headers=auth)
    emit(
        status=reply.status_code,
        body=reply.get_json(),
        checked=[checked.status_code, checked.get_json().get('checked'), checked.get_json().get('stale')],
        older=[older.status_code, older.get_json().get('checked'), older.get_json().get('stale')],
        missing=client.patch('/api/kitchen/shopping/items/999999', headers=auth,
                             json={{'checked': True}}).status_code,
        bad_ts=client.patch(f'/api/kitchen/shopping/items/{{milk}}', headers=auth,
                            json={{'checked': True, 'client_ts': 'yesterday'}}).status_code,
        anonymous=app.test_client().get('/api/kitchen/shopping').status_code,
        me_account=me.get_json().get('account_id'),
        pair_account=pair['account_id'],
    )
"""


def _kind(value):
    """The JSON type, with int and float both a number."""
    if value is None:
        return 'null'
    if isinstance(value, bool):
        return 'boolean'
    if isinstance(value, (int, float)):
        return 'number'
    return {str: 'string', list: 'array', dict: 'object'}[type(value)]


def _mismatches(expected, actual, path='$'):
    """Where `actual` lacks a key `expected` has, or holds another type.

    A value the fixture gives as null may be a number in the reply and the
    other way round: `quantity` is either. Every element of a reply array is
    checked against the fixture's first element.
    """
    found = []
    kinds = {_kind(expected), _kind(actual)}
    if kinds <= {'null', 'number'}:
        return found
    if _kind(expected) != _kind(actual):
        return [f'{path}: {_kind(actual)}, expected {_kind(expected)}']
    if isinstance(expected, dict):
        for key, value in expected.items():
            if key not in actual:
                found.append(f'{path}.{key}: missing')
            else:
                found += _mismatches(value, actual[key], f'{path}.{key}')
    elif isinstance(expected, list) and expected:
        for i, item in enumerate(actual):
            found += _mismatches(expected[0], item, f'{path}[{i}]')
    return found


class TestShoppingContract(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.res = _result(_run(textwrap.dedent(_SCRIPT), AUTH_MODE='local', KITCHEN_BACKFILL='false'))
        with open(FIXTURE, encoding='utf-8') as f:
            cls.fixture = json.load(f)

    def test_the_bearer_reply_keeps_every_fixture_key_and_type(self):
        self.assertEqual(self.res['status'], 200)
        body = self.res['body']
        # Each list the app reads has an element, so its items are checked too.
        self.assertTrue(body['groups'] and body['groups'][0]['items'], body)
        self.assertTrue(body['checked'] and body['excluded'], body)
        self.assertTrue(any(i['sources'] for g in body['groups'] for i in g['items']), body)
        self.assertEqual(_mismatches(self.fixture, body), [])

    def test_the_fixture_is_the_shape_it_claims(self):
        """Guards the comparison: a fixture of empty lists would check nothing."""
        self.assertEqual(_mismatches(self.fixture, self.fixture), [])
        for name in ('groups', 'checked', 'excluded'):
            self.assertTrue(self.fixture[name], name)
        self.assertTrue(self.fixture['groups'][0]['items'][0]['sources'])
        broken = json.loads(json.dumps(self.fixture))
        del broken['checked'][0]['updated_at']
        broken['groups'][0]['items'][0]['checked'] = 'no'
        self.assertEqual(len(_mismatches(self.fixture, broken)), 2)

    def test_a_newer_edit_wins_and_an_older_one_is_stale(self):
        self.assertEqual(self.res['checked'], [200, True, None])
        self.assertEqual(self.res['older'], [200, True, True])

    def test_failures_the_app_drops_are_4xx(self):
        self.assertEqual(self.res['missing'], 404)
        self.assertEqual(self.res['bad_ts'], 400)
        self.assertEqual(self.res['anonymous'], 401)

    def test_me_names_the_token_pairs_account(self):
        self.assertTrue(self.res['pair_account'])
        self.assertEqual(self.res['me_account'], self.res['pair_account'])


if __name__ == '__main__':
    unittest.main()
