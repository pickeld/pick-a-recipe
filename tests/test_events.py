"""Event menus: migration 3, presets, scaling, the combined list, the kosher check, HTTP."""

import os
import sys
import textwrap
import unittest

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, 'ui'))

from kitchen import db, events, images  # noqa: E402
from kitchen.recipes import RecipeInvalid, RecipeNotFound, save_from_schema, set_kosher  # noqa: E402

from app_harness import result as _result, run as _run  # noqa: E402


@pytest.fixture
def kitchen(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_FILE", str(tmp_path / "test.db"))
    monkeypatch.setattr(db, "IMAGES_DIR", str(tmp_path / "images"))
    monkeypatch.setattr(images, "IMAGES_DIR", str(tmp_path / "images"))
    monkeypatch.setattr(db, "_initialized_for", None)
    db.migrate()
    return tmp_path


def _recipe(name, ingredients, servings="4"):
    return save_from_schema({
        "name": name, "recipeYield": servings, "recipeIngredient": ingredients,
        "recipeInstructions": [{"@type": "HowToStep", "text": "Cook."}],
    }, source_kind="manual")


def _event(**extra):
    return events.create_event({"name": "Friday", "date": "2026-12-11", "guests": 8, **extra}, created_by="cook")


# ===== Migration =====

def test_migration_3_creates_the_tables_once(kitchen, monkeypatch):
    with db.connect() as conn:
        assert db.current_version(conn) == 3
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    assert {"events", "event_dishes"} <= tables
    monkeypatch.setattr(db, "_initialized_for", None)
    db.migrate()
    with db.connect() as conn:
        assert conn.execute("SELECT COUNT(*) FROM kitchen_schema_version WHERE version = 3").fetchone()[0] == 1


def test_migration_3_upgrades_a_version_2_database(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_FILE", str(tmp_path / "old.db"))
    monkeypatch.setattr(db, "IMAGES_DIR", str(tmp_path / "images"))
    monkeypatch.setattr(db, "_initialized_for", None)
    monkeypatch.setattr(db, "MIGRATIONS", db.MIGRATIONS[:2])
    db.migrate()
    monkeypatch.undo()
    monkeypatch.setattr(db, "DB_FILE", str(tmp_path / "old.db"))
    monkeypatch.setattr(db, "IMAGES_DIR", str(tmp_path / "images"))
    monkeypatch.setattr(db, "_initialized_for", None)
    assert db.migrate() == 3
    with db.connect() as conn:
        assert [r[0] for r in conn.execute("SELECT version FROM kitchen_schema_version ORDER BY version")] == [1, 2, 3]


def test_deleting_a_recipe_or_event_cascades(kitchen):
    soup = _recipe("Soup", ["1 onion"])
    event_id = _event()
    events.add_dish(event_id, soup, "soup")
    from kitchen.recipes import delete_recipe
    delete_recipe(soup)
    assert events.get_event(event_id)["dishes"] == []
    events.add_dish(event_id, _recipe("Salad", ["1 cucumber"]))
    events.delete_event(event_id)
    with db.connect() as conn:
        assert conn.execute("SELECT COUNT(*) FROM event_dishes").fetchone()[0] == 0


# ===== Presets =====

def test_presets_cover_the_holidays_in_english_and_hebrew():
    keys = [p["key"] for p in events.presets()]
    assert keys == [
        "shabbat_dinner", "shabbat_lunch", "rosh_hashana", "yom_kippur_break_fast", "sukkot",
        "hanukkah", "purim_seudah", "pesach_seder", "shavuot",
    ]
    for preset in events.presets():
        assert preset["name"]["en"] and preset["name"]["he"]
        assert any("֐" <= ch <= "׿" for ch in preset["name"]["he"])
        assert preset["courses"] and set(preset["courses"]) <= set(events.COURSES)
        if preset["note"] is not None:
            assert preset["note"]["en"] and any("֐" <= ch <= "׿" for ch in preset["note"]["he"])
    by_key = {p["key"]: p for p in events.presets()}
    assert "chametz" in by_key["pesach_seder"]["note"]["en"]
    assert "חמץ" in by_key["pesach_seder"]["note"]["he"]
    assert by_key["shavuot"]["expect"] == "dairy"


def test_create_from_a_preset_takes_its_name_and_courses(kitchen):
    he = events.create_event({"preset": "pesach_seder", "date": "2027-04-21", "guests": 12, "lang": "he"})
    got = events.get_event(he)
    assert got["name"] == "ליל הסדר"
    assert got["courses"] == events.PRESETS["pesach_seder"]["courses"]
    assert "chametz" in got["preset_info"]["note"]["en"]
    assert got["dishes"] == []
    en = events.get_event(events.create_event({"preset": "shabbat_dinner", "date": "2026-12-11", "guests": 6}))
    assert en["name"] == "Shabbat dinner"
    blank = events.get_event(_event())
    assert blank["courses"] == [] and blank["preset_info"] is None


# ===== Validation =====

@pytest.mark.parametrize("bad", [
    {"guests": 0}, {"guests": 201}, {"guests": 2.5}, {"guests": "many"}, {"guests": True}, {"guests": None},
    {"date": "next friday"}, {"name": "   "}, {"preset": "christmas"}, {"courses": ["main", "brunch"]},
    {"courses": "main"},
])
def test_event_input_is_validated(kitchen, bad):
    with pytest.raises(RecipeInvalid):
        events.create_event({"name": "Friday", "date": "2026-12-11", "guests": 8, **bad})


def test_guest_bounds_are_inclusive(kitchen):
    assert events.get_event(events.create_event({"name": "a", "date": "2026-12-11", "guests": 1}))["guests"] == 1
    assert events.get_event(events.create_event({"name": "b", "date": "2026-12-11", "guests": "200"}))["guests"] == 200


@pytest.mark.parametrize("bad", ["nan", "inf", "-inf", float("nan"), float("inf")])
def test_non_finite_guests_are_refused(kitchen, bad):
    event_id = events.create_event({"name": "a", "date": "2026-12-11", "guests": 4})
    with pytest.raises(RecipeInvalid):
        events.get_event(event_id, guests=bad)
    with pytest.raises(RecipeInvalid):
        events.create_event({"name": "b", "date": "2026-12-11", "guests": bad})


def test_dishes_are_validated_and_bounded(kitchen, monkeypatch):
    soup = _recipe("Soup", ["1 onion"])
    event_id = _event()
    with pytest.raises(RecipeInvalid):
        events.add_dish(event_id, soup, "brunch")
    with pytest.raises(RecipeInvalid):
        events.add_dish(event_id, None)
    with pytest.raises(RecipeNotFound):
        events.add_dish(event_id, "no-such-recipe")
    with pytest.raises(RecipeNotFound):
        events.add_dish(9999, soup)
    monkeypatch.setattr(events, "MAX_DISHES", 2)
    events.add_dish(event_id, soup)
    events.add_dish(event_id, soup, "main")
    with pytest.raises(RecipeInvalid):
        events.add_dish(event_id, soup)
    other = _event()
    dish = events.get_event(event_id)["dishes"][0]["id"]
    with pytest.raises(RecipeNotFound):
        events.remove_dish(other, dish)
    with pytest.raises(RecipeNotFound):
        events.update_dish(other, dish, {"course": "main"})


# ===== Scaling and shopping =====

def test_every_dish_scales_to_the_guests(kitchen):
    soup = _recipe("Soup", ["400 g lentils", "1 onion"], servings="4")
    unscaled = _recipe("Bread", ["500 g flour"], servings="")
    event_id = _event()
    events.add_dish(event_id, soup, "soup")
    events.add_dish(event_id, unscaled, "starter")
    got = events.get_event(event_id)
    by_name = {d["name"]: d for d in got["dishes"]}
    assert by_name["Soup"]["servings"] == 8 and by_name["Soup"]["scaled"]
    lentils = next(i for i in by_name["Soup"]["ingredients"] if i["food"] == "lentils")
    assert lentils["display_quantity"] == "800"
    assert not by_name["Bread"]["scaled"]
    preview = events.get_event(event_id, guests=2)
    assert preview["preview_guests"] == 2 and preview["guests"] == 8
    assert next(i for i in preview["dishes"][0]["ingredients"] if i["food"] == "lentils")["display_quantity"] == "200"
    events.update_event(event_id, {"guests": 12})
    assert events.get_event(event_id)["dishes"][0]["servings"] == 12


def test_the_menu_goes_to_one_merged_list(kitchen):
    from kitchen import shopping

    soup = _recipe("Soup", ["400 g tomatoes", "1 onion", "1 l water"], servings="4")
    salad = _recipe("Salad", ["200 g tomatoes", "1 cucumber"], servings="2")
    event_id = _event()
    events.add_dish(event_id, soup, "soup")
    events.add_dish(event_id, salad, "salad")
    list_id = shopping.default_list_id()
    totals = shopping.generate_from_event(list_id, event_id)
    assert totals["recipes"] == 2
    items = {i["food"]: i for i in shopping.list_items(list_id)}
    # 400 g for 4 -> 800 g, 200 g for 2 -> 800 g: one line of 1.6 kg from both dishes.
    tomatoes = items["tomatoes"]
    assert (tomatoes["quantity"], tomatoes["unit"]) in ((1600, "g"), (1.6, "kg"))
    assert {s["name"] for s in tomatoes["sources"]} == {"Soup", "Salad"}
    assert items["onion"]["quantity"] == 2 and items["cucumber"]["quantity"] == 4
    assert "water" not in items


# ===== Kosher check =====

def _menu(*recipes):
    event_id = _event()
    for recipe_id in recipes:
        events.add_dish(event_id, recipe_id)
    return events.get_event(event_id)["kosher_check"]


def test_meat_and_dairy_dishes_conflict(kitchen):
    meat = _recipe("Roast", ["1 kg beef brisket"])
    dairy = _recipe("Cheesecake", ["500 g cream cheese"])
    check = _menu(meat, dairy)
    assert check["conflict"] and check["suggested"]
    assert len(check["meat"]) == 1 and len(check["dairy"]) == 1


def test_parve_and_unknown_never_conflict(kitchen):
    meat = _recipe("Roast", ["1 kg beef brisket"])
    parve = _recipe("Salad", ["1 cucumber", "1 tomato"])
    unknown = _recipe("Mystery cake", ["200 g margarine"])
    check = _menu(meat, parve, unknown)
    assert not check["conflict"]
    assert len(check["unknown"]) == 1 and len(check["parve"]) == 1
    # Unknown is never folded into parve.
    assert set(check["unknown"]).isdisjoint(check["parve"])


def test_unknown_with_dairy_is_not_a_conflict(kitchen):
    dairy = _recipe("Quiche", ["200 g cheddar"])
    unknown = _recipe("Mystery", ["200 g margarine"])
    assert not _menu(dairy, unknown)["conflict"]


def test_a_mixed_dish_alone_conflicts(kitchen):
    mixed = _recipe("Cheeseburger", ["1 beef burger", "1 slice cheddar"])
    check = _menu(mixed)
    assert check["conflict"] and len(check["mixed"]) == 1


def test_the_users_value_wins_over_the_suggestion(kitchen):
    meat = _recipe("Roast", ["1 kg beef brisket"])
    unknown = _recipe("Mystery", ["200 g margarine"])
    set_kosher(unknown, "dairy")
    check = _menu(meat, unknown)
    assert check["conflict"]
    set_kosher(unknown, "parve")
    assert not _menu(meat, unknown)["conflict"]
    set_kosher(meat, "meat")
    assert not _menu(meat, unknown)["suggested"]


def test_shavuot_flags_meat_against_its_dairy_custom(kitchen):
    meat = _recipe("Roast", ["1 kg beef brisket"])
    event_id = events.create_event({"preset": "shavuot", "date": "2027-06-11", "guests": 6})
    events.add_dish(event_id, meat, "main")
    check = events.get_event(event_id)["kosher_check"]
    assert check["expect"] == "dairy" and len(check["against_expect"]) == 1
    assert not check["conflict"]


# ===== HTTP: auth, shared household data, validation =====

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
    boss, cook = sign_in('boss'), sign_in('cook')
    anon = app.test_client()
    out = {{}}

    out['anon_list'] = anon.get('/api/kitchen/events').status_code
    out['anon_presets'] = anon.get('/api/kitchen/events/presets').status_code
    out['anon_create'] = anon.post('/api/kitchen/events', json={{'name': 'x', 'date': '2026-12-11', 'guests': 2}}).status_code
    presets = cook.get('/api/kitchen/events/presets').get_json()
    out['preset_count'] = len(presets['presets'])
    out['limits'] = presets['limits']

    rid = cook.post('/api/kitchen/recipes', json={{
        'name': 'Lentil soup', 'servings': 4, 'ingredients': ['200 g lentils', '1 onion'], 'steps': ['Simmer.'],
    }}).get_json()['id']

    created = cook.post('/api/kitchen/events', json={{'preset': 'shabbat_dinner', 'date': '2026-12-11', 'guests': 8}})
    out['create'] = created.status_code
    event = created.get_json()
    eid = event['id']
    out['created_by'] = event['created_by']
    out['bad_guests'] = cook.post('/api/kitchen/events', json={{'name': 'x', 'date': '2026-12-11', 'guests': 500}}).status_code
    out['bad_course'] = cook.post(f'/api/kitchen/events/{{eid}}/dishes', json={{'recipe_id': rid, 'course': 'brunch'}}).status_code
    out['add_dish'] = cook.post(f'/api/kitchen/events/{{eid}}/dishes', json={{'recipe_id': rid, 'course': 'soup'}}).status_code
    out['missing'] = cook.get('/api/kitchen/events/9999').status_code
    out['bad_preview'] = cook.get(f'/api/kitchen/events/{{eid}}?guests=0').status_code

    # Household data: the other user sees, edits and shops the same event.
    seen = boss.get(f'/api/kitchen/events/{{eid}}').get_json()
    out['boss_sees'] = [d['name'] for d in seen['dishes']]
    out['boss_lentils'] = seen['dishes'][0]['ingredients'][0]['display_quantity']
    out['boss_patch'] = boss.patch(f'/api/kitchen/events/{{eid}}', json={{'guests': 4}}).get_json()['guests']
    out['still_cooks'] = cook.get('/api/kitchen/events').get_json()['events'][0]['created_by']
    shop = boss.post(f'/api/kitchen/events/{{eid}}/shopping', json={{}})
    out['shop_status'] = shop.status_code
    out['shop_recipes'] = shop.get_json()['recipes']
    out['delete'] = boss.delete(f'/api/kitchen/events/{{eid}}').status_code
    out['after_delete'] = cook.get(f'/api/kitchen/events/{{eid}}').status_code
    emit(**out)
"""


class TestEventsHttp(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.res = _result(_run(textwrap.dedent(_SCRIPT), AUTH_MODE='local', KITCHEN_BACKFILL='false'))

    def test_anonymous_is_rejected(self):
        self.assertEqual(self.res['anon_list'], 401)
        self.assertEqual(self.res['anon_presets'], 401)
        self.assertEqual(self.res['anon_create'], 401)

    def test_presets_and_limits(self):
        self.assertEqual(self.res['preset_count'], 9)
        self.assertEqual(self.res['limits'], {'guests': [1, 200], 'dishes': 40})

    def test_create_records_the_creator(self):
        self.assertEqual(self.res['create'], 201)
        self.assertEqual(self.res['created_by'], 'cook')
        self.assertEqual(self.res['still_cooks'], 'cook')

    def test_validation(self):
        self.assertEqual(self.res['bad_guests'], 400)
        self.assertEqual(self.res['bad_course'], 400)
        self.assertEqual(self.res['add_dish'], 201)
        self.assertEqual(self.res['missing'], 404)
        self.assertEqual(self.res['bad_preview'], 400)

    def test_events_are_shared_by_the_household(self):
        self.assertEqual(self.res['boss_sees'], ['Lentil soup'])
        self.assertEqual(self.res['boss_lentils'], '400')
        self.assertEqual(self.res['boss_patch'], 4)
        self.assertEqual(self.res['shop_status'], 200)
        self.assertEqual(self.res['shop_recipes'], 1)
        self.assertEqual(self.res['delete'], 200)
        self.assertEqual(self.res['after_delete'], 404)

