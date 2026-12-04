"""The written recipe a video recipe was based on: pipeline → library → API.

When linked_recipe.py used the creator's written recipe, the pipeline marks
the recipe with ``linkedRecipe`` ({url, name}). The library keeps it in two
nullable columns (only for video and upload sources, only http(s) URLs) and
serves it as ``based_on``; the marker stays out of schema_json, and the
exports keep what they sent before (``isBasedOn`` as the URL string in the
Schema.org export, nothing in Tandoor or Mealie).
"""

import json
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from kitchen import db, images  # noqa: E402
from mealie import Mealie  # noqa: E402
from tandoor import Tandoor  # noqa: E402

PAGE = "https://chef.example/recipes/smash?utm_source=yt#print"


@pytest.fixture
def kitchen(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_FILE", str(tmp_path / "test.db"))
    monkeypatch.setattr(db, "IMAGES_DIR", str(tmp_path / "images"))
    monkeypatch.setattr(images, "IMAGES_DIR", str(tmp_path / "images"))
    monkeypatch.setattr(db, "_initialized_for", None)
    db.migrate()
    return tmp_path


def _video(url="https://www.youtube.com/watch?v=abc", linked=None):
    schema = {
        "name": "Smash burger",
        "url": url,
        "video": {"@type": "VideoObject", "url": url},
        "recipeIngredient": ["500 g beef"],
        "recipeInstructions": ["Smash the beef."],
    }
    if linked is not None:
        schema["isBasedOn"] = linked.get("url")
        schema["linkedRecipe"] = linked
    return schema


def test_a_video_with_a_linked_recipe_stores_and_serves_it(kitchen):
    from kitchen.library import save_pipeline_recipe
    from kitchen.recipes import get_recipe, recipe_to_schema

    rid = save_pipeline_recipe(_video(linked={"url": PAGE, "name": "Smash burgers"}), None)
    assert get_recipe(rid)["based_on"] == {"url": PAGE, "name": "Smash burgers"}
    with db.connect() as conn:
        stored = json.loads(conn.execute("SELECT schema_json FROM recipes WHERE id = ?", (rid,)).fetchone()[0])
    assert "linkedRecipe" not in stored
    # The Schema.org export keeps the isBasedOn string it already carried.
    assert recipe_to_schema(rid)["isBasedOn"] == PAGE


def test_no_linked_recipe_means_null(kitchen):
    from kitchen.library import save_pipeline_recipe
    from kitchen.recipes import get_recipe

    assert get_recipe(save_pipeline_recipe(_video(), None))["based_on"] is None


def test_only_the_video_pipeline_sets_it(kitchen):
    from kitchen.library import save_pipeline_recipe
    from kitchen.recipes import get_recipe, save_from_schema

    web = _video(url="https://example.com/burger", linked={"url": PAGE, "name": "x"})
    web["video"] = {"@type": "VideoObject", "url": ""}
    assert get_recipe(save_pipeline_recipe(web, None))["source_kind"] == "web"
    assert get_recipe(save_from_schema(web, source_kind="web"))["based_on"] is None
    assert get_recipe(save_from_schema(dict(web, name="Imported"), source_kind="import"))["based_on"] is None
    upload = dict(_video(url="", linked={"url": PAGE, "name": "Up"}), uploadedVideo={"fileName": "a.mp4"})
    assert get_recipe(save_pipeline_recipe(upload, None))["based_on"] == {"url": PAGE, "name": "Up"}


@pytest.mark.parametrize("url", [
    "javascript:alert(1)", "data:text/html,<b>x</b>", "ftp://chef.example/recipe", "chef.example/recipe",
    "https://", "https:///path", "https://user:pw@chef.example/r", "https://chef.example/a b",
    "https://chef.example/\nrecipe", "https://chef.example/‮recipe", "https://[::1/recipe",
    "https://chef.example/" + "x" * 2000, None, 42, "",
])
def test_non_http_urls_are_refused(kitchen, url):
    from kitchen.library import save_pipeline_recipe
    from kitchen.recipes import get_recipe

    rid = save_pipeline_recipe(_video(linked={"url": url, "name": "Smash"}), None)
    assert get_recipe(rid)["based_on"] is None


def test_the_name_is_plain_text_and_capped(kitchen):
    from kitchen.library import save_pipeline_recipe
    from kitchen.recipes import get_recipe

    rid = save_pipeline_recipe(_video(linked={"url": PAGE, "name": "  Smash‮\x00 <b>burgers</b>\n" + "y" * 300}), None)
    name = get_recipe(rid)["based_on"]["name"]
    assert name.startswith("Smash <b>burgers</b> yyy") and len(name) == 200
    other = save_pipeline_recipe(_video(url="https://youtu.be/b", linked={"url": PAGE, "name": None}), None)
    assert get_recipe(other)["based_on"] == {"url": PAGE, "name": ""}


def test_reextraction_without_the_link_keeps_it_and_a_new_link_replaces_it(kitchen):
    from kitchen.library import save_pipeline_recipe
    from kitchen.recipes import get_recipe

    rid = save_pipeline_recipe(_video(linked={"url": PAGE, "name": "Old"}), None)
    assert save_pipeline_recipe(_video(), None) == rid
    assert get_recipe(rid)["based_on"] == {"url": PAGE, "name": "Old"}
    save_pipeline_recipe(_video(linked={"url": "https://other.example/r", "name": None}), None)
    assert get_recipe(rid)["based_on"] == {"url": "https://other.example/r", "name": ""}


def test_an_old_database_gains_the_columns(kitchen, monkeypatch):
    with db.connect() as conn:
        conn.execute("ALTER TABLE recipes DROP COLUMN based_on_url")
        conn.execute("ALTER TABLE recipes DROP COLUMN based_on_name")
        conn.commit()
    monkeypatch.setattr(db, "_initialized_for", None)
    db.migrate()
    with db.connect() as conn:
        cols = {r[1] for r in conn.execute("PRAGMA table_info(recipes)")}
    assert {"based_on_url", "based_on_name"} <= cols


def test_the_public_share_shows_it_with_the_creator(kitchen):
    from flask import Flask

    from kitchen import public_api, tokens
    from kitchen.library import save_pipeline_recipe

    rid = save_pipeline_recipe(_video(linked={"url": PAGE, "name": "Smash burgers"}), None)
    app = Flask(__name__)
    app.register_blueprint(public_api.bp)
    resp = app.test_client().get(f"/api/public/share/{tokens.create_share_link(rid, 'cook')}")
    assert resp.status_code == 200
    assert resp.get_json()["based_on"] == {"url": PAGE, "name": "Smash burgers"}


def test_tandoor_and_mealie_payloads_are_unchanged():
    plain = _video()
    linked = _video(linked={"url": PAGE, "name": "Smash burgers"})
    assert Tandoor.__new__(Tandoor)._to_tandoor_payload(linked) == Tandoor.__new__(Tandoor)._to_tandoor_payload(plain)
    mealie = Mealie.__new__(Mealie)
    assert mealie._build_update_payload(linked, {}, {}, {}) == mealie._build_update_payload(plain, {}, {}, {})
