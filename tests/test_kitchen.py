"""Kitchen library, planner, shopping, Sous Chef and importers."""

import base64
import gzip
import io
import json
import os
import sqlite3
import sys
import zipfile
from datetime import date, timedelta

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from kitchen import db, images  # noqa: E402


@pytest.fixture
def kitchen(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_FILE", str(tmp_path / "test.db"))
    monkeypatch.setattr(db, "IMAGES_DIR", str(tmp_path / "images"))
    monkeypatch.setattr(images, "IMAGES_DIR", str(tmp_path / "images"))
    monkeypatch.setattr(db, "_initialized_for", None)
    db.migrate()
    return tmp_path


def _schema(name="Tomato pasta", servings="4 servings", ingredients=None, url="", tags=None):
    return {
        "name": name,
        "description": "A weeknight dinner",
        "recipeYield": servings,
        "totalTime": "PT30M",
        "url": url,
        "keywords": tags or ["Italian", "Dinner"],
        "recipeIngredient": ingredients or [
            "400 g pasta", "2 tbsp olive oil", "3 cloves garlic", "800 g tomatoes", "1 tsp salt",
        ],
        "recipeInstructions": [
            {"@type": "HowToStep", "text": "Boil the pasta for 10 minutes."},
            {"@type": "HowToStep", "text": "Fry the garlic in olive oil, add the tomatoes and simmer 15 minutes."},
        ],
    }


# ===== Schema =====

def test_migrate_is_versioned_and_idempotent(kitchen, monkeypatch):
    with db.connect() as conn:
        assert db.current_version(conn) == len(db.MIGRATIONS)
    monkeypatch.setattr(db, "_initialized_for", None)
    db.migrate()
    with db.connect() as conn:
        rows = conn.execute("SELECT COUNT(*) FROM kitchen_schema_version").fetchone()[0]
    assert rows == len(db.MIGRATIONS)


def test_migration_4_drops_the_kosher_columns_and_keeps_the_data(tmp_path, monkeypatch):
    path = str(tmp_path / "old.db")
    monkeypatch.setattr(db, "DB_FILE", path)
    monkeypatch.setattr(db, "IMAGES_DIR", str(tmp_path / "images"))
    monkeypatch.setattr(images, "IMAGES_DIR", str(tmp_path / "images"))
    monkeypatch.setattr(db, "_initialized_for", None)
    db.migrate()
    # Rebuild what a database from before the removal holds.
    with db.connect() as conn:
        conn.execute("ALTER TABLE recipes ADD COLUMN kosher_auto TEXT")
        conn.execute("ALTER TABLE recipes ADD COLUMN kosher_override TEXT")
        conn.execute(
            "INSERT INTO recipes(id, slug, name, kosher_auto, kosher_override) VALUES ('r1', 'soup', 'Soup', 'meat', 'parve')"
        )
        conn.execute("INSERT INTO kitchen_meta(key, value) VALUES ('kosher_rules', 'abc')")
        conn.execute("DELETE FROM kitchen_schema_version WHERE version = 4")
        conn.commit()
    monkeypatch.setattr(db, "_initialized_for", None)
    db.migrate()
    with db.connect() as conn:
        cols = {r[1] for r in conn.execute("PRAGMA table_info(recipes)")}
        assert not {"kosher_auto", "kosher_override"} & cols
        assert conn.execute("SELECT name FROM recipes WHERE id = 'r1'").fetchone()[0] == "Soup"
        assert db.current_version(conn) == len(db.MIGRATIONS)
    assert db.get_meta("kosher_rules") is None


def test_a_blocked_column_drop_keeps_both_columns_and_says_why(kitchen, monkeypatch):
    with db.connect() as conn:
        conn.execute("ALTER TABLE recipes ADD COLUMN kosher_auto TEXT")
        conn.execute("ALTER TABLE recipes ADD COLUMN kosher_override TEXT")
        conn.execute("CREATE INDEX idx_override ON recipes(kosher_override)")
        conn.commit()
    monkeypatch.setattr(db, "_initialized_for", None)
    with pytest.raises(RuntimeError, match="index, trigger or view"):
        db.migrate()
    with db.connect() as conn:
        cols = {r[1] for r in conn.execute("PRAGMA table_info(recipes)")}
        assert {"kosher_auto", "kosher_override"} <= cols
        conn.execute("DROP INDEX idx_override")
        conn.commit()
    db.migrate()
    with db.connect() as conn:
        assert not {"kosher_auto", "kosher_override"} & {r[1] for r in conn.execute("PRAGMA table_info(recipes)")}


def test_two_processes_booting_together_drop_the_columns_once(kitchen):
    import subprocess
    with db.connect() as conn:
        conn.execute("ALTER TABLE recipes ADD COLUMN kosher_auto TEXT")
        conn.execute("ALTER TABLE recipes ADD COLUMN kosher_override TEXT")
        conn.commit()
    boot = (
        "import sys; sys.path.insert(0, sys.argv[1]); from kitchen import db;"
        "db.DB_FILE = sys.argv[2]; db.IMAGES_DIR = sys.argv[3]; db.migrate()"
    )
    args = [sys.executable, "-c", boot, ROOT, db.DB_FILE, str(kitchen / "images")]
    procs = [subprocess.Popen(args, stderr=subprocess.PIPE, text=True) for _ in range(4)]
    for proc in procs:
        _, err = proc.communicate(timeout=60)
        assert proc.returncode == 0, err
    with db.connect() as conn:
        assert not {"kosher_auto", "kosher_override"} & {r[1] for r in conn.execute("PRAGMA table_info(recipes)")}


def test_a_fresh_database_has_no_kosher_columns(kitchen):
    with db.connect() as conn:
        cols = {r[1] for r in conn.execute("PRAGMA table_info(recipes)")}
    assert not {"kosher_auto", "kosher_override"} & cols


# ===== Recipes =====

def test_save_scale_and_convert(kitchen):
    from kitchen.recipes import get_recipe, save_from_schema

    rid = save_from_schema(_schema(), source_kind="web")
    full = get_recipe(rid)
    assert full["base_servings"] == 4
    pasta = next(i for i in full["ingredients"] if i["food"] == "pasta")
    assert pasta["amount"] == 400 and pasta["unit"] == "g"

    half = get_recipe(rid, servings=2)
    pasta = next(i for i in half["ingredients"] if i["food"] == "pasta")
    assert pasta["amount"] == 200
    salt = next(i for i in half["ingredients"] if i["food"] == "salt")
    assert salt["amount"] == 0.5
    assert salt["display_quantity"] == "½"

    us = get_recipe(rid, units="us")
    tomatoes = next(i for i in us["ingredients"] if "tomato" in i["food"])
    assert tomatoes["display_unit"] in ("lb", "oz")

    timers = [t for s in full["steps"] for t in s["timers"]]
    assert {t["seconds"] for t in timers} == {600, 900}
    garlic_pos = next(i["position"] for i in full["ingredients"] if i["food"].startswith("garlic"))
    assert garlic_pos in full["steps"][1]["ingredient_refs"]


def test_search_filters_and_user_meta(kitchen):
    from kitchen.recipes import list_recipes, log_cook, save_from_schema, set_user_meta

    pasta = save_from_schema(_schema())
    salad = save_from_schema(_schema(
        name="Chicken salad", tags=["Salad"],
        ingredients=["300 g chicken breast", "1 lettuce", "2 tbsp olive oil"],
    ))
    assert [r["id"] for r in list_recipes(q="chick")["items"]] == [salad]
    assert [r["id"] for r in list_recipes(q="tomatoes")["items"]] == [pasta]
    assert [r["id"] for r in list_recipes(exclude_ingredients=["chicken"])["items"]] == [pasta]
    assert [r["id"] for r in list_recipes(tags=["salad"])["items"]] == [salad]

    set_user_meta("dana", salad, favorite=True, rating=5)
    assert [r["id"] for r in list_recipes(username="dana", favorites_only=True)["items"]] == [salad]
    assert list_recipes(username="noa", favorites_only=True)["items"] == []
    log_cook("dana", pasta)
    assert list_recipes(username="dana", sort="recently_cooked")["items"][0]["id"] == pasta


def test_update_recipe_rejects_unknown_fields(kitchen):
    from kitchen.recipes import get_recipe, save_from_schema, update_recipe

    rid = save_from_schema(_schema())
    update_recipe(rid, {"name": "Better pasta", "servings": 2, "tags": ["Quick"], "id": "hijack"})
    recipe = get_recipe(rid)
    assert recipe["id"] == rid
    assert recipe["name"] == "Better pasta"
    assert recipe["tags"] == ["Quick"]
    assert recipe["base_servings"] == 2


def test_library_target_dedupes_by_url(kitchen):
    from kitchen.library import save_pipeline_recipe
    from kitchen.recipes import get_recipe, list_recipes

    url = "https://example.com/pasta"
    first = save_pipeline_recipe(_schema(url=url), None)
    second = save_pipeline_recipe(_schema(name="Tomato pasta v2", url=url), None)
    assert first == second
    assert list_recipes()["total"] == 1
    assert get_recipe(first)["name"] == "Tomato pasta v2"


def test_images_are_reencoded_and_path_safe(kitchen):
    PIL = pytest.importorskip("PIL.Image")
    buf = io.BytesIO()
    PIL.new("RGB", (3000, 1000), "red").save(buf, format="PNG")
    name = images.store_image_bytes(buf.getvalue())
    assert name.endswith(".jpg")
    with PIL.open(images.image_path(name)) as img:
        assert img.format == "JPEG" and max(img.size) == images.MAX_SIDE
    assert images.image_path("../test.db") is None
    with pytest.raises(images.ImageError):
        images.store_image_bytes(b"<svg></svg>")


# ===== Shopping =====

def test_shopping_merges_recipes(kitchen):
    from kitchen import shopping
    from kitchen.recipes import save_from_schema

    a = save_from_schema(_schema())
    b = save_from_schema(_schema(name="Tomato soup", ingredients=["400 g tomatoes", "1 onion", "1 l water"]))
    list_id = shopping.default_list_id()
    shopping.add_recipe(list_id, a)
    shopping.add_recipe(list_id, b)

    items = {i["food"]: i for i in shopping.list_items(list_id)}
    assert items["tomatoes"]["quantity"] == 1200
    assert len(items["tomatoes"]["sources"]) == 2
    assert not items["garlic"]["excluded"]
    assert "water" not in items
    groups = [g["aisle"] for g in shopping.grouped(list(items.values()))]
    assert groups.index("produce") < groups.index("pantry")


def test_shopping_last_write_wins(kitchen):
    from kitchen import shopping

    list_id = shopping.default_list_id()
    item = shopping.add_item(list_id, food="2 kg tomatoes")
    row = shopping.list_items(list_id)[0]
    assert row["food"] == "tomatoes" and row["quantity"] == 2 and row["unit"] == "kg"

    newer = shopping.update_item(item, {"checked": True})
    assert not newer.get("stale")
    older = shopping.update_item(item, {"checked": False, "client_ts": "2000-01-01T00:00:00Z"})
    assert older.get("stale")
    assert shopping.list_items(list_id)[0]["checked"]
    future = shopping.update_item(item, {"note": "ripe", "client_ts": "2999-01-01T00:00:00Z"})
    assert future["updated_at"] < "2999"


# ===== Meal plan =====

def test_plan_leftovers_and_generate(kitchen):
    from kitchen import mealplan, shopping
    from kitchen.recipes import save_from_schema

    rid = save_from_schema(_schema())
    today = date.today()
    cook = mealplan.add_entry(plan_date=today.isoformat(), slot="dinner", recipe_id=rid, servings=4)
    mealplan.add_entry(plan_date=(today + timedelta(days=1)).isoformat(), slot="lunch", leftover_of=cook, servings=2)
    plan = mealplan.cooking_plan(today.isoformat(), (today + timedelta(days=6)).isoformat())
    assert len(plan) == 1 and plan[0]["servings"] == 6

    list_id = shopping.default_list_id()
    totals = shopping.generate_from_plan(list_id, today.isoformat(), (today + timedelta(days=6)).isoformat())
    assert totals["recipes"] == 1
    pasta = next(i for i in shopping.list_items(list_id) if i["food"] == "pasta")
    assert pasta["quantity"] == 600

    empty = mealplan.empty_slots(today.isoformat(), (today + timedelta(days=1)).isoformat(), ["dinner", "lunch"])
    assert (today.isoformat(), "dinner") not in empty
    assert ((today + timedelta(days=1)).isoformat(), "lunch") not in empty
    assert (today.isoformat(), "lunch") in empty


def test_ics_feed_is_escaped(kitchen):
    from kitchen import mealplan

    mealplan.add_entry(plan_date=date.today().isoformat(), slot="dinner", title="Pizza, night; fun\\")
    feed = mealplan.ics_feed("https://chef.example")
    assert "BEGIN:VCALENDAR" in feed and "\r\n" in feed
    assert "Pizza\\, night\\; fun\\\\" in feed


# ===== Tokens =====

def test_tokens_are_hashed(kitchen):
    from kitchen import tokens
    from kitchen.recipes import save_from_schema

    rid = save_from_schema(_schema())
    token = tokens.create_share_link(rid, "dana")
    assert tokens.shared_recipe(token) == rid
    assert tokens.shared_recipe(token[:-1] + ("A" if token[-1] != "A" else "B")) is None
    assert tokens.shared_recipe("../../etc") is None
    with sqlite3.connect(db.DB_FILE) as conn:
        stored = [r[0] for r in conn.execute("SELECT token_hash FROM share_links")]
    assert token not in stored and stored == [tokens.token_hash(token)]

    ics = tokens.rotate_ics_token("dana")
    assert tokens.ics_user(ics) == "dana"
    assert tokens.ics_user(tokens.rotate_ics_token("dana")) == "dana"
    assert tokens.ics_user(ics) is None


# ===== Sous Chef =====

def _library_for_souschef():
    from kitchen.recipes import save_from_schema

    return {
        "pasta": save_from_schema(_schema()),
        "chicken": save_from_schema(_schema(
            name="Roast chicken", ingredients=["1 chicken", "2 lemons", "4 cloves garlic", "1 tsp salt"],
        )),
        "eggplant": save_from_schema(_schema(
            name="Roasted eggplant", ingredients=["2 eggplants", "3 tbsp tahini", "1 lemon", "salt"],
        )),
    }


def test_scoring_ranks_by_coverage_and_diet(kitchen):
    from kitchen import souschef

    ids = _library_for_souschef()
    ranked = souschef.score_recipes(["garlic", "lemon", "chicken"], seed=1)
    assert ranked[0]["id"] == ids["chicken"]
    assert ranked[0]["missing"] == []
    assert "salt" not in ranked[0]["have"]

    veg = souschef.score_recipes(["garlic", "lemon", "eggplant"], diets=["vegetarian"], seed=1)
    veg_ids = [r["id"] for r in veg]
    assert ids["chicken"] not in veg_ids and ids["eggplant"] in veg_ids

    assert souschef.score_recipes(["chocolate"]) == []
    assert len(souschef.score_recipes([])) == 3


def test_message_words_find_recipes(kitchen, monkeypatch):
    from kitchen import souschef
    from kitchen.recipes import save_from_schema

    ids = _library_for_souschef()
    ids["asparagus"] = save_from_schema(_schema(
        name="פסטה ירוקה", ingredients=["200 גרם אספרגוס", "250 גרם פסטה", "1 לימון"],
    ))

    assert souschef.message_terms("משהו עם ואספרגוס לארוחת ערב") == ["אספרגוס", "ואספרגוס"]
    assert "with" not in souschef.message_terms("something with eggplant")

    seen = {}

    def fake_ask(system, payload, model):
        seen["system"] = system
        seen["top"] = payload["candidates"][0]
        return souschef.SousChefSuggestions(reply="יש", picks=[])

    monkeypatch.setattr(souschef, "_ask", fake_ask)
    souschef.suggest(username="dana", on_hand=[], message="ואספרגוס", lang="he")
    assert seen["top"]["id"] == ids["asparagus"]
    assert seen["top"]["mentioned"] == ["אספרגוס"]
    assert "in Hebrew." in seen["system"]

    # A recipe the message names still shows up when the typed ingredients miss it.
    ranked = souschef.score_recipes(["chicken"], mentions=["eggplant"], seed=1)
    assert {r["id"] for r in ranked} == {ids["chicken"], ids["eggplant"]}
    assert ranked[0]["id"] == ids["eggplant"]


def test_suggest_drops_ids_outside_candidates(kitchen, monkeypatch):
    from kitchen import souschef

    ids = _library_for_souschef()

    def fake_ask(system, payload, model):
        assert {c["id"] for c in payload["candidates"]} <= set(ids.values())
        return souschef.SousChefSuggestions(reply="Try these", picks=[
            souschef.SousChefPick(recipe_id="made-up", why="?", substitutions=[]),
            souschef.SousChefPick(recipe_id=ids["chicken"], why="You have it all", substitutions=[]),
            souschef.SousChefPick(recipe_id=ids["chicken"], why="again", substitutions=[]),
        ])

    monkeypatch.setattr(souschef, "_ask", fake_ask)
    result = souschef.suggest(username="dana", on_hand=["chicken", "lemon", "garlic"])
    assert result["ai"] is True
    assert [p["recipe"]["id"] for p in result["picks"]] == [ids["chicken"]]


def test_suggest_without_provider_falls_back(kitchen, monkeypatch):
    from kitchen import souschef

    _library_for_souschef()

    def unavailable(*_a, **_k):
        raise souschef.SousChefUnavailable("No AI provider is configured")

    monkeypatch.setattr(souschef, "_ask", unavailable)
    result = souschef.suggest(username="dana", on_hand=["garlic"])
    assert result["ai"] is False and result["error"]
    assert result["picks"]


def test_plan_week_only_fills_open_slots(kitchen, monkeypatch):
    from kitchen import mealplan, souschef

    ids = _library_for_souschef()
    start = date.today()
    end = start + timedelta(days=1)
    mealplan.add_entry(plan_date=start.isoformat(), slot="dinner", recipe_id=ids["pasta"])

    def fake_ask(system, payload, model):
        return souschef.WeekPlan(summary="ok", assignments=[
            souschef.PlanAssignment(date=start.isoformat(), slot="dinner", recipe_id=ids["chicken"], why="taken"),
            souschef.PlanAssignment(date=end.isoformat(), slot="dinner", recipe_id=ids["chicken"], why="ok"),
            souschef.PlanAssignment(date=end.isoformat(), slot="dinner", recipe_id=ids["pasta"], why="dupe"),
            souschef.PlanAssignment(date=end.isoformat(), slot="lunch", recipe_id="nope", why="bad"),
        ])

    monkeypatch.setattr(souschef, "_ask", fake_ask)
    plan = souschef.plan_week(username="dana", start=start.isoformat(), end=end.isoformat(), slots=["dinner"])
    assert [(a["date"], a["recipe_id"]) for a in plan["assignments"]] == [(end.isoformat(), ids["chicken"])]
    assert souschef.apply_plan(plan["assignments"]) == 1


# ===== Importers =====

def test_text_duration():
    from kitchen.importers import text_duration

    assert text_duration("PT20M") == "PT20M"
    assert text_duration(45) == "PT45M"
    assert text_duration(90) == "PT1H30M"
    assert text_duration("1 hour 15 minutes") == "PT1H15M"
    assert text_duration("20 דקות") == "PT20M"
    assert text_duration("") == "" and text_duration("soon") == ""


def test_mealie_and_tandoor_conversion(kitchen):
    from kitchen.importers import mealie_to_schema, tandoor_to_schema
    from kitchen.recipes import get_recipe, save_from_schema

    mealie = mealie_to_schema({
        "name": "Shakshuka", "recipeServings": 2, "totalTime": "30 minutes", "orgURL": "https://x.test/s",
        "tags": [{"name": "Breakfast"}],
        "recipeIngredient": [
            {"quantity": 4, "unit": None, "food": {"name": "eggs"}, "note": "", "originalText": "4 eggs"},
            {"quantity": 1, "unit": {"name": "can"}, "food": {"name": "tomatoes"}, "note": "crushed"},
        ],
        "recipeInstructions": [{"text": "Simmer the sauce."}, {"text": "Crack in the eggs."}],
        "nutrition": {"calories": "300", "proteinContent": None},
    })
    assert mealie["totalTime"] == "PT30M"
    assert mealie["recipeIngredients"][1]["raw"] == "1 can tomatoes crushed"
    rid = save_from_schema(mealie, source_kind="import")
    assert get_recipe(rid)["tags"] == ["Breakfast"]

    tandoor = tandoor_to_schema({
        "name": "Hummus", "servings": 6, "working_time": 15, "waiting_time": 60,
        "keywords": [{"name": "Dip"}],
        "steps": [{"name": "", "instruction": "Blend everything.", "ingredients": [
            {"is_header": True, "note": "Base"},
            {"amount": 400, "unit": {"name": "g"}, "food": {"name": "chickpeas"}, "note": "cooked"},
            {"amount": 0, "no_amount": True, "unit": None, "food": {"name": "salt"}, "note": "to taste"},
        ]}],
        "nutrition": {"calories": 210, "proteins": 8},
    })
    assert tandoor["totalTime"] == "PT1H15M"
    assert tandoor["recipeYield"] == "6 servings"
    assert len(tandoor["recipeIngredient"]) == 2
    assert [i["section"] for i in tandoor["recipeIngredients"]] == ["Base", "Base"]
    assert tandoor["nutrition"]["proteinContent"] == "8"


def test_tandoor_header_rows_reset_per_step(kitchen):
    from kitchen.importers import tandoor_to_schema

    schema = tandoor_to_schema({
        "name": "Skewers",
        "steps": [
            {"name": "", "instruction": "Mix.", "ingredients": [
                {"amount": 1, "food": {"name": "salt"}},
                {"is_header": True, "note": "Sauce", "food": None},
                {"amount": 1, "food": {"name": "onion"}},
                {"is_header": True, "note": "", "food": {"name": "Marinade"}},
                {"amount": 1, "food": {"name": "onion"}},
            ]},
            {"name": "Glaze", "instruction": "Brush.", "ingredients": [
                {"amount": 1, "unit": {"name": "tbsp"}, "food": {"name": "honey"}},
            ]},
            {"name": "", "instruction": "Serve.", "ingredients": [
                {"amount": 1, "food": {"name": "lemon"}},
            ]},
        ],
    })
    # Header rows reset per step. Named and unnamed steps are mixed, so "Glaze" is
    # not used as a block (test_tandoor_step_names_need_two_named_ingredient_steps).
    assert [(i["section"], i["food"]) for i in schema["recipeIngredients"]] == [
        ("", "salt"), ("", "honey"), ("", "lemon"), ("Sauce", "onion"), ("Marinade", "onion"),
    ]


def test_tandoor_single_step_name_is_not_a_section(kitchen):
    from kitchen.importers import tandoor_to_schema

    schema = tandoor_to_schema({
        "name": "Hummus",
        "steps": [{"name": "Instructions", "instruction": "Blend.", "ingredients": [
            {"amount": 400, "unit": {"name": "g"}, "food": {"name": "chickpeas"}},
            {"amount": 1, "food": {"name": "lemon"}},
        ]}],
    })
    assert [i["section"] for i in schema["recipeIngredients"]] == ["", ""]


def test_tandoor_export_round_trips_sections(kitchen):
    from kitchen.importers import tandoor_to_schema
    from tandoor import Tandoor

    payload = Tandoor.__new__(Tandoor)._to_tandoor_payload({
        "name": "Skewers",
        "recipeIngredients": [
            {"food": "onion", "quantity": "1", "unit": "", "notes": "", "raw": "1 onion", "section": "Sauce"},
            {"food": "onion", "quantity": "1", "unit": "", "notes": "", "raw": "1 onion", "section": "Marinade"},
        ],
        "recipeInstructions": [{"text": "Grill."}],
    })
    schema = tandoor_to_schema(payload)
    assert [(i["section"], i["food"]) for i in schema["recipeIngredients"]] == [
        ("Sauce", "onion"), ("Marinade", "onion"),
    ]


def test_mealie_titles_carry_forward_as_sections(kitchen):
    from kitchen.importers import mealie_to_schema

    schema = mealie_to_schema({
        "name": "Skewers",
        "recipeIngredient": [
            {"quantity": 1, "food": {"name": "salt"}, "title": None},
            {"quantity": 1, "food": {"name": "onion"}, "title": "Sauce"},
            {"quantity": 2, "food": {"name": "tomato"}, "title": ""},
            {"quantity": 1, "food": {"name": "onion"}, "title": "Marinade"},
        ],
    })
    assert [(i["section"], i["food"]) for i in schema["recipeIngredients"]] == [
        ("", "salt"), ("Sauce", "onion"), ("Sauce", "tomato"), ("Marinade", "onion"),
    ]


def test_mealie_disable_amount_rows_keep_headings(kitchen):
    from kitchen.importers import mealie_to_schema
    from kitchen.recipes import normalize_ingredients

    schema = mealie_to_schema({
        "name": "Skewers",
        "recipeIngredient": [
            {"disableAmount": True, "note": "1 onion", "title": "Sauce"},
            {"disableAmount": True, "note": "2 tomatoes"},
            {"disableAmount": True, "note": "1 onion", "title": "Marinade"},
        ],
    })
    # The rows carry their section, so no "Title:" line has to be guessed back.
    assert schema["recipeIngredient"] == ["1 onion", "2 tomatoes", "1 onion"]
    assert [(i["section"], i["raw"]) for i in schema["recipeIngredients"]] == [
        ("Sauce", "1 onion"), ("Sauce", "2 tomatoes"), ("Marinade", "1 onion"),
    ]
    rows = normalize_ingredients(schema)
    assert [(i["section"], i["raw"], i["food"]) for i in rows] == [
        ("Sauce", "1 onion", "onion"), ("Sauce", "2 tomatoes", "tomatoes"), ("Marinade", "1 onion", "onion"),
    ]


def test_mealie_titles_that_look_like_amounts_stay_titles(kitchen):
    from kitchen.importers import mealie_to_schema
    from kitchen.recipes import normalize_ingredients

    schema = mealie_to_schema({
        "name": "Cake",
        "recipeIngredient": [
            {"disableAmount": True, "note": "flour", "title": "1. Dough"},
            {"disableAmount": True, "note": "sugar", "title": "2 eggs glaze"},
        ],
    })
    assert [(i["section"], i["raw"]) for i in normalize_ingredients(schema)] == [
        ("1. Dough", "flour"), ("2 eggs glaze", "sugar"),
    ]


def test_mealie_rows_without_titles_stay_plain_lines(kitchen):
    from kitchen.importers import mealie_to_schema

    schema = mealie_to_schema({
        "name": "Soup",
        "recipeIngredient": [{"disableAmount": True, "note": "1 onion"}, {"disableAmount": True, "note": "salt"}],
    })
    assert schema["recipeIngredient"] == ["1 onion", "salt"]
    assert "recipeIngredients" not in schema


def test_tandoor_fallback_header_titles_that_look_like_amounts(kitchen):
    from kitchen.importers import tandoor_to_schema
    from kitchen.recipes import normalize_ingredients

    schema = tandoor_to_schema({
        "name": "Bread",
        "steps": [
            {"instruction": "Mix.", "ingredients": [
                {"is_header": True, "note": "1. Sauce"},
                {"amount": 1, "food": {"name": "flour"}},
                {"amount": 0, "no_amount": True, "food": None, "note": "water"},
            ]},
            {"instruction": "Glaze.", "ingredients": [
                {"is_header": True, "note": "½ batch"},
                {"amount": 2, "food": {"name": "eggs"}},
            ]},
        ],
    })
    assert schema["recipeIngredient"] == ["1 flour", "water", "2 eggs"]
    assert [(i["section"], i["raw"]) for i in normalize_ingredients(schema)] == [
        ("1. Sauce", "1 flour"), ("1. Sauce", "water"), ("½ batch", "2 eggs"),
    ]


@pytest.mark.parametrize("line", ["2-3 cups flour:", "1-2 tbsp oil:", "1-1/2 cups flour:", "2\u20133 cups flour:", "\u00bd cup sugar:"])
def test_number_led_colon_lines_are_ingredients(kitchen, line):
    from kitchen.recipes import normalize_ingredients

    rows = normalize_ingredients({"recipeIngredient": [line, "1 tsp salt"]})
    assert [(i["section"], i["raw"]) for i in rows] == [("", line), ("", "1 tsp salt")]


def test_word_colon_line_still_heads_imported_rows(kitchen):
    from kitchen.recipes import normalize_ingredients

    rows = normalize_ingredients({"recipeIngredient": ["For the sauce:", "1 onion", "להגשה:", "פטרוזיליה"]})
    assert [(i["section"], i["raw"]) for i in rows] == [("For the sauce", "1 onion"), ("להגשה", "פטרוזיליה")]


def test_mealie_structured_lines_have_no_heading_lines(kitchen):
    from kitchen.importers import mealie_to_schema

    schema = mealie_to_schema({
        "name": "Skewers",
        "recipeIngredient": [{"quantity": 1, "food": {"name": "onion"}, "title": "Sauce"}],
    })
    assert schema["recipeIngredient"] == ["1 onion"]


def test_pipeline_recipe_keeps_ingredient_sections(kitchen):
    from kitchen.library import save_pipeline_recipe
    from kitchen.recipes import get_recipe

    schema = _schema(url="https://example.com/skewers")
    schema["recipeIngredients"] = [
        {"food": "onion", "quantity": "1", "unit": "", "notes": "", "raw": "1 onion", "section": "Sauce"},
        {"food": "onion", "quantity": "1", "unit": "", "notes": "", "raw": "1 onion", "section": "Marinade"},
    ]
    rid = save_pipeline_recipe(schema, None)
    assert [(i["section"], i["food"]) for i in get_recipe(rid)["ingredients"]] == [
        ("Sauce", "onion"), ("Marinade", "onion"),
    ]


def test_ingredient_lines_ending_with_colon_start_a_section(kitchen):
    from kitchen.recipes import normalize_ingredients

    rows = normalize_ingredients({"recipeIngredient": ["1 tsp salt", "Sauce:", "1 onion", "Marinade :", "1 onion"]})
    assert [(r["section"], r["food"]) for r in rows] == [
        ("", "salt"), ("Sauce", "onion"), ("Marinade", "onion"),
    ]


def test_document_import_groups_sections(kitchen):
    from kitchen.importers import _extraction_to_schema

    def ing(food, section):
        return {"food": food, "quantity": "1", "unit": "", "notes": "", "raw": f"1 {food}", "section": section}

    schema = _extraction_to_schema(json.dumps({
        "is_recipe": True, "rejection_reason": "", "name": "Skewers", "description": "",
        "datePublished": "", "recipeYield": "", "recipeInstructions": [{"text": "Grill."}],
        "recipeIngredients": [ing("tomato", "Sauce"), ing("chicken", "Marinade"), ing("garlic", "Sauce")],
    }))
    assert [(i["section"], i["food"]) for i in schema["recipeIngredients"]] == [
        ("Sauce", "tomato"), ("Sauce", "garlic"), ("Marinade", "chicken"),
    ]


def _paprika_entry(name, photo=None):
    data = {"name": name, "ingredients": "2 cups flour\n1 tsp salt", "directions": "Mix.\nBake 20 min.",
            "servings": "4", "categories": ["Baking"], "source_url": ""}
    if photo:
        data["photo_data"] = base64.b64encode(photo).decode()
    return gzip.compress(json.dumps(data).encode())


def test_paprika_archive(kitchen):
    from kitchen.importers import ImportFailed, read_paprika

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("Bread.paprikarecipe", _paprika_entry("Bread"))
        zf.writestr("Cake.paprikarecipe", _paprika_entry("Cake"))
        zf.writestr("junk.txt", b"not gzip")
    recipes = list(read_paprika(buf.getvalue()))
    assert [s["name"] for s, _ in recipes] == ["Bread", "Cake"]
    assert recipes[0][0]["recipeCategory"] == ["Baking"]

    single = list(read_paprika(_paprika_entry("Solo")))
    assert single[0][0]["name"] == "Solo"
    with pytest.raises(ImportFailed):
        list(read_paprika(b"definitely not an archive"))


def test_paprika_zip_bomb_is_capped(kitchen, monkeypatch):
    from kitchen import importers

    monkeypatch.setattr(importers, "MAX_ENTRY_BYTES", 1024)
    bomb = gzip.compress(json.dumps({"name": "x", "ingredients": "a" * 100_000}).encode())
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("bomb.paprikarecipe", bomb)
    assert list(importers.read_paprika(buf.getvalue())) == []


def test_schema_json_discovery():
    from kitchen.importers import clean_schema, find_schema_recipes

    doc = {"@graph": [{"@type": "WebPage"}, {"@type": ["Recipe"], "name": "Soup", "image": "x.jpg",
                                             "recipeIngredient": ["1 l water"], "totalTime": "1 hour"}]}
    found = find_schema_recipes(doc)
    assert len(found) == 1
    cleaned = clean_schema(found[0])
    assert "image" not in cleaned and cleaned["totalTime"] == "PT1H"


def test_remote_images_stay_on_configured_host():
    from kitchen.importers import _same_host

    assert _same_host("http://mealie.lan:9000/api/media/x.webp", "http://mealie.lan:9000")
    assert not _same_host("http://evil.test/x.webp", "http://mealie.lan:9000")
    assert not _same_host("file:///etc/passwd", "http://mealie.lan:9000")


def test_section_grouping_ignores_case():
    from recipe_schema import group_ingredients_by_section

    rows = group_ingredients_by_section([
        {"food": "onion", "section": "Sauce"},
        {"food": "salt", "section": ""},
        {"food": "garlic", "section": "sauce"},
    ])
    assert [(r["section"], r["food"]) for r in rows] == [("", "salt"), ("Sauce", "onion"), ("Sauce", "garlic")]


# ===== Step sections ("Prepare the sauce", "Marinate") =====

def _sectioned_steps():
    return [
        {"@type": "HowToStep", "text": "Heat the oven."},
        {"@type": "HowToStep", "text": "Chop the onion.", "section": "Sauce"},
        {"@type": "HowToStep", "text": "Simmer 10 minutes.", "section": "Sauce"},
        {"@type": "HowToStep", "text": "Layer and bake.", "section": "Assemble"},
    ]


def _step_runs(steps):
    return [(s.get("section", ""), s["text"]) for s in steps]


def test_normalize_steps_reads_flat_sections(kitchen):
    from kitchen.recipes import normalize_steps

    rows = normalize_steps({"recipeInstructions": _sectioned_steps()})
    assert [(r["section"], r["text"]) for r in rows] == [
        ("", "Heat the oven."), ("Sauce", "Chop the onion."), ("Sauce", "Simmer 10 minutes."),
        ("Assemble", "Layer and bake."),
    ]


def test_tandoor_export_round_trips_step_sections(kitchen):
    from kitchen.importers import tandoor_to_schema
    from tandoor import Tandoor

    payload = Tandoor.__new__(Tandoor)._to_tandoor_payload({
        "name": "Lasagna",
        "recipeIngredients": [
            {"food": "ricotta", "quantity": "250", "unit": "g", "notes": "", "raw": "250 g ricotta"},
            {"food": "onion", "quantity": "1", "unit": "", "notes": "", "raw": "1 onion", "section": "Sauce"},
        ],
        "recipeInstructions": _sectioned_steps(),
    })
    schema = tandoor_to_schema(payload)
    assert _step_runs(schema["recipeInstructions"]) == _step_runs(_sectioned_steps())
    assert [(i["section"], i["food"]) for i in schema["recipeIngredients"]] == [("", "ricotta"), ("Sauce", "onion")]


def _tandoor_step(name, instruction, **extra):
    # Tandoor's Step.show_as_header defaults to true: it only shows the name as a title.
    return {"name": name, "instruction": instruction, "show_as_header": True, "ingredients": [], "time": 0, **extra}


def test_tandoor_import_heading_steps(kitchen):
    from kitchen.importers import tandoor_to_schema

    schema = tandoor_to_schema({
        "name": "Bowl",
        "steps": [
            _tandoor_step("Rice", ""),
            _tandoor_step("", "Rinse the rice.", ingredients=[{"amount": 1, "food": {"name": "rice"}}]),
            _tandoor_step("Topping", "Fry the egg."),
            _tandoor_step("Serve", "Top the rice.", show_as_header=False),
            _tandoor_step("Notes", ""),
            _tandoor_step("", "Eat warm."),
        ],
    })
    assert _step_runs(schema["recipeInstructions"]) == [
        ("Rice", "Rinse the rice."),
        ("Rice", "Topping: Fry the egg."),
        ("Rice", "Serve: Top the rice."),
        ("Notes", "Eat warm."),
    ]


def test_tandoor_default_show_as_header_steps_import_as_before(kitchen):
    from kitchen.importers import tandoor_to_schema

    single = tandoor_to_schema({"name": "Cake", "steps": [_tandoor_step("Instructions", "Mix and bake.")]})
    assert single["recipeInstructions"] == [{"@type": "HowToStep", "text": "Instructions: Mix and bake."}]

    named = tandoor_to_schema({"name": "Pizza", "steps": [
        _tandoor_step("Dough", "Knead the dough."),
        _tandoor_step("", "Let it rise."),
        _tandoor_step("Sauce", "Simmer the tomatoes."),
        _tandoor_step("", "Spread and bake."),
    ]})
    assert named["recipeInstructions"] == [
        {"@type": "HowToStep", "text": "Dough: Knead the dough."},
        {"@type": "HowToStep", "text": "Let it rise."},
        {"@type": "HowToStep", "text": "Sauce: Simmer the tomatoes."},
        {"@type": "HowToStep", "text": "Spread and bake."},
    ]


def test_tandoor_steps_with_a_sub_recipe_file_or_time_are_not_headings(kitchen):
    from kitchen.importers import tandoor_to_schema

    schema = tandoor_to_schema({"name": "Bowl", "steps": [
        _tandoor_step("Pickles", "", step_recipe=12),
        _tandoor_step("Rest", "", time=30),
        _tandoor_step("Photo", "", file={"id": 1}),
        _tandoor_step("Base", "", step_recipe_data={"name": "Stock"}),
        _tandoor_step("", "Cook the rice."),
        _tandoor_step("", "Serve."),
    ]})
    assert schema["recipeInstructions"] == [
        {"@type": "HowToStep", "text": "Cook the rice."},
        {"@type": "HowToStep", "text": "Serve."},
    ]


def test_tandoor_heading_that_covers_every_step_is_no_section(kitchen):
    from kitchen.importers import tandoor_to_schema

    schema = tandoor_to_schema({"name": "Cake", "steps": [
        _tandoor_step("Instructions", ""), _tandoor_step("", "Mix."), _tandoor_step("", "Bake."),
    ]})
    assert schema["recipeInstructions"] == [{"@type": "HowToStep", "text": "Mix."}, {"@type": "HowToStep", "text": "Bake."}]


def test_unsectioned_step_after_a_run_reimports_inside_it(kitchen):
    """Accepted (plan §8.5): Tandoor and Mealie can't mark the end of a section."""
    from kitchen.importers import mealie_to_schema, tandoor_to_schema
    from mealie import Mealie
    from tandoor import Tandoor

    steps = [
        {"@type": "HowToStep", "text": "Heat the oven."},
        {"@type": "HowToStep", "text": "Chop.", "section": "Sauce"},
        {"@type": "HowToStep", "text": "Serve."},
    ]
    expected = [("", "Heat the oven."), ("Sauce", "Chop."), ("Sauce", "Serve.")]
    tandoor = Tandoor.__new__(Tandoor)._to_tandoor_payload({"name": "Dish", "recipeInstructions": steps})
    assert _step_runs(tandoor_to_schema(tandoor)["recipeInstructions"]) == expected
    mealie = Mealie.__new__(Mealie)._build_update_payload(
        {"name": "Dish", "recipeIngredients": [], "recipeInstructions": steps}, {}, {}, {},
    )
    imported = mealie_to_schema({"name": "Dish", "recipeInstructions": mealie["recipeInstructions"]})
    assert _step_runs(imported["recipeInstructions"]) == expected


def test_import_preview_counts_steps_inside_sections(kitchen):
    from kitchen.import_api import _preview
    from kitchen.recipes import recipe_to_schema, save_from_schema

    schema = _schema()
    schema["recipeInstructions"] = _sectioned_steps()
    exported = recipe_to_schema(save_from_schema(schema))
    assert any(s.get("@type") == "HowToSection" for s in exported["recipeInstructions"])
    assert _preview(0, exported)["steps"] == len(_sectioned_steps())
    assert _preview(0, _schema())["steps"] == 2


def test_tandoor_named_step_with_ingredients_and_no_text_is_not_a_heading(kitchen):
    from kitchen.importers import tandoor_to_schema

    schema = tandoor_to_schema({
        "name": "Bowl",
        "steps": [
            {"name": "Ingredients", "instruction": "", "ingredients": [{"amount": 1, "food": {"name": "rice"}}]},
            {"name": "", "instruction": "Cook the rice.", "ingredients": []},
        ],
    })
    assert schema["recipeInstructions"] == [{"@type": "HowToStep", "text": "Cook the rice."}]


def test_tandoor_steps_without_headers_are_unchanged(kitchen):
    from kitchen.importers import tandoor_to_schema

    schema = tandoor_to_schema({
        "name": "Bowl",
        "steps": [
            {"name": "Water", "instruction": "Bring to a boil.", "ingredients": []},
            {"name": "", "instruction": "Add rice.", "ingredients": []},
        ],
    })
    assert schema["recipeInstructions"] == [
        {"@type": "HowToStep", "text": "Water: Bring to a boil."},
        {"@type": "HowToStep", "text": "Add rice."},
    ]


def test_mealie_export_round_trips_step_sections(kitchen):
    from kitchen.importers import mealie_to_schema
    from mealie import Mealie

    payload = Mealie.__new__(Mealie)._build_update_payload(
        {"name": "Lasagna", "recipeIngredients": [], "recipeInstructions": _sectioned_steps()}, {}, {}, {},
    )
    schema = mealie_to_schema({"name": "Lasagna", "recipeInstructions": payload["recipeInstructions"]})
    assert _step_runs(schema["recipeInstructions"]) == _step_runs(_sectioned_steps())


def test_mealie_steps_without_titles_are_unchanged(kitchen):
    from kitchen.importers import mealie_to_schema

    schema = mealie_to_schema({"name": "Soup", "recipeInstructions": [
        {"title": "", "text": "Chop."}, {"title": None, "text": "Boil."}, "Serve.",
    ]})
    assert schema["recipeInstructions"] == [
        {"@type": "HowToStep", "text": "Chop."},
        {"@type": "HowToStep", "text": "Boil."},
        {"@type": "HowToStep", "text": "Serve."},
    ]


def test_export_without_step_sections_is_plain_how_to_steps(kitchen):
    from kitchen.recipes import recipe_to_schema, save_from_schema

    rid = save_from_schema(_schema())
    assert recipe_to_schema(rid)["recipeInstructions"] == [
        {"@type": "HowToStep", "text": "Boil the pasta for 10 minutes."},
        {"@type": "HowToStep", "text": "Fry the garlic in olive oil, add the tomatoes and simmer 15 minutes."},
    ]


def test_export_groups_step_sections_and_reimport_keeps_them(kitchen):
    from kitchen.recipes import get_recipe, recipe_to_schema, save_from_schema

    schema = _schema()
    schema["recipeInstructions"] = _sectioned_steps()
    rid = save_from_schema(schema)
    exported = recipe_to_schema(rid)
    assert exported["recipeInstructions"] == [
        {"@type": "HowToStep", "text": "Heat the oven."},
        {"@type": "HowToSection", "name": "Sauce", "itemListElement": [
            {"@type": "HowToStep", "text": "Chop the onion."},
            {"@type": "HowToStep", "text": "Simmer 10 minutes."},
        ]},
        {"@type": "HowToSection", "name": "Assemble", "itemListElement": [
            {"@type": "HowToStep", "text": "Layer and bake."},
        ]},
    ]
    again = get_recipe(save_from_schema(json.loads(json.dumps(exported))))
    assert [(s["section"], s["text"]) for s in again["steps"]] == _step_runs(_sectioned_steps())


def test_manual_schema_keeps_step_sections():
    from kitchen.recipes_api import manual_schema

    schema = manual_schema({"name": "x", "steps": ["Heat.", {"text": "Chop.", "section": "Sauce"}]})
    assert schema["recipeInstructions"] == [
        {"@type": "HowToStep", "text": "Heat."},
        {"@type": "HowToStep", "text": "Chop.", "section": "Sauce"},
    ]


def test_document_import_keeps_step_sections(kitchen):
    from kitchen.importers import _extraction_to_schema

    schema = _extraction_to_schema(json.dumps({
        "is_recipe": True, "rejection_reason": "", "name": "Skewers", "description": "",
        "datePublished": "", "recipeYield": "",
        "recipeInstructions": [
            {"text": "Mix the marinade.", "section": "Marinade"},
            {"text": "Grill.", "section": ""},
            {"text": "Serve."},
        ],
        "recipeIngredients": [],
    }))
    assert schema["recipeInstructions"] == [
        {"@type": "HowToStep", "text": "Mix the marinade.", "section": "Marinade"},
        {"@type": "HowToStep", "text": "Grill."},
        {"@type": "HowToStep", "text": "Serve."},
    ]


def test_editor_update_keeps_ingredient_and_step_sections(kitchen):
    from kitchen.recipes import get_recipe, save_from_schema, update_recipe

    rid = save_from_schema(_schema())
    # What the kitchen editor sends once the text has "## Heading" lines.
    update_recipe(rid, {
        "ingredients": [
            {"raw": "1 tsp salt", "section": ""},
            {"raw": "1 onion", "section": "Sauce"},
            {"raw": "1 tbsp chili flakes (optional)", "section": "Sauce"},
        ],
        "steps": [
            {"text": "Heat the oven.", "section": ""},
            {"text": "Chop the onion.", "section": "Sauce"},
        ],
    })
    recipe = get_recipe(rid)
    assert [(i["section"], i["food"], i["quantity"]) for i in recipe["ingredients"]] == [
        ("", "salt", "1"), ("Sauce", "onion", "1"), ("Sauce", "chili flakes", "1"),
    ]
    assert recipe["ingredients"][2]["optional"]
    assert [(s["section"], s["text"]) for s in recipe["steps"]] == [("", "Heat the oven."), ("Sauce", "Chop the onion.")]


def test_editor_update_with_plain_lines_is_unchanged(kitchen):
    from kitchen.recipes import get_recipe, save_from_schema, update_recipe

    rid = save_from_schema(_schema())
    before = get_recipe(rid)
    update_recipe(rid, {
        "ingredients": [i["raw"] for i in before["ingredients"]],
        "steps": [s["text"] for s in before["steps"]],
    })
    after = get_recipe(rid)
    strip = ("id", "updated_at")
    assert [{k: v for k, v in i.items() if k not in strip} for i in after["ingredients"]] == \
        [{k: v for k, v in i.items() if k not in strip} for i in before["ingredients"]]
    assert after["steps"] == before["steps"]


def test_normalize_steps_keeps_text_of_step_with_child_items(kitchen):
    from kitchen.recipes import normalize_steps

    steps = normalize_steps({"recipeInstructions": [
        {"@type": "HowToStep", "text": "Knead the dough.",
         "itemListElement": [{"@type": "HowToTip", "text": "Use floured hands."}]},
        {"@type": "HowToSection", "name": "Sauce", "itemListElement": [{"@type": "HowToStep", "text": "Simmer."}]},
        {"itemListElement": [{"text": "Serve."}]},
    ]})
    assert [(s["section"], s["text"]) for s in steps] == [
        ("", "Knead the dough."), ("Sauce", "Simmer."), ("", "Serve."),
    ]


def test_colon_line_is_a_heading_only_before_rows_and_without_amount(kitchen):
    from kitchen.recipes import normalize_ingredients

    def rows(lines):
        return [(i["section"], i["raw"]) for i in normalize_ingredients({"recipeIngredient": lines})]

    # Recipes without sections keep their "X:" lines as ingredients, as before #75.
    assert rows(["Water:"]) == [("", "Water:")]
    assert rows(["400 g pasta", "Salt:"]) == [("", "400 g pasta"), ("", "Salt:")]
    assert rows(["1 egg", "Garnish:"]) == [("", "1 egg"), ("", "Garnish:")]
    assert rows(["2 cups flour:", "1 tsp salt"]) == [("", "2 cups flour:"), ("", "1 tsp salt")]
    # Two headings in a row: the first heads nothing, so it stays an ingredient.
    assert rows(["Sauce:", "Dough:", "1 cup flour"]) == [("", "Sauce:"), ("Dough", "1 cup flour")]
    # Real headings still work, in any language.
    assert rows(["For the sauce:", "1 onion", "להכנת הרוטב:", "2 עגבניות"]) == [
        ("For the sauce", "1 onion"), ("להכנת הרוטב", "2 עגבניות"),
    ]


def test_tandoor_rows_without_food_keep_ingredient_headings(kitchen):
    from kitchen.importers import tandoor_to_schema
    from kitchen.recipes import normalize_ingredients

    schema = tandoor_to_schema({
        "name": "Pizza",
        "steps": [{"name": "", "instruction": "Make it.", "ingredients": [
            {"is_header": True, "note": "Sauce"},
            {"amount": 2, "food": {"name": "tomato"}},
            {"amount": 0, "no_amount": True, "food": None, "note": "salt to taste"},
            {"is_header": True, "note": "Dough"},
            {"amount": 500, "unit": {"name": "g"}, "food": {"name": "flour"}},
        ]}],
    })
    assert schema["recipeIngredient"] == ["2 tomato", "salt to taste", "500 g flour"]
    assert [(i["section"], i["raw"]) for i in normalize_ingredients(schema)] == [
        ("Sauce", "2 tomato"), ("Sauce", "salt to taste"), ("Dough", "500 g flour"),
    ]


def test_tandoor_step_names_need_two_named_ingredient_steps(kitchen):
    from kitchen.importers import tandoor_to_schema

    def sections(steps):
        schema = tandoor_to_schema({"name": "X", "steps": steps})
        return [(i["section"], i["food"]) for i in schema["recipeIngredients"]]

    same = [
        {"name": "Pasta", "instruction": "Boil.", "ingredients": [{"amount": 1, "food": {"name": "pasta"}}]},
        {"name": "pasta", "instruction": "Serve.", "ingredients": [{"amount": 1, "food": {"name": "cheese"}}]},
    ]
    assert sections(same) == [("", "pasta"), ("", "cheese")]
    mixed = [
        {"name": "Sauce", "instruction": "Simmer.", "ingredients": [{"amount": 1, "food": {"name": "tomato"}}]},
        {"name": "", "instruction": "Boil.", "ingredients": [{"amount": 1, "food": {"name": "pasta"}}]},
    ]
    assert sections(mixed) == [("", "tomato"), ("", "pasta")]
    named = [
        {"name": "Sauce", "instruction": "Simmer.", "ingredients": [{"amount": 1, "food": {"name": "tomato"}}]},
        {"name": "Dough", "instruction": "Knead.", "ingredients": [{"amount": 1, "food": {"name": "flour"}}]},
    ]
    assert sections(named) == [("Sauce", "tomato"), ("Dough", "flour")]


def test_mealie_single_step_title_is_not_a_section(kitchen):
    from kitchen.importers import mealie_to_schema

    schema = mealie_to_schema({
        "name": "Soup",
        "recipeIngredient": [{"quantity": 1, "food": {"name": "onion"}}],
        "recipeInstructions": [{"title": "Instructions", "text": "Chop."}, {"title": "", "text": "Simmer."}],
    })
    assert schema["recipeInstructions"] == [
        {"@type": "HowToStep", "text": "Chop."}, {"@type": "HowToStep", "text": "Simmer."},
    ]


def test_tandoor_fallback_heading_does_not_run_into_unsectioned_rows(kitchen):
    from kitchen.importers import tandoor_to_schema
    from kitchen.recipes import normalize_ingredients

    schema = tandoor_to_schema({
        "name": "Pizza",
        "steps": [
            {"name": "", "instruction": "Knead.", "ingredients": [
                {"is_header": True, "note": "Dough"},
                {"amount": 1, "unit": {"name": "g"}, "food": {"name": "flour"}},
            ]},
            {"name": "", "instruction": "Top.", "ingredients": [
                {"amount": 1, "unit": {"name": "g"}, "food": {"name": "tomato"}},
                {"amount": 0, "no_amount": True, "food": None, "note": "salt to taste"},
            ]},
        ],
    })
    assert schema["recipeIngredient"] == ["1 g tomato", "salt to taste", "1 g flour"]
    assert [(i["section"], i["raw"]) for i in normalize_ingredients(schema)] == [
        ("", "1 g tomato"), ("", "salt to taste"), ("Dough", "1 g flour"),
    ]


def test_editor_rows_ending_in_colon_save_as_typed(kitchen):
    from kitchen.recipes import get_recipe, save_from_schema, update_recipe
    from kitchen.recipes_api import manual_schema

    # The editor sends ":" lines as explicit rows, so the server keeps them as typed.
    rows = [{"raw": "For the sauce:", "section": ""}, {"raw": "1 onion", "section": ""}]
    rid = save_from_schema(manual_schema({"name": "Soup", "ingredients": rows, "steps": ["Cook."]}), source_kind="manual")
    assert [(i["section"], i["raw"]) for i in get_recipe(rid)["ingredients"]] == [("", "For the sauce:"), ("", "1 onion")]
    update_recipe(rid, {"name": "Soup 2", "ingredients": rows})
    assert [(i["section"], i["raw"]) for i in get_recipe(rid)["ingredients"]] == [("", "For the sauce:"), ("", "1 onion")]


def test_nutrition_share_and_display_filters(kitchen):
    from kitchen import mealplan
    from kitchen.recipes import list_recipes, nutrition_share, save_from_schema

    assert nutrition_share("manual", None, 0, 0) is None
    assert nutrition_share("auto", 0.6, 1, 4) == 0.6
    assert nutrition_share("auto", None, 1, 4) == 0.25
    assert nutrition_share("auto", None, 0, 0) == 0.0

    low = save_from_schema(_schema(name="Low coverage"))
    ok = save_from_schema(_schema(name="Good coverage"))
    hand = save_from_schema(_schema(name="By hand"))
    with db.connect() as conn:
        for rid, source, cov, matched in ((low, "auto", None, 1), (ok, "auto", 0.9, 4), (hand, "manual", None, 0)):
            conn.execute("DELETE FROM recipe_nutrition WHERE recipe_id = ?", (rid,))
            conn.execute(
                "INSERT INTO recipe_nutrition(recipe_id, per_serving, total, matched, usable, servings, source,"
                " breakdown, coverage) VALUES (?, '{\"calories\": 7}', '{\"calories\": 28}', ?, 4, 4, ?, '[]', ?)",
                (rid, matched, source, cov),
            )
        conn.execute("UPDATE recipes SET servings = 4 WHERE id IN (?, ?, ?)", (low, ok, hand))
        conn.commit()
    items = {r["id"]: r for r in list_recipes()["items"]}
    assert items[low]["nutrition_coverage"] == 0.25
    assert items[ok]["nutrition_coverage"] == 0.9
    assert items[hand]["nutrition_coverage"] is None

    today = date.today().isoformat()
    for rid in (low, ok, hand):
        mealplan.add_entry(plan_date=today, slot="dinner", recipe_id=rid, servings=2)
    per = {e["recipe_id"]: e["per_serving"] for e in mealplan.list_entries(today, today)}
    assert per[low] is None
    assert per[ok] == {"calories": 7}
    assert per[hand] == {"calories": 7}


def _seed_nutrition(rid, *, source="auto", coverage=None, matched=1, usable=4, servings=4):
    with db.connect() as conn:
        conn.execute("DELETE FROM recipe_nutrition WHERE recipe_id = ?", (rid,))
        conn.execute(
            "INSERT INTO recipe_nutrition(recipe_id, per_serving, total, matched, usable, servings, source,"
            " breakdown, coverage) VALUES (?, '{\"calories\": 91}', '{\"calories\": 364}', ?, ?, ?, ?, '[]', ?)",
            (rid, matched, usable, servings, source, coverage),
        )
        conn.execute("UPDATE recipes SET servings = ? WHERE id = ?", (servings, rid))
        conn.commit()


def test_export_omits_nutrition_below_the_cutoff_but_not_hand_entered(kitchen):
    from kitchen.recipes import recipe_to_schema, save_from_schema

    rid = save_from_schema(_schema(name="Thin"))
    _seed_nutrition(rid, coverage=0.399)
    assert "nutrition" not in recipe_to_schema(rid)
    _seed_nutrition(rid, coverage=0.4)
    assert recipe_to_schema(rid)["nutrition"]["calories"] == "91 kcal"
    _seed_nutrition(rid, source="manual", coverage=None, matched=0)
    assert recipe_to_schema(rid)["nutrition"]["calories"] == "91 kcal"


def test_list_keeps_coverage_when_servings_are_unknown(kitchen):
    from kitchen.recipes import list_recipes, save_from_schema

    rid = save_from_schema(_schema(name="No servings"))
    _seed_nutrition(rid, coverage=0.6, servings=0)
    item = next(i for i in list_recipes()["items"] if i["id"] == rid)
    assert item["calories"] is None
    assert item["nutrition_coverage"] == 0.6


@pytest.mark.parametrize("coverage,kept,incomplete", [(0.399, False, False), (0.4, True, True), (0.79, True, True), (0.8, True, False)])
def test_set_schema_nutrition_follows_the_cutoff(monkeypatch, coverage, kept, incomplete):
    import chef

    estimate = {"per_serving": {"calories": 91.0}, "total": {"calories": 364.0}, "matched": 1, "usable": 4,
                "servings": 4, "coverage": coverage}
    monkeypatch.setattr(chef, "estimate_nutrition", lambda rows, servings: estimate)
    recipe = {"servings": 4, "recipeIngredients": [{"food": "x"}], "nutrition": {"calories": "1 kcal"}}
    chef.set_schema_nutrition(recipe)
    assert ("nutrition" in recipe) is kept
    assert recipe.get("nutritionIncomplete", False) is incomplete
