"""Following the creator's written recipe linked from a video description."""

import os
import sys
from types import SimpleNamespace

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import linked_recipe  # noqa: E402
from chef import build_recipe_user_payload  # noqa: E402
from linked_recipe import candidate_links, find_linked_recipe, summarize  # noqa: E402

PAGE_RECIPE = {
    "@type": "Recipe",
    "name": "Smash burgers",
    "recipeYield": "4",
    "recipeIngredient": ["500 g ground beef (20% fat)", "4 brioche buns", "1 tsp salt"],
    "recipeInstructions": [
        {"@type": "HowToSection", "name": "Burgers", "itemListElement": [
            {"@type": "HowToStep", "text": "Divide the beef into 4 balls."},
            {"@type": "HowToStep", "text": "Smash on a hot pan."},
        ]},
    ],
}


# ===== Ranking =====

def test_recipe_link_beats_social_shop_and_shortener_links():
    description = (
        "Best smash burgers ever!\n"
        "Follow me: https://instagram.com/chef https://www.tiktok.com/@chef\n"
        "My pan: https://amzn.to/3xyz and https://www.amazon.com/dp/B000?tag=chef-20\n"
        "Short: https://bit.ly/abc\n"
        "Merch https://chef.example/shop/hoodie\n"
        "Full recipe: https://chef.example/recipes/smash-burgers.\n"
        "Blog https://chef.example/about\n"
    )
    assert candidate_links(description) == ["https://chef.example/recipes/smash-burgers"]


def test_cue_on_the_line_or_the_line_above_counts():
    assert candidate_links("Written recipe ⬇️\nhttps://cook.example/smash-burgers") == [
        "https://cook.example/smash-burgers"]
    assert candidate_links("המתכון המלא: https://bishul.example/burger") == ["https://bishul.example/burger"]


def test_links_without_a_recipe_cue_are_not_fetched():
    assert candidate_links("Check out my site https://cook.example/about") == []
    assert candidate_links("Recipe on my site https://cook.example/") == []  # a homepage
    assert candidate_links("") == [] and candidate_links(None) == []


@pytest.mark.parametrize("url", [
    "https://www.youtube.com/watch?v=recipe", "https://youtu.be/recipe", "https://m.facebook.com/recipe",
    "https://linktr.ee/recipes", "https://cook.example/go/recipe-pan", "https://cook.example/recipe?aff=1",
    "https://pin.it/recipe", "https://shop.amazon.de/recipe-book", "http://127.0.0.1/recipe",
    "https://user:pw@cook.example/recipe", "ftp://cook.example/recipe",
])
def test_skipped_or_unsafe_links(url):
    assert candidate_links(f"Recipe: {url}") == []


def test_url_with_recipe_in_it_ranks_first():
    description = "Recipe here https://a.example/burgers\nand https://b.example/recipes/burgers"
    assert candidate_links(description) == ["https://b.example/recipes/burgers", "https://a.example/burgers"]


# ===== Fetching =====

def test_fetches_only_the_best_link_once_with_limits():
    calls = []

    def fetch(url, **kw):
        calls.append((url, kw))
        return {"structured": PAGE_RECIPE}

    got = find_linked_recipe("Recipe: https://a.example/recipes/x\nRecipe: https://b.example/recipes/y", fetch=fetch)
    assert calls == [("https://a.example/recipes/x",
                      {"timeout": linked_recipe.FETCH_TIMEOUT, "max_bytes": linked_recipe.MAX_PAGE_BYTES})]
    assert got["url"] == "https://a.example/recipes/x"
    assert got["recipeIngredient"] == PAGE_RECIPE["recipeIngredient"]
    assert got["recipeInstructions"] == ["Divide the beef into 4 balls.", "Smash on a hot pan."]


def test_a_failed_fetch_tries_no_other_link_and_returns_none():
    calls = []

    def fetch(url, **kw):
        calls.append(url)
        raise ValueError("Page is larger than 2097152 bytes")

    assert find_linked_recipe("Recipe https://a.example/recipes/x https://b.example/recipes/y", fetch=fetch) is None
    assert calls == ["https://a.example/recipes/x"]


def test_a_malformed_link_never_fails_the_import(monkeypatch):
    def broken(_description):
        raise ValueError("Invalid IPv6 URL")
    monkeypatch.setattr(linked_recipe, "candidate_links", broken)
    assert find_linked_recipe("Recipe http://[ https://a.example/recipes/x",
                              fetch=lambda url, **kw: pytest.fail("no fetch")) is None


def test_deeply_nested_instructions_are_bounded():
    node = "deep step"
    for _ in range(5000):
        node = {"itemListElement": [node]}
    page = {"structured": {"recipeIngredient": ["1 egg"],
                           "recipeInstructions": [{"text": "Crack the egg"}, node]}}
    summary = find_linked_recipe("Recipe https://a.example/recipes/x", fetch=lambda url, **kw: page)
    assert summary["recipeIngredient"] == ["1 egg"]
    assert summary["recipeInstructions"] == ["Crack the egg"]


