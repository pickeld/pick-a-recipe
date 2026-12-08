"""Uploads in the account's units (issue #397, PR 3).

Mealie and Tandoor get a converted copy; the library, pending approvals and
history keep the recipe as written.
"""

import copy
import os
import sys
import textwrap

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from app_harness import result as _result, run as _run  # noqa: E402
from kitchen import export_units  # noqa: E402
from mealie import Mealie  # noqa: E402
from tandoor import Tandoor  # noqa: E402


def _row(food, quantity, unit="", notes="", raw=""):
    return {"food": food, "quantity": quantity, "unit": unit, "notes": notes, "raw": raw}


RECIPE = {
    "name": "Cake",
    "description": "Bake at 350°F.",
    "recipeIngredients": [
        _row("flour", "2 1/4", "cup", "sifted", "2 1/4 cups flour, sifted"),
        _row("stock", "3-5", "cups"),
        _row("pasta", "300g", "g", raw="300g pasta"),
        _row("oil", "2", "כפות"),
        _row("salt", "1", "pinch"),
        _row("eggs", "4"),
        _row("milk", "1 cup", "ml"),
        _row("water", "0.001", "ml"),
    ],
    "recipeIngredient": ["2 1/4 cups flour, sifted", "3-5 cups stock", "300g pasta", "2 כפות oil",
                         "1 pinch salt", "4 eggs", "1 cup ml milk", "0.001 ml water"],
    "recipeInstructions": [
        {"@type": "HowToSection", "name": "Bake", "itemListElement": [
            {"@type": "HowToStep", "text": "Heat the oven to 350°F."}]},
        "Bake at 350°F for 30 minutes.",
    ],
}


def _rows(schema):
    return [(r["quantity"], r["unit"], r["notes"]) for r in schema["recipeIngredients"]]


def test_metric_copy_converts_only_what_it_can():
    out = export_units.schema_export_copy(RECIPE, "metric")
    assert _rows(out) == [
        ("540", "ml", "(2 1/4 cups), sifted"),
        ("720-1200", "ml", "(3-5 cups)"),  # one unit, chosen from the lower end
        ("300g", "g", ""),
        ("2", "כפות", ""),
        ("1", "pinch", ""),
        ("4", "", ""),
        ("1 cup", "ml", ""),
        ("0.001", "ml", ""),
    ]
    assert out["recipeIngredient"][:3] == [
        "540 ml flour, sifted (2 1/4 cups)", "720-1200 ml stock (3-5 cups)", "300g pasta",
    ]
    assert out["recipeIngredients"][0]["raw"] == out["recipeIngredient"][0]
    assert out["description"] == "Bake at 175°C."
    assert out["recipeInstructions"] == [
        {"@type": "HowToSection", "name": "Bake", "itemListElement": [
            {"@type": "HowToStep", "text": "Heat the oven to 175°C."}]},
        "Bake at 175°C for 30 minutes.",
    ]
    assert RECIPE["recipeIngredients"][0]["quantity"] == "2 1/4"
    assert RECIPE["description"] == "Bake at 350°F."


def test_us_copy_rounds_and_keeps_the_written_amount():
    out = export_units.schema_export_copy(RECIPE, "us")
    assert _rows(out)[:3] == [("2 1/4", "cup", "sifted"), ("3-5", "cups", ""), ("10.58", "oz", "(300g)")]
    small = export_units.schema_export_copy({"recipeIngredients": [_row("yeast", "0.001", "kg")]}, "metric")
    assert _rows(small) == [("1", "g", "(0.001 kg)")]
    tiny = export_units.schema_export_copy({"recipeIngredients": [_row("vanilla", "0.01", "ml")]}, "us")
    assert _rows(tiny) == [("0.01", "ml", "")]  # 0.002 tsp rounds to zero


def test_original_copy_is_a_fresh_unchanged_copy():
    out = export_units.schema_export_copy(RECIPE, "original")
    assert out == RECIPE and out is not RECIPE
    assert out["recipeIngredients"][0] is not RECIPE["recipeIngredients"][0]


