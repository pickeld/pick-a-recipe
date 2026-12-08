"""JSON and Cooklang downloads in the requesting account's units (issue #397, PR 3)."""

import copy
import os
import sys
import textwrap

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from app_harness import result as _result, run as _run  # noqa: E402
from kitchen import db, export_units, images  # noqa: E402


@pytest.fixture
def kitchen(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_FILE", str(tmp_path / "test.db"))
    monkeypatch.setattr(db, "IMAGES_DIR", str(tmp_path / "images"))
    monkeypatch.setattr(images, "IMAGES_DIR", str(tmp_path / "images"))
    monkeypatch.setattr(db, "_initialized_for", None)
    monkeypatch.setattr(export_units, "_temperatures",
                        lambda text, system: text.replace("350°F", "175°C") if system == "metric" else text)
    db.migrate()
    return tmp_path


def test_cooklang_converted_range_round_trips(kitchen):
    from test_cooklang_export import read_cooklang

    from kitchen.cooklang import recipe_to_cooklang
    from kitchen.quantities import parse_quantity
    from kitchen.recipes import get_recipe, save_from_schema

    data = get_recipe(save_from_schema({
        "name": "Soup", "description": "Bake at 350°F.",
        "recipeIngredient": ["2 to 4 cups stock", "1 tbsp salt", "2 onions"],
        "recipeInstructions": ["Simmer the stock at 350°F for 20 minutes."],
    }, source_kind="web"))
    before = copy.deepcopy(data)
    text = recipe_to_cooklang(data, units="metric")
    parsed = read_cooklang(text)
    items = {i[1]: i for _, steps in parsed["sections"] for s in steps for i in s if i[0] == "@" and i[2]}
    assert items["stock"][2:4] == ("480-960%ml", "2 to 4 cups")
    amount, unit = items["stock"][2].split("%")
    quantity = parse_quantity(amount, strict=True)
    assert (quantity.value, quantity.max, unit) == (480, 960, "ml")
    assert items["salt"][2] == "1%tbsp"
    assert parsed["metadata"]["description"] == "Bake at 175°C."
    assert "175°C" in text and "350°F" not in text
    assert data == before
    assert recipe_to_cooklang(data) == recipe_to_cooklang(data, units="original")


PASSWORD = "a properly long passphrase"

_SCRIPT = f"""
    import database, passwords
    from app import app
    from kitchen import export_units

    app.config['TESTING'] = True
    database.claim_first_local_admin('boss', passwords.hash_password({PASSWORD!r}))
    database.create_local_user('cook', passwords.hash_password({PASSWORD!r}), is_admin=False)

    def sign_in(username):
        client = app.test_client()
        resp = client.post('/auth/local/login', json={{'username': username, 'password': {PASSWORD!r}}})
        assert resp.status_code == 200, resp.data
        return client
    boss, cook = sign_in('boss'), sign_in('cook')

    asked = []
    def account_units(username):
        asked.append(username)
        return {{'cook': 'metric', 'boss': 'us'}}.get(username, 'original')
    export_units.account_units = account_units
    export_units._temperatures = (
        lambda text, system: text.replace('350°F', '175°C') if system == 'metric' else text)

    rid = cook.post('/api/kitchen/recipes', json={{
        'name': 'Crepes', 'servings': 2, 'description': 'Bake at 350°F.',
        'ingredients': ['2 cups milk', '500 g flour', '2 to 4 cups stock', '1 tbsp sugar'],
        'steps': ['Bake at 350°F.'],
    }}).get_json()['id']
    cook.post('/api/kitchen/recipes', json={{'name': 'Toast', 'ingredients': ['1 cup milk'], 'steps': ['Toast.']}})
    out = {{}}
    for who, client in (('cook', cook), ('boss', boss)):
        asked.clear()
        r = client.get(f'/api/kitchen/recipes/{{rid}}/export')
        body = r.get_json()
        out['json_' + who] = {{'lines': body['recipeIngredient'], 'description': body['description'],
                              'step': body['recipeInstructions'][0]['text'],
                              'cache': r.headers.get('Cache-Control'),
                              'disposition': r.headers.get('Content-Disposition'), 'asked': list(asked)}}
        asked.clear()
        r = client.get('/api/kitchen/export')
        out['all_' + who] = {{'recipes': {{x['name']: x['recipeIngredient'] for x in r.get_json()['recipes']}},
                             'cache': r.headers.get('Cache-Control'),
                             'disposition': r.headers.get('Content-Disposition'), 'asked': list(asked)}}
        asked.clear()
        r = client.get(f'/api/kitchen/recipes/{{rid}}/export.cook')
        out['cook_' + who] = {{'body': r.get_data(as_text=True), 'cache': r.headers.get('Cache-Control'),
                              'type': r.headers.get('Content-Type'),
                              'disposition': r.headers.get('Content-Disposition'), 'asked': list(asked)}}
    out['library_after'] = [i['raw'] for i in cook.get(f'/api/kitchen/recipes/{{rid}}').get_json()['ingredients']]
    emit(**out)
"""


@pytest.fixture(scope="module")
def http():
    return _result(_run(textwrap.dedent(_SCRIPT), AUTH_MODE="local", KITCHEN_BACKFILL="false"))


def test_json_and_bulk_exports_use_requesting_account(http):
    cook, boss = http["json_cook"], http["json_boss"]
    assert cook["lines"] == ["480 ml milk (2 cups)", "500 g flour", "480-960 ml stock (2 to 4 cups)", "1 tbsp sugar"]
    assert (cook["description"], cook["step"]) == ("Bake at 175°C.", "Bake at 175°C.")
    assert boss["lines"] == ["2 cups milk", "1.1 lb flour (500 g)", "2 to 4 cups stock", "1 tbsp sugar"]
    assert boss["description"] == "Bake at 350°F."
    for record in (cook, boss):
        assert record["cache"] == "private, no-store"
        assert record["disposition"] == 'attachment; filename="crepes.json"'
    assert (cook["asked"], boss["asked"]) == (["cook"], ["boss"])
    all_cook, all_boss = http["all_cook"], http["all_boss"]
    assert all_cook["recipes"] == {"Crepes": cook["lines"], "Toast": ["240 ml milk (1 cup)"]}
    assert all_boss["recipes"] == {"Crepes": boss["lines"], "Toast": ["1 cup milk"]}
    # Looked up once per request, not once per recipe.
    assert (all_cook["asked"], all_boss["asked"]) == (["cook"], ["boss"])
    assert all_cook["cache"] == "private, no-store"
    assert all_cook["disposition"] == 'attachment; filename="pick-a-recipe-library.json"'
    assert http["library_after"] == ["2 cups milk", "500 g flour", "2 to 4 cups stock", "1 tbsp sugar"]


def test_cooklang_export_uses_requesting_account(http):
    cook, boss = http["cook_cook"], http["cook_boss"]
    assert "@milk{480%ml}(2 cups)" in cook["body"]
    assert "@stock{480-960%ml}(2 to 4 cups)" in cook["body"]
    assert "@flour{1.1%lb}(500 g)" in boss["body"]
    for record in (cook, boss):
        assert record["cache"] == "private, no-store"
        assert record["type"] == "text/plain; charset=utf-8"
        assert record["disposition"] == 'attachment; filename="crepes.cook"'
    assert (cook["asked"], boss["asked"]) == (["cook"], ["boss"])
