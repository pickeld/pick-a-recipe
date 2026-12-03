"""GET /api/kitchen/import/staged/<token>: a staged import, for its owner only (PAR-062 step 1)."""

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
    from kitchen import import_api
    app.config['TESTING'] = True

    def sign_in(username):
        client = app.test_client()
        resp = client.post('/auth/local/login', json={{'username': username, 'password': {PASSWORD!r}}})
        assert resp.status_code == 200, resp.data
        return client

    def got(client, token):
        resp = client.get('/api/kitchen/import/staged/' + token)
        return {{'status': resp.status_code, 'body': resp.get_json(), 'cache': resp.headers.get('Cache-Control')}}

    database.claim_first_local_admin('boss', passwords.hash_password({PASSWORD!r}))
    database.create_local_user('cook', passwords.hash_password({PASSWORD!r}), is_admin=False)
    boss, cook = sign_in('boss'), sign_in('cook')
    anon = app.test_client()

    recipe = {{'@type': 'Recipe', 'name': 'Lentil soup', 'recipeIngredient': ['200 g lentils', '1 onion'],
               'recipeInstructions': ['Simmer 25 minutes.']}}
    one = cook.post('/api/kitchen/import/schema', json={{'json': recipe}}).get_json()
    two = cook.post('/api/kitchen/import/schema', json={{'json': [recipe, {{**recipe, 'name': 'Pea soup'}}]}}).get_json()

    out = {{'staged_one': one, 'staged_two': two}}
    out['own_one'] = got(cook, one['token'])
    out['own_two'] = got(cook, two['token'])
    out['other_user'] = got(boss, one['token'])
    out['unknown'] = got(cook, 'not-a-real-token')
    out['anon'] = anon.get('/api/kitchen/import/staged/' + one['token']).status_code

    # Reading does not spend the token: the commit still works, and then the token is gone.
    commit = cook.post('/api/kitchen/import/commit', json={{'token': one['token']}})
    out['commit'] = commit.status_code
    out['after_commit'] = got(cook, one['token'])

    # Past the stage TTL the token is gone too, with the same answer.
    with import_api._lock:
        import_api._stages[two['token']]['created'] -= import_api.STAGE_TTL + 1
    out['expired'] = got(cook, two['token'])
    emit(**out)
"""


class TestStagedImport(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.res = _result(_run(textwrap.dedent(_SCRIPT), AUTH_MODE='local', KITCHEN_BACKFILL='false'))

    def test_owner_gets_the_batch_its_import_route_returned(self):
        for name in ('one', 'two'):
            with self.subTest(name):
                staged, own = self.res[f'staged_{name}'], self.res[f'own_{name}']
                self.assertEqual(own['status'], 200)
                self.assertEqual(own['cache'], 'no-store')
                body = dict(own['body'])
                expires_in = body.pop('expires_in')
                self.assertEqual(body, staged)
                self.assertTrue(3500 <= expires_in <= 3600, expires_in)
        self.assertEqual(self.res['own_one']['body']['draft']['name'], 'Lentil soup')
        self.assertNotIn('draft', self.res['own_two']['body'])
        self.assertEqual(self.res['own_two']['body']['count'], 2)

    def test_no_existence_oracle(self):
        cases = ('other_user', 'unknown', 'after_commit', 'expired')
        for name in cases:
            with self.subTest(name):
                self.assertEqual(self.res[name]['status'], 404)
        self.assertEqual(len({repr(self.res[name]['body']) for name in cases}), 1)
        self.assertEqual(self.res['unknown']['body'], {'error': 'Import not found'})

    def test_anonymous_is_rejected(self):
        self.assertEqual(self.res['anon'], 401)

    def test_reading_does_not_spend_the_token(self):
        self.assertEqual(self.res['commit'], 200)


if __name__ == '__main__':
    unittest.main()