def _mealie_rows(recipe):
    client = Mealie.__new__(Mealie)
    units = {n: {"id": f"u-{n}", "name": n} for n in ("ml", "cup", "cups", "g", "oz", "כפות", "pinch")}
    foods = {r["food"]: {"id": f"f-{r['food']}", "name": r["food"]} for r in recipe["recipeIngredients"]}
    return client._build_update_payload(recipe, {}, units, foods)["recipeIngredient"]


def test_external_payload_keeps_original_amount_note():
    out = export_units.schema_export_copy(RECIPE, "metric")
    flour, stock = _mealie_rows(out)[:2]
    assert (flour["quantity"], flour["unit"]["name"], flour["note"], flour["originalText"]) == (
        540, "ml", "(2 1/4 cups), sifted", "540 ml flour, sifted (2 1/4 cups)")
    # Mealie keeps sending a range's low end; the full range stays in the text.
    assert (stock["quantity"], stock["note"], stock["originalText"]) == (
        720, "(3-5 cups)", "720-1200 ml stock (3-5 cups)")
    payload = Tandoor.__new__(Tandoor)._to_tandoor_payload(out)
    rows = [i for step in payload["steps"] for i in step["ingredients"]]
    flour, stock, _, oil = rows[:4]
    assert (flour["amount"], flour["unit"], flour["note"], flour["original_text"]) == (
        540, {"name": "ml"}, "(2 1/4 cups), sifted", "540 ml flour, sifted (2 1/4 cups)")
    assert (stock["amount"], stock["note"]) == (720, "(3-5 cups)")
    assert (oil["amount"], oil["unit"], oil["note"]) == (2, {"name": "כפות"}, "")


class _Config:
    LIBRARY_ENABLED = True
    TANDOOR_ENABLED = True
    MEALIE_ENABLED = True
    MEALIE_HOST = "http://mealie.test"
    MEALIE_API_KEY = "token"
    TANDOOR_HOST = "http://tandoor.test"
    TANDOOR_API_KEY = "token"


@pytest.fixture
def targets(monkeypatch):
    import config as config_module
    import kitchen.library
    import mealie
    import tandoor

    for module in (config_module, mealie, tandoor):
        monkeypatch.setattr(module, "config", _Config())
    sent = {"library": [], "mealie": [], "tandoor": []}
    monkeypatch.setattr(kitchen.library, "save_pipeline_recipe",
                        lambda recipe, image: sent["library"].append(recipe))
    monkeypatch.setattr(mealie.Mealie, "create_recipe",
                        lambda self, recipe: sent["mealie"].append(recipe) or {"slug": "cake"})
    monkeypatch.setattr(tandoor.Tandoor, "create_recipe",
                        lambda self, recipe: sent["tandoor"].append(recipe) or {"id": 1})
    return sent


def test_target_copies_leave_library_and_history_original(targets, monkeypatch):
    import uploaders

    asked = []
    monkeypatch.setattr(export_units, "account_units", lambda user: asked.append(user) or "metric")
    recipe = copy.deepcopy(RECIPE)
    final, failures = uploaders.upload_recipe_to_targets(recipe, None, username="cook")
    assert (final, failures, asked) == ("Library & Tandoor & Mealie", [], ["cook"])
    assert recipe == RECIPE  # what history and the approval keep
    assert targets["library"] == [recipe]
    mealie_copy, tandoor_copy = targets["mealie"][0], targets["tandoor"][0]
    assert mealie_copy is not tandoor_copy
    assert mealie_copy == tandoor_copy
    assert mealie_copy["recipeIngredient"][0] == "540 ml flour, sifted (2 1/4 cups)"


def test_ownerless_uploads_go_as_written(targets):
    import uploaders

    uploaders.upload_recipe_to_targets(copy.deepcopy(RECIPE), None)
    assert targets["mealie"] == [RECIPE]