def test_a_page_without_a_recipe_is_not_used():
    assert find_linked_recipe("Recipe https://a.example/recipes/x",
                              fetch=lambda url, **kw: {"structured": None, "page_text": "x"}) is None
    assert find_linked_recipe("Recipe https://a.example/recipes/x",
                              fetch=lambda url, **kw: {"structured": {"name": "No ingredients"}}) is None


def test_summary_is_trimmed():
    big = {"recipeIngredient": ["x" * 1000] * 200, "recipeInstructions": ["y" * 5000] * 100, "name": "n" * 999}
    got = summarize(big, "https://a.example/r")
    assert len(got["recipeIngredient"]) == 80 and len(got["recipeIngredient"][0]) == 300
    assert len(got["recipeInstructions"]) == 40 and len(got["recipeInstructions"][0]) == 600
    assert len(got["name"]) == 200


def test_capped_page_read(monkeypatch):
    import web_recipe_fetcher

    class Resp:
        headers = {"content-type": "text/html"}
        encoding = "ISO-8859-1"
        closed = False

        def raise_for_status(self):
            pass

        def iter_content(self, chunk_size):
            for _ in range(100):
                yield b"<p>" + b"a" * 65530

        def close(self):
            Resp.closed = True

    seen = {}

    def fake_get(session, url, **kw):
        seen.update(kw)
        return Resp()

    monkeypatch.setattr(web_recipe_fetcher, "safe_get", fake_get)
    with pytest.raises(ValueError, match="larger than"):
        web_recipe_fetcher.fetch_web_recipe("https://a.example/r", timeout=10, max_bytes=200_000)
    assert seen["stream"] is True and seen["timeout"] == 10 and Resp.closed


# ===== Precedence =====

def test_payload_states_that_page_amounts_win():
    linked = summarize(PAGE_RECIPE, "https://a.example/recipes/x")
    payload = build_recipe_user_payload(source_url="https://youtu.be/v", description="d",
                                        audio_transcript="about half a kilo of beef", linked_recipe=linked)
    assert payload["linked_written_recipe"] == linked
    assert "linked_written_recipe" in payload["quantity_rule"]
    assert "even when on_screen_text or audio_transcript says otherwise" in payload["quantity_rule"]
    plain = build_recipe_user_payload(source_url="u", description="d", audio_transcript="a")
    assert "linked_written_recipe" not in plain and "Prefer on_screen_text" in plain["quantity_rule"]


def test_pipeline_passes_the_page_to_chef_and_keeps_the_video_as_source(tmp_path, monkeypatch):
    import chef
    import pipeline

    video_url = "https://www.youtube.com/watch?v=abc"
    description = "Full recipe: https://chef.example/recipes/smash"

    class Downloader:
        def __init__(self, url):
            pass

        def _get_info(self, with_comments=False):
            return {"description": description, "title": "Smash"}

        def _download_video(self):
            os.makedirs(tmp_path / "abc", exist_ok=True)
            return "abc", str(tmp_path / "abc" / "abc.mp4")

    class Transcriber:
        def __init__(self, path):
            pass

        def extract_visual_text(self):
            return ""

    seen = {}

    class Chef:
        def __init__(self, **kw):
            seen.update(kw)

        def create_recipe(self):
            return {"name": "Smash", "url": video_url, "recipeIngredients": []}

    monkeypatch.setattr(pipeline, "assert_public_http_url", lambda url: url)
    monkeypatch.setattr(pipeline, "config", SimpleNamespace(
        CREATOR_COMMENTS_ENABLED=False,
        reload=lambda: None, TARGET_LANGUAGE="", TRANSCRIPTION_MODE="off", CONFIRM_BEFORE_UPLOAD=False))
    monkeypatch.setattr(pipeline, "VideoDownloader", Downloader)
    monkeypatch.setattr(pipeline, "Transcriber", Transcriber)
    monkeypatch.setattr(pipeline, "extract_dish_image_candidates", lambda path: {})
    monkeypatch.setattr(pipeline, "get_enabled_targets", lambda: ["mealie"])
    monkeypatch.setattr(pipeline, "find_linked_recipe",
                        lambda text: summarize(PAGE_RECIPE, "https://chef.example/recipes/smash") if text == description else None)
    monkeypatch.setattr(chef, "Chef", Chef)
    reporter = SimpleNamespace(is_cancelled=lambda: False, update=lambda *a, **k: None)

    result = pipeline.run_extraction_pipeline(video_url, reporter, work_dir=str(tmp_path), skip_upload=True)
    assert result.error is None, result.error
    assert seen["linked_recipe"]["url"] == "https://chef.example/recipes/smash"
    assert seen["source_url"] == video_url
    assert result.recipe_data["url"] == video_url
    assert result.recipe_data["isBasedOn"] == "https://chef.example/recipes/smash"
    # The library's "Based on" link (tests/test_based_on.py).
    assert result.recipe_data["linkedRecipe"] == {"url": "https://chef.example/recipes/smash", "name": "Smash burgers"}

    # Without a linked written recipe the recipe carries neither.
    monkeypatch.setattr(pipeline, "find_linked_recipe", lambda text: None)
    result = pipeline.run_extraction_pipeline(video_url, reporter, work_dir=str(tmp_path), skip_upload=True)
    assert result.error is None, result.error
    assert "isBasedOn" not in result.recipe_data and "linkedRecipe" not in result.recipe_data
