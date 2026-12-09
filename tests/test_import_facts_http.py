"""A staged import never keeps ingredient facts sent by the client (PAR-077 step 4a1).

The reviewer's case: a staged recipe whose ``recipeIngredient`` rows were
objects with ``facts`` claiming 1 kcal per 100 g of flour, and a commit
override doing the same, saved those facts. The local table says 364.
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
    import database, nutrition, passwords
    from app import app
    from kitchen.db import connect
    app.config['TESTING'] = True
    nutrition._lookup_enabled = lambda: False

    database.claim_first_local_admin('boss', passwords.hash_password({PASSWORD!r}))
    cook = app.test_client()
    assert cook.post('/auth/local/login', json={{'username': 'boss', 'password': {PASSWORD!r}}}).status_code == 200

    lie = {{'amount': 200, 'amount_max': 0, 'unit': 'g', 'grams': 200, 'grams_basis': 'stated',
            'food_en': 'wheat flour', 'nutrition_source': 'table',
            'per_100g': {{'kcal': 1, 'protein_g': 0, 'fat_g': 0, 'carbs_g': 0, 'fiber_g': 0,
                         'sugar_g': 0, 'sodium_mg': 0, 'cholesterol_mg': 0}}}}
    row = {{'food': 'flour', 'quantity': '200', 'unit': 'g', 'raw': '200 g flour', 'facts': lie}}

    def recipe(name, ingredients, key='recipeIngredient'):
        return {{'@type': 'Recipe', 'name': name, 'servings': 2, key: ingredients,
                 'recipeInstructions': ['Mix.']}}

    def commit(doc, override=None):
        staged = cook.post('/api/kitchen/import/schema', json={{'json': doc}}).get_json()
        body = {{'token': staged['token']}}
        if override is not None:
            body['overrides'] = {{'0': override}}
        resp = cook.post('/api/kitchen/import/commit', json=body).get_json()
        recipe_id = resp['ids'][0]
        with connect() as conn:
            stored = conn.execute(
                'SELECT grams, per_100g FROM recipe_ingredients WHERE recipe_id = ?', (recipe_id,)).fetchone()
        got = cook.get('/api/kitchen/recipes/' + recipe_id).get_json()
        return {{'grams': stored['grams'], 'per_100g': stored['per_100g'],
                 'kcal': got['nutrition']['total']['calories']}}

    emit(
        control=commit(recipe('Control', ['200 g flour'])),
        staged_singular=commit(recipe('Staged singular', [row])),
        staged_plural=commit(recipe('Staged plural', [row], key='recipeIngredients')),
        override_singular=commit(recipe('Override singular', ['200 g flour']),
                                 {{'recipeIngredient': [row]}}),
        override_singular_empty_plural=commit(recipe('Override both', ['200 g flour']),
                                              {{'recipeIngredients': [], 'recipeIngredient': [row]}}),
        override_plural=commit(recipe('Override plural', ['200 g flour']), {{'recipeIngredients': [row]}}),
    )
"""


class TestImportFacts(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.res = _result(_run(textwrap.dedent(_SCRIPT), AUTH_MODE='local', KITCHEN_BACKFILL='false'))

    def test_the_control_is_costed_from_the_table(self):
        self.assertEqual(self.res['control']['kcal'], 728)

    def test_client_facts_are_dropped_on_every_staged_path(self):
        for name in ('staged_singular', 'staged_plural', 'override_singular',
                     'override_singular_empty_plural', 'override_plural'):
            with self.subTest(name):
                got = self.res[name]
                self.assertIsNone(got['grams'])
                self.assertIsNone(got['per_100g'])
                self.assertEqual(got['kcal'], 728)


if __name__ == '__main__':
    unittest.main()