def test_a_failed_units_lookup_fails_only_the_external_targets(targets, monkeypatch):
    import uploaders

    def broken(user):
        raise RuntimeError("database is locked")
    monkeypatch.setattr(export_units, "account_units", broken)
    final, failures = uploaders.upload_recipe_to_targets(copy.deepcopy(RECIPE), None, username="cook")
    assert final == "Library"
    assert [t for t, _ in failures] == ["tandoor", "mealie"]
    assert "database is locked" not in failures[0][1] and failures[0][1]
    assert (len(targets["library"]), targets["mealie"]) == (1, [])


# ===== Through the app =====

PASSWORD = "a properly long passphrase"

_SCRIPT = f"""
    import sys
    from unittest.mock import MagicMock
    for name in ('faster_whisper', 'yt_dlp', 'yt_dlp.utils', 'openai', 'google.genai'):
        sys.modules.setdefault(name, MagicMock())

    import database, passwords
    import config as config_module
    import mealie
    import app as app_module
    import pipeline, video_upload
    from app import app
    from kitchen import export_units
    from kitchen.db import connect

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

    sent = []
    mealie.Mealie.create_recipe = lambda self, recipe: sent.append(recipe) or {{'slug': 'x'}}
    for key, value in (('mealie_host', 'http://mealie.test'), ('mealie_api_key', 'token'),
                       ('mealie_enabled', 'true'), ('library_enabled', 'true')):
        config_module.set_config_value(key, value)

    RECIPE = {{
        'name': 'Pancakes', 'description': 'Bake at 350°F.',
        'recipeIngredients': [
            {{'food': 'milk', 'quantity': '2', 'unit': 'cups', 'notes': '', 'raw': '2 cups milk'}},
            {{'food': 'flour', 'quantity': '500', 'unit': 'g', 'notes': '', 'raw': '500 g flour'}},
        ],
        'recipeIngredient': ['2 cups milk', '500 g flour'],
        'recipeInstructions': [{{'@type': 'HowToStep', 'text': 'Bake at 350°F.'}}],
    }}
    out = {{}}

    job_id = database.create_job('https://example.com/v/1', user_id='cook')
    database.complete_job(job_id)
    hid = database.create_history_entry(
        job_id, 'https://example.com/v/1', 'Video', 'Pancakes', RECIPE, None, None, 'success',
        output_target='Mealie', user_id='cook')
    for who, client in (('cook', cook), ('boss', boss)):
        asked.clear(); sent.clear()
        r = client.post(f'/api/history/{{hid}}/reupload', json={{'target': 'mealie'}})
        out['reupload_' + who] = {{'status': r.status_code, 'asked': list(asked),
                                  'lines': sent[0]['recipeIngredient'] if sent else None}}
    out['history_after'] = database.get_history_entry(
        hid, user_id='cook', is_admin=False, mode='read')['recipe_data']

    # Approved by anyone: the upload goes out in the owner's units.
    job2 = database.create_job('https://example.com/v/2', user_id='cook')
    resumed = dict(RECIPE, name='Resumed pancakes')
    database.create_pending_upload('up-1', job2, resumed, None, [], 'Library & Mealie', user_id='cook')
    database.update_job_progress(job2, 'uploading', 95, 'upload', 'Uploading')
    asked.clear(); sent.clear()
    app_module.resume_upload_job(job2, MagicMock())
    with connect() as conn:
        library = [r['raw'] for r in conn.execute(
            "SELECT i.raw FROM recipe_ingredients i JOIN recipes r ON r.id = i.recipe_id"
            " WHERE r.name = 'Resumed pancakes' ORDER BY i.position")]
    out['resume'] = {{'asked': list(asked), 'lines': sent[0]['recipeIngredient'] if sent else None,
                     'library': library,
                     'pending': database.get_pending_upload_by_job(job2)['recipe_data']}}

    # Each job hands its owner to the pipeline, the uploaded-video one too.
    owners = []
    def fake_pipeline(*args, **kwargs):
        owners.append(kwargs.get('username'))
        return pipeline.PipelineResult(error='cancelled')
    pipeline.run_url_pipeline = fake_pipeline
    video_upload.run_job = fake_pipeline
    app_module.process_video_job(database.create_job('https://example.com/v/3', user_id='cook'), MagicMock())
    app_module.process_video_job(database.create_job('upload:' + '0' * 32, user_id='boss'), MagicMock())
    out['job_owners'] = owners

    emit(**out)
"""


