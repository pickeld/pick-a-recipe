"""Smart collections: a saved library filter, evaluated on every read."""

import json
import os
import sys
import textwrap
import unittest

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, 'ui'))

from app_harness import result as _result, run as _run  # noqa: E402
from kitchen import db, images, smart  # noqa: E402
from kitchen.recipes import RecipeConflict, RecipeInvalid  # noqa: E402


@pytest.fixture
def kitchen(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_FILE", str(tmp_path / "test.db"))
    monkeypatch.setattr(db, "IMAGES_DIR", str(tmp_path / "images"))
    monkeypatch.setattr(images, "IMAGES_DIR", str(tmp_path / "images"))
    monkeypatch.setattr(db, "_initialized_for", None)
    db.migrate()
    return tmp_path


def _schema(name, ingredients, tags, minutes=30):
    return {
        "name": name, "recipeYield": "4", "totalTime": f"PT{minutes}M", "keywords": tags,
        "recipeIngredient": ingredients,
        "recipeInstructions": [{"@type": "HowToStep", "text": "Cook it."}],
    }


@pytest.fixture
def library(kitchen):
    from kitchen.recipes import save_from_schema, set_user_meta
    ids = {
        "pasta": save_from_schema(_schema("Tomato pasta", ["400 g pasta", "800 g tomatoes"], ["Italian", "Dinner"]),
                                  source_kind="web"),
        "lasagne": save_from_schema(_schema("Beef lasagne", ["500 g beef", "200 g parmesan"], ["Italian"], 90),
                                    source_kind="video"),
        "schnitzel": save_from_schema(_schema("Chicken schnitzel", ["2 chicken breasts", "1 egg"], ["Dinner"]),
                                      source_kind="video"),
        "salad": save_from_schema(_schema("Green salad", ["1 lettuce", "1 cucumber"], ["Salad", "Quick"], 10),
                                  source_kind="manual"),
    }
    with db.connect() as conn:
        conn.execute("UPDATE recipes SET creator_name = 'Nonna Kitchen' WHERE id = ?", (ids["lasagne"],))
        conn.execute("UPDATE recipes SET creator_name = 'nonna kitchen' WHERE id = ?", (ids["schnitzel"],))
        conn.commit()
    set_user_meta("dana", ids["lasagne"], favorite=True, rating=5)
    set_user_meta("dana", ids["schnitzel"], rating=3)
    set_user_meta("dana", ids["salad"], favorite=True, rating=4)
    set_user_meta("noa", ids["pasta"], favorite=True, rating=5)
    return ids


# ===== Validation =====

def test_filter_is_canonical_with_every_key():
    got = smart.validate_filter({"tags": [" Italian ", "italian", "Dinner"], "min_rating": 4})
    assert got == {**smart.DEFAULTS, "tags": ["Italian", "Dinner"], "min_rating": 4}
    assert smart.loads(smart.dumps(got)) == got


@pytest.mark.parametrize("bad", [
    None,
    [],
    "tags=x",
    {"collection": 3},
    {"recipe_ids": ["a"]},
    {"tags": "Italian"},
    {"tags": ["x"] * 21},
    {"tags": ["x" * 61]},
    {"tags": [""]},
    {"tags": [3]},
    {"exclude_tags": [None]},
    {"exclude_ingredients": ["y" * 61]},
    {"q": "z" * 201},
    {"q": 5},
    {"min_rating": 0},
    {"min_rating": 6},
    {"min_rating": 4.5},
    {"min_rating": "4"},
    {"min_rating": True},
    {"max_minutes": 0},
    {"max_minutes": 24 * 60 + 1},
    {"favorites": 1},
    {"favorites": "true"},
    {"creator": ["Nonna"]},
    {"creator": "c" * 201},
    {"source_kind": "tiktok"},
    {"sort": "r.created_at; DROP TABLE recipes"},
    {"sort": None},
])
def test_bad_filters_are_refused(bad):
    with pytest.raises(RecipeInvalid):
        smart.validate_filter(bad)


def test_a_stored_value_that_stopped_validating_is_dropped_not_fatal():
    got = smart.loads('{"tags":["Soup"],"sort":"gone","kosher":"halal","extra":1}')
    assert got == {**smart.DEFAULTS, "tags": ["Soup"]}
    assert smart.loads(None) is None
    assert smart.loads("not json") == smart.DEFAULTS


# ===== Evaluation =====

def _ids(collection_id, username="dana", **kw):
    from kitchen.recipes import list_recipes
    return [r["id"] for r in list_recipes(username=username, collection_id=collection_id, **kw)["items"]]


def test_each_rule_narrows_the_library(library):
    from kitchen.recipes import create_collection

    def ids(**rules):
        return set(_ids(create_collection("c", filter=rules)))

    assert ids(tags=["italian"]) == {library["pasta"], library["lasagne"]}
    assert ids(tags=["Italian", "Dinner"]) == {library["pasta"]}
    assert ids(exclude_tags=["Dinner"]) == {library["lasagne"], library["salad"]}
    assert ids(min_rating=4) == {library["lasagne"], library["salad"]}
    assert ids(favorites=True) == {library["lasagne"], library["salad"]}
    assert ids(creator="NONNA kitchen") == {library["lasagne"], library["schnitzel"]}
    assert ids(source_kind="video") == {library["lasagne"], library["schnitzel"]}
    assert ids(max_minutes=30) == {library["pasta"], library["schnitzel"], library["salad"]}
    assert ids(exclude_ingredients=["beef"]) == {library["pasta"], library["schnitzel"], library["salad"]}
    assert ids(q="schnitzel") == {library["schnitzel"]}
    assert ids(source_kind="video", min_rating=4, favorites=True) == {library["lasagne"]}
    assert len(ids()) == 4


def test_a_submitted_kosher_key_is_accepted_and_dropped():
    # An old cached web build still sends it.
    assert smart.validate_filter({"kosher": None, "tags": ["Soup"]}) == {**smart.DEFAULTS, "tags": ["Soup"]}
    assert "kosher" not in smart.validate_filter({"kosher": "meat"})
    with pytest.raises(RecipeInvalid):
        smart.validate_filter({"halal": True})


def test_a_stored_kosher_rule_no_longer_narrows_the_collection(library):
    from kitchen.recipes import create_collection, list_collections
    cid = create_collection("Dinners", filter={"tags": ["Dinner"]})
    # Saved before kosher was removed: the stored JSON still has the rule.
    with db.connect() as conn:
        conn.execute("UPDATE collections SET filter = ? WHERE id = ?",
                     (json.dumps({**smart.DEFAULTS, "tags": ["Dinner"], "kosher": "meat"}), cid))
        conn.commit()
    assert set(_ids(cid)) == {library["pasta"], library["schnitzel"]}
    assert {c["id"]: c["count"] for c in list_collections("dana")}[cid] == 2


def test_favourites_and_rating_are_the_readers(library):
    from kitchen.recipes import create_collection
    cid = create_collection("Loved", filter={"favorites": True, "min_rating": 5})
    assert _ids(cid, "dana") == [library["lasagne"]]
    assert _ids(cid, "noa") == [library["pasta"]]
    assert _ids(cid, "someone") == []


def test_the_collection_sorts_unless_the_request_does(library):
    from kitchen.recipes import create_collection
    cid = create_collection("Best", filter={"min_rating": 3, "sort": "rating"})
    assert _ids(cid) == [library["lasagne"], library["salad"], library["schnitzel"]]
    assert _ids(cid, sort="name") == [library["lasagne"], library["schnitzel"], library["salad"]]


def test_request_filters_narrow_a_smart_collection_further(library):
    from kitchen.recipes import create_collection
    cid = create_collection("Dana's", filter={"favorites": True})
    assert _ids(cid, tags=["Salad"]) == [library["salad"]]


def test_it_follows_the_library_and_stores_no_ids(library):
    from kitchen.recipes import create_collection, save_from_schema, set_user_meta
    cid = create_collection("Quick", filter={"tags": ["Quick"]})
    assert _ids(cid) == [library["salad"]]
    soup = save_from_schema(_schema("Fast soup", ["1 l stock"], ["Quick"], 15))
    assert set(_ids(cid)) == {library["salad"], soup}
    loved = create_collection("Loved", filter={"favorites": True})
    set_user_meta("dana", library["salad"], favorite=False)
    assert _ids(loved) == [library["lasagne"]]
    with db.connect() as conn:
        assert conn.execute("SELECT COUNT(*) FROM collection_recipes").fetchone()[0] == 0


def test_listing_counts_for_the_reader(library):
    from kitchen.recipes import create_collection, list_collections, set_collection_membership
    manual = create_collection("Weeknights")
    set_collection_membership(manual, library["pasta"], True)
    loved = create_collection("Loved", filter={"favorites": True})
    by_id = {c["id"]: c for c in list_collections("dana")}
    assert (by_id[manual]["smart"], by_id[manual]["filter"], by_id[manual]["count"]) == (False, None, 1)
    assert by_id[loved]["smart"] is True
    assert by_id[loved]["filter"] == {**smart.DEFAULTS, "favorites": True}
    assert by_id[loved]["count"] == 2
    assert {c["id"]: c["count"] for c in list_collections("noa")}[loved] == 1


# ===== Changes =====

def test_manual_membership_is_refused_on_a_smart_collection(library):
    from kitchen.recipes import create_collection, set_collection_membership
    cid = create_collection("Quick", filter={"tags": ["Quick"]})
    for member in (True, False):
        with pytest.raises(RecipeConflict):
            set_collection_membership(cid, library["pasta"], member)


def test_rules_change_but_the_kind_does_not(library):
    from kitchen.recipes import create_collection, list_collections, update_collection
    cid = create_collection("Quick", filter={"tags": ["Quick"]})
    update_collection(cid, name="Italian", filter={"tags": ["Italian"]})
    got = next(c for c in list_collections("dana") if c["id"] == cid)
    assert (got["name"], got["filter"]["tags"], got["count"]) == ("Italian", ["Italian"], 2)
    with pytest.raises(RecipeInvalid):
        update_collection(cid, filter={"sort": "bogus"})
    with pytest.raises(RecipeInvalid):
        update_collection(cid, filter=None)
    with pytest.raises(RecipeInvalid):
        update_collection(cid, name="  ", filter={"tags": ["Soup"]})
    assert next(c for c in list_collections() if c["id"] == cid)["filter"]["tags"] == ["Italian"]
    manual = create_collection("Weeknights")
    with pytest.raises(RecipeConflict):
        update_collection(manual, filter={"tags": ["Quick"]})


def test_column_is_added_without_a_numbered_migration(kitchen):
    with db.connect() as conn:
        cols = {r[1] for r in conn.execute("PRAGMA table_info(collections)")}
    assert "filter" in cols
    assert ("collections", "filter", "TEXT") in db.ADDED_COLUMNS
    assert not any("filter TEXT" in sql for _, sql in db.MIGRATIONS)


# ===== HTTP =====

PASSWORD = 'a properly long passphrase'

_SCRIPT = f"""
    import database, passwords
    from app import app
    app.config['TESTING'] = True

    def sign_in(username):
        client = app.test_client()
        resp = client.post('/auth/local/login', json={{'username': username, 'password': {PASSWORD!r}}})
        assert resp.status_code == 200, resp.data
        return client

    database.claim_first_local_admin('boss', passwords.hash_password({PASSWORD!r}))
    database.create_local_user('cook', passwords.hash_password({PASSWORD!r}), is_admin=False)
    database.create_local_user('sous', passwords.hash_password({PASSWORD!r}), is_admin=False)
    boss, cook, sous = sign_in('boss'), sign_in('cook'), sign_in('sous')
    anon = app.test_client()
    out = {{}}

    def recipe(client, name, tags):
        return client.post('/api/kitchen/recipes', json={{
            'name': name, 'ingredients': ['1 onion'], 'steps': ['Cook.'], 'tags': tags,
        }}).get_json()['id']

    soup = recipe(cook, 'Onion soup', ['Soup'])
    stew = recipe(cook, 'Onion stew', ['Stew'])
    cook.put(f'/api/kitchen/recipes/{{soup}}/me', json={{'favorite': True, 'rating': 5}})

    made = cook.post('/api/kitchen/collections', json={{'name': 'Loved', 'filter': {{'favorites': True}}}})
    out['create'] = made.status_code
    cid = made.get_json()['id']
    out['bad_key'] = cook.post('/api/kitchen/collections', json={{'name': 'x', 'filter': {{'ids': [soup]}}}}).status_code
    out['bad_sort'] = cook.post('/api/kitchen/collections', json={{'name': 'x', 'filter': {{'sort': 'id'}}}}).status_code
    out['bad_type'] = cook.post('/api/kitchen/collections', json={{'name': 'x', 'filter': 'favorites'}}).status_code
    out['anon_create'] = anon.post('/api/kitchen/collections', json={{'name': 'x', 'filter': {{}}}}).status_code

    def listed(client):
        return {{c['id']: c for c in client.get('/api/kitchen/collections').get_json()['collections']}}

    out['cook_view'] = listed(cook)[cid]
    out['sous_count'] = listed(sous)[cid]['count']
    out['cook_recipes'] = [r['id'] == soup for r in cook.get(f'/api/kitchen/recipes?collection={{cid}}').get_json()['items']]
    out['sous_total'] = sous.get(f'/api/kitchen/recipes?collection={{cid}}').get_json()['total']

    out['add'] = cook.put(f'/api/kitchen/collections/{{cid}}/recipes/{{stew}}').status_code
    out['remove'] = cook.delete(f'/api/kitchen/collections/{{cid}}/recipes/{{soup}}').status_code

    out['patch_rules'] = sous.patch(f'/api/kitchen/collections/{{cid}}', json={{'filter': {{'tags': ['Stew']}}}}).status_code
    out['patch_bad'] = sous.patch(f'/api/kitchen/collections/{{cid}}', json={{'filter': {{'min_rating': 9}}}}).status_code
    out['patch_null'] = sous.patch(f'/api/kitchen/collections/{{cid}}', json={{'filter': None}}).status_code
    out['after_patch'] = [r['id'] == stew for r in sous.get(f'/api/kitchen/recipes?collection={{cid}}').get_json()['items']]

    manual = cook.post('/api/kitchen/collections', json={{'name': 'Weeknights'}}).get_json()['id']
    out['manual_add'] = cook.put(f'/api/kitchen/collections/{{manual}}/recipes/{{stew}}').status_code
    out['manual_to_smart'] = cook.patch(f'/api/kitchen/collections/{{manual}}', json={{'filter': {{}}}}).status_code
    out['manual_view'] = listed(boss)[manual]

    out['filters'] = [
        cook.get('/api/kitchen/recipes?min_rating=5').get_json()['total'],
        cook.get('/api/kitchen/recipes?source=manual').get_json()['total'],
        cook.get('/api/kitchen/recipes?creator=nobody').get_json()['total'],
    ]
    out['creators'] = cook.get('/api/kitchen/creators').get_json()

    out['other_user_delete'] = boss.delete(f'/api/kitchen/collections/{{cid}}').status_code
    out['gone'] = cid in listed(cook)
    emit(**out)
"""


class TestSmartCollectionsHttp(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.res = _result(_run(textwrap.dedent(_SCRIPT), AUTH_MODE='local', KITCHEN_BACKFILL='false'))

    def test_create_and_validate(self):
        self.assertEqual(self.res['create'], 201)
        self.assertEqual(self.res['bad_key'], 400)
        self.assertEqual(self.res['bad_sort'], 400)
        self.assertEqual(self.res['bad_type'], 400)
        self.assertEqual(self.res['anon_create'], 401)

    def test_listed_as_smart_and_evaluated_for_the_reader(self):
        view = self.res['cook_view']
        self.assertTrue(view['smart'])
        self.assertTrue(view['filter']['favorites'])
        self.assertEqual(view['count'], 1)
        self.assertEqual(self.res['sous_count'], 0)
        self.assertEqual(self.res['cook_recipes'], [True])
        self.assertEqual(self.res['sous_total'], 0)

    def test_manual_membership_refused(self):
        self.assertEqual(self.res['add'], 409)
        self.assertEqual(self.res['remove'], 409)
        self.assertEqual(self.res['manual_add'], 200)

    def test_rules_edit_like_any_shared_collection(self):
        self.assertEqual(self.res['patch_rules'], 200)
        self.assertEqual(self.res['patch_bad'], 400)
        self.assertEqual(self.res['patch_null'], 400)
        self.assertEqual(self.res['after_patch'], [True])
        self.assertEqual(self.res['manual_to_smart'], 409)
        self.assertFalse(self.res['manual_view']['smart'])
        self.assertIsNone(self.res['manual_view']['filter'])

    def test_library_filters(self):
        self.assertEqual(self.res['filters'], [1, 2, 0])
        self.assertEqual(self.res['creators'], {'creators': []})

    def test_shared_like_manual_collections(self):
        self.assertEqual(self.res['other_user_delete'], 200)
        self.assertFalse(self.res['gone'])


if __name__ == '__main__':
    unittest.main()
