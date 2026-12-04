"""Creator attribution: yt-dlp uploader → recipe → library, share and exports."""

import os
import sqlite3
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from kitchen import db, images  # noqa: E402
from mealie import Mealie  # noqa: E402
from recipe_exporter import creator_line, description_with_creator  # noqa: E402
from tandoor import Tandoor  # noqa: E402
from video_downloader import apply_creator, creator_from_info  # noqa: E402


@pytest.fixture
def kitchen(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_FILE", str(tmp_path / "test.db"))
    monkeypatch.setattr(db, "IMAGES_DIR", str(tmp_path / "images"))
    monkeypatch.setattr(images, "IMAGES_DIR", str(tmp_path / "images"))
    monkeypatch.setattr(db, "_initialized_for", None)
    db.migrate()
    return tmp_path


YOUTUBE_INFO = {
    "uploader": "Joshua Weissman",
    "uploader_id": "@JoshuaWeissman",
    "uploader_url": "https://www.youtube.com/@JoshuaWeissman",
    "channel": "Joshua Weissman",
    "channel_url": "https://www.youtube.com/channel/UCxyz",
    "upload_date": "20240131",
}

TIKTOK_INFO = {
    "uploader": "cookwithme",
    "uploader_id": "6812345678901234567",
    "uploader_url": "https://www.tiktok.com/@cookwithme",
    "channel": "Cook With Me",
    "upload_date": "20251102",
}


def _video_schema(url="https://www.youtube.com/watch?v=abc", creator=None):
    schema = {
        "name": "Smash burger",
        "description": "Crispy edges",
        "url": url,
        "video": {"@type": "VideoObject", "url": url},
        "recipeIngredient": ["500 g beef", "4 buns"],
        "recipeInstructions": [{"@type": "HowToStep", "text": "Smash the beef on a hot pan."}],
    }
    return apply_creator(schema, creator)


# ===== yt-dlp info =====

def test_youtube_handle_url_and_date():
    assert creator_from_info(YOUTUBE_INFO) == {
        "name": "@JoshuaWeissman",
        "url": "https://www.youtube.com/@JoshuaWeissman",
        "upload_date": "2024-01-31",
    }


def test_tiktok_handle_comes_from_the_profile_url():
    assert creator_from_info(TIKTOK_INFO)["name"] == "@cookwithme"


def test_display_name_without_a_handle_and_channel_url_fallback():
    got = creator_from_info({"channel": "Nonna's Kitchen", "channel_url": "https://vimeo.com/nonna"})
    assert got == {"name": "Nonna's Kitchen", "url": "https://vimeo.com/nonna", "upload_date": ""}


@pytest.mark.parametrize("bad_url", [
    "javascript:alert(1)", "data:text/html,x", "ftp://example.com/x", "//example.com", "https://", 42,
])
def test_only_http_profile_links_are_kept(bad_url):
    got = creator_from_info({"uploader": "Chef", "uploader_url": bad_url, "upload_date": "2024-13"})
    assert got == {"name": "Chef", "url": "", "upload_date": ""}


def test_no_name_means_no_creator():
    assert creator_from_info({"uploader_url": "https://example.com/x"}) is None
    assert creator_from_info(None) is None


def test_control_characters_and_length_are_cleaned():
    got = creator_from_info({"uploader": "Chef‮\x00 " + "x" * 300})
    assert "\x00" not in got["name"] and "‮" not in got["name"]
    assert len(got["name"]) <= 100


def test_apply_creator_writes_author_and_upload_date():
    schema = _video_schema(creator=creator_from_info(YOUTUBE_INFO))
    assert schema["author"] == {
        "@type": "Person", "name": "@JoshuaWeissman", "url": "https://www.youtube.com/@JoshuaWeissman",
    }
    assert schema["video"]["uploadDate"] == "2024-01-31"
    assert apply_creator({"name": "x"}, None) == {"name": "x"}


# ===== Library =====

def test_columns_are_added_to_an_existing_database_without_a_rewrite(kitchen, monkeypatch):
    with db.connect() as conn:
        conn.execute("ALTER TABLE recipes DROP COLUMN upload_date")
        conn.commit()
    monkeypatch.setattr(db, "_initialized_for", None)
    db.migrate()
    db.migrate()
    with db.connect() as conn:
        cols = {r[1] for r in conn.execute("PRAGMA table_info(recipes)")}
    assert {"creator_name", "creator_url", "upload_date"} <= cols


def test_video_recipe_stores_and_serves_the_creator(kitchen):
    from kitchen.library import save_pipeline_recipe
    from kitchen.recipes import get_recipe, recipe_to_schema

    rid = save_pipeline_recipe(_video_schema(creator=creator_from_info(YOUTUBE_INFO)), None)
    got = get_recipe(rid)
    assert got["source_kind"] == "video"
    assert got["creator"] == {
        "name": "@JoshuaWeissman", "url": "https://www.youtube.com/@JoshuaWeissman", "upload_date": "2024-01-31",
    }
    exported = recipe_to_schema(rid)
    assert exported["author"]["name"] == "@JoshuaWeissman"
    assert exported["video"]["uploadDate"] == "2024-01-31"


def test_reextraction_without_a_creator_keeps_the_old_one(kitchen):
    from kitchen.library import save_pipeline_recipe
    from kitchen.recipes import get_recipe

    rid = save_pipeline_recipe(_video_schema(creator=creator_from_info(TIKTOK_INFO)), None)
    again = save_pipeline_recipe(_video_schema(), None)
    assert again == rid
    assert get_recipe(rid)["creator"]["name"] == "@cookwithme"


def test_web_pages_keep_their_current_source_behavior(kitchen):
    from kitchen.library import save_pipeline_recipe
    from kitchen.recipes import get_recipe

    schema = _video_schema(url="https://example.com/burger")
    schema["video"] = {"@type": "VideoObject", "url": ""}
    schema["author"] = {"@type": "Person", "name": "Some Blog"}
    rid = save_pipeline_recipe(schema, None)
    got = get_recipe(rid)
    assert got["source_kind"] == "web"
    assert got["creator"] is None
    with db.connect() as conn:
        row = conn.execute("SELECT creator_name FROM recipes WHERE id = ?", (rid,)).fetchone()
    assert row["creator_name"] is None


def test_creator_survives_an_old_row_without_the_columns(kitchen):
    from kitchen.recipes import creator_payload

    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    row = conn.execute("SELECT 'x' AS name").fetchone()
    assert creator_payload(row) is None


# ===== Exports =====

def test_creator_line_language_and_url_checks():
    schema = _video_schema(creator=creator_from_info(YOUTUBE_INFO))
    assert creator_line(schema) == "From @JoshuaWeissman · https://www.youtube.com/@JoshuaWeissman"
    schema["inLanguage"] = "he"
    assert creator_line(schema).startswith("מאת @JoshuaWeissman")
    schema["author"]["url"] = "javascript:alert(1)"
    assert creator_line(schema) == "מאת @JoshuaWeissman"
    assert creator_line({"name": "no author"}) == ""


def test_long_description_is_shortened_but_the_credit_stays():
    schema = _video_schema(creator=creator_from_info(YOUTUBE_INFO))
    schema["description"] = "y" * 600
    out = description_with_creator(schema, 512)
    assert len(out) <= 512
    assert out.endswith("From @JoshuaWeissman · https://www.youtube.com/@JoshuaWeissman")
    assert description_with_creator({"description": "z" * 600}, 512) == "z" * 512


def test_tandoor_and_mealie_keep_the_video_as_source_and_credit_the_creator():
    schema = _video_schema(creator=creator_from_info(TIKTOK_INFO))
    tandoor = Tandoor.__new__(Tandoor)._to_tandoor_payload(schema)
    assert tandoor["source_url"] == "https://www.youtube.com/watch?v=abc"
    assert tandoor["description"] == "Crispy edges\n\nFrom @cookwithme · https://www.tiktok.com/@cookwithme"
    mealie = Mealie.__new__(Mealie)._build_update_payload(schema, {}, {}, {})
    assert mealie["orgURL"] == "https://www.youtube.com/watch?v=abc"
    assert mealie["description"].endswith("From @cookwithme · https://www.tiktok.com/@cookwithme")


def test_web_recipe_export_is_unchanged():
    schema = {"name": "Soup", "description": "Warm", "url": "https://example.com/soup",
              "recipeIngredient": ["1 l water"], "recipeInstructions": [{"@type": "HowToStep", "text": "Boil."}]}
    assert Tandoor.__new__(Tandoor)._to_tandoor_payload(schema)["description"] == "Warm"