@pytest.fixture(scope="module")
def http():
    return _result(_run(textwrap.dedent(_SCRIPT), AUTH_MODE="local", KITCHEN_BACKFILL="false"))


def test_reupload_uses_sender_units(http):
    assert http["reupload_cook"] == {"status": 200, "asked": ["cook"],
                                     "lines": ["480 ml milk (2 cups)", "500 g flour"]}
    # An admin re-sending someone else's entry sends it in the admin's units.
    assert http["reupload_boss"] == {"status": 200, "asked": ["boss"],
                                     "lines": ["2 cups milk", "1.1 lb flour (500 g)"]}
    assert http["history_after"]["recipeIngredient"] == ["2 cups milk", "500 g flour"]


def test_resume_uses_owner_units(http):
    resume = http["resume"]
    assert resume["asked"] == ["cook"]
    assert resume["lines"] == ["480 ml milk (2 cups)", "500 g flour"]
    assert resume["library"] == ["2 cups milk", "500 g flour"]
    assert resume["pending"]["recipeIngredient"] == ["2 cups milk", "500 g flour"]


def test_jobs_pass_their_owner_to_the_pipeline(http):
    assert http["job_owners"] == ["cook", "boss"]


def test_converted_line_keeps_text_that_only_the_raw_line_has():
    schema = {"recipeIngredients": [
        _row("milk", "1", "cup", "", "1 cup milk, divided"),
        _row("flour", "2 1/4", "cup", "sifted", "2 1/4 cups flour, sifted"),
    ], "recipeIngredient": ["1 cup milk, divided", "2 1/4 cups flour, sifted"]}
    out = export_units.schema_export_copy(schema, "metric")
    assert out["recipeIngredient"] == ["240 ml milk, divided (1 cup)", "540 ml flour, sifted (2 1/4 cups)"]
    assert out["recipeIngredients"][0]["raw"] == out["recipeIngredient"][0]
    assert out["recipeIngredients"][0]["notes"] == "(1 cup)"


def test_a_failed_units_lookup_shows_a_fixed_message_not_the_error(monkeypatch):
    import uploaders

    sent = []
    monkeypatch.setattr(uploaders, "get_enabled_targets", lambda: ["mealie"])
    monkeypatch.setattr(uploaders, "upload_to_target", lambda *a, **k: sent.append(1))
    monkeypatch.setattr(export_units, "account_units",
                        lambda username: (_ for _ in ()).throw(RuntimeError("secret detail /app/data/x.db")))
    _, failures = uploaders.upload_recipe_to_targets({"name": "n"}, None, username="cook")
    assert sent == []
    assert failures and "secret detail" not in failures[0][1]


def test_account_units_reads_the_real_setting(monkeypatch):
    import database

    seen = []
    monkeypatch.setattr(database, "get_user_recipe_units", lambda name: seen.append(name) or "us")
    assert export_units.account_units("cook") == "us"
    assert export_units.account_units(None) == "original" and seen == ["cook"]


def test_temperatures_use_the_real_converter():
    out = export_units.schema_export_copy({"description": "Bake at 350°F.", "recipeInstructions": ["350°F"]}, "metric")
    assert (out["description"], out["recipeInstructions"]) == ("Bake at 175°C.", ["175°C"])
    for system in ("us", "original"):
        same = export_units.schema_export_copy({"description": "Bake at 350°F."}, system)
        assert same["description"] == "Bake at 350°F."
