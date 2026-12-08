"""The creator's own comments as a recipe source (video_downloader.creator_comments)."""

import os
import sys
from types import SimpleNamespace
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import video_downloader  # noqa: E402
from chef import build_recipe_user_payload  # noqa: E402
from video_downloader import DownloadError, VideoDownloader, creator_comments  # noqa: E402


def _info(comments, **kw):
    return {"uploader_id": "@chefanna", "uploader": "Anna Cooks", "channel_id": "UC123",
            "description": "Smash burgers!", "comments": comments, **kw}


# ===== Which comments are kept =====

def test_keeps_pinned_and_uploader_comments_drops_everyone_else():
    info = _info([
        {"text": "looks great", "author": "@fan", "author_id": "UCfan"},
        {"text": "500 g beef\n2 buns", "author": "@chefanna", "author_is_uploader": True},
        {"text": "Recipe:\n1 onion", "author": "@someone", "is_pinned": True},
    ])
    assert creator_comments(info) == ["Recipe:\n1 onion", "500 g beef\n2 buns"]  # pinned first


def test_matches_the_uploader_by_id_or_name_when_the_site_has_no_flag():
    # Instagram: no author_is_uploader; uploader_id is a numeric pk or a username.
    by_pk = {"uploader_id": "25025320", "comments": [
        {"text": "1 cup rice", "author": "anna", "author_id": "25025320"}]}
    by_name = {"uploader_id": "naomipq", "comments": [
        {"text": "2 eggs", "author": "NaomiPQ", "author_id": "999"}]}
    assert creator_comments(by_pk) == ["1 cup rice"]
    assert creator_comments(by_name) == ["2 eggs"]


def test_a_commenter_whose_handle_is_the_creators_display_name_is_dropped():
    # YouTube: uploader and channel are display names; a comment's author is an @handle.
    yt = _info([{"text": "fake recipe", "author": "@annacooks", "author_id": "UCfake"},
                {"text": "fake recipe 2", "author": "@Anna Cooks", "author_id": "UCfake"}],
               channel="Anna Cooks", extractor_key="Youtube")
    assert creator_comments(yt) == []
    # Instagram: uploader is the full name, channel the username, author a username.
    ig = {"uploader_id": "25025320", "uploader": "naomi", "channel": "naomipq",
          "extractor_key": "Instagram", "comments": [
              {"text": "fake recipe", "author": "naomi", "author_id": "111"},
              {"text": "2 eggs", "author": "NaomiPQ", "author_id": "222"}]}
    assert creator_comments(ig) == ["2 eggs"]
    # Outside Instagram, channel is a display name and never matches a handle.
    other = {**ig, "extractor_key": "Youtube", "uploader_id": "UCx"}
    assert creator_comments(other) == []


def test_a_numeric_uploader_id_is_not_matched_against_handles():
    info = {"uploader_id": "25025320", "comments": [
        {"text": "fake", "author": "25025320", "author_id": "999"}]}
    assert creator_comments(info) == []


def test_drops_replies_repeats_of_the_description_and_non_text():
    info = _info([
        {"text": "reply by creator", "author_is_uploader": True, "parent": "abc"},
        {"text": "  Smash   burgers! ", "author_is_uploader": True},
        {"text": None, "author_is_uploader": True},
        "not a dict",
    ])
    assert creator_comments(info) == []


def test_caps_count_and_length_and_strips_control_characters():
    long = "x" * 1800
    info = _info([{"text": f"{long}\x07", "author_is_uploader": True} for _ in range(5)])
    out = creator_comments(info)
    assert [len(t) for t in out] == [1800, 1800, 400]
    assert "\x07" not in out[0]


def test_nothing_without_comments():
    assert creator_comments(None) == []
    assert creator_comments({"uploader_id": "a"}) == []
    assert creator_comments(_info(None)) == []


# ===== Fetching =====

def _downloader():
    d = VideoDownloader.__new__(VideoDownloader)
    d.url, d.video_id = "https://www.youtube.com/watch?v=abc", None
    d._pin_source_url = lambda: None
    d._base_ydl_opts = lambda: {"quiet": True}
    d._run_with_retries = lambda fn, action: fn()
    return d


def _fake_ydl(seen, fail_with_comments=False):
    class YDL:
        def __init__(self, opts):
            self.opts = opts

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def extract_info(self, url, download):
            seen.append(self.opts)
            if fail_with_comments and self.opts.get("getcomments"):
                raise DownloadError("comments blocked")
            return {"id": "abc"}
    return SimpleNamespace(YoutubeDL=YDL)


def test_comments_are_requested_only_when_enabled():
    seen = []
    d = _downloader()
    d._require_ydl = lambda: _fake_ydl(seen)
    d._get_info()
    d._get_info(with_comments=True)
    assert "getcomments" not in seen[0]
    assert seen[1]["getcomments"] is True
    assert seen[1]["extractor_args"]["youtube"]["max_comments"] == ["30", "30", "0"]


def test_comments_are_requested_only_on_youtube_and_instagram():
    allowed = ["https://youtu.be/abc", "https://m.youtube.com/watch?v=abc",
               "https://www.instagram.com/reel/abc/", "https://instagram.com/p/abc"]
    other = ["https://soundcloud.com/a/b", "https://www.bilibili.com/video/x",
             "https://www.tiktok.com/@a/video/1", "https://notyoutube.com/watch?v=abc",
             "https://youtube.com.evil.example/watch?v=abc", "https://x.com/a/status/1",
             "https://example.com/reels/youtube.com"]
    for url in allowed + other:
        seen = []
        d = _downloader()
        d.url = url
        d._require_ydl = lambda: _fake_ydl(seen)
        d._get_info(with_comments=True)
        assert len(seen) == 1
        if url in allowed:
            assert seen[0].get("getcomments") is True, url
        else:
            assert "getcomments" not in seen[0], url
            assert "extractor_args" not in seen[0], url


def test_a_failed_comment_fetch_falls_back_to_the_plain_info():
    seen = []
    d = _downloader()
    d._require_ydl = lambda: _fake_ydl(seen, fail_with_comments=True)
    assert d._get_info(with_comments=True) == {"id": "abc"}
    assert [o.get("getcomments") for o in seen] == [True, None]


# ===== What the model sees =====

def test_payload_carries_comments_only_when_there_are_any():
    payload = build_recipe_user_payload(source_url="u", description="d", audio_transcript="a",
                                        creator_comments=["500 g beef"])
    assert payload["creator_comments"] == ["500 g beef"]
    assert "creator_comments" in payload["comments_rule"]
    plain = build_recipe_user_payload(source_url="u", description="d", audio_transcript="a",
                                      creator_comments=[])
    assert "creator_comments" not in plain and "comments_rule" not in plain


def test_amounts_stated_in_comments_must_be_kept():
    payload = build_recipe_user_payload(source_url="u", description="", audio_transcript="a",
                                        creator_comments=["One 32 oz. bag potatoes\n2 cups cheese"])
    rule = payload["quantity_rule"]
    assert "creator_comments" in rule and "never leave it empty" in rule
    assert "One 32 oz. bag" in rule
    plain = build_recipe_user_payload(source_url="u", description="d", audio_transcript="a")
    assert "creator_comments" not in plain["quantity_rule"]


def test_linked_recipe_fallback_names_comments_only_when_there_are_any():
    linked = {"url": "https://chef.example/r", "recipeIngredient": ["500 g beef"]}
    with_comments = build_recipe_user_payload(source_url="u", description="d", audio_transcript="a",
                                              linked_recipe=linked, creator_comments=["2 eggs"])
    without = build_recipe_user_payload(source_url="u", description="d", audio_transcript="a",
                                        linked_recipe=linked)
    assert "creator_comments" in with_comments["quantity_rule"]
    assert "creator_comments" not in without["quantity_rule"]


def test_system_prompt_does_not_empty_amounts_the_comments_state():
    from helpers import get_recipe_system_prompt

    prompt = get_recipe_system_prompt()
    assert "creator_comments" in prompt and "never drop it" in prompt
    assert "neither source" not in prompt


def test_pipeline_passes_comments_to_chef_and_finds_a_recipe_linked_in_one(tmp_path, monkeypatch):
    import chef
    import pipeline

    page = {"url": "https://chef.example/r", "recipeIngredient": ["500 g beef"],
            "recipeInstructions": ["Smash"], "name": "Smash"}
    asked = {}

    class Downloader:
        def __init__(self, url):
            pass

        def _get_info(self, with_comments=False):
            asked["with_comments"] = with_comments
            return _info([{"text": "Full recipe https://chef.example/r", "is_pinned": True}])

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
            return {"name": "Smash", "recipeIngredients": []}

    monkeypatch.setattr(pipeline, "assert_public_http_url", lambda url: url)
    monkeypatch.setattr(pipeline, "config", SimpleNamespace(
        CREATOR_COMMENTS_ENABLED=True,
        reload=lambda: None, TARGET_LANGUAGE="", TRANSCRIPTION_MODE="off", CONFIRM_BEFORE_UPLOAD=False))
    monkeypatch.setattr(pipeline, "VideoDownloader", Downloader)
    monkeypatch.setattr(pipeline, "Transcriber", Transcriber)
    monkeypatch.setattr(pipeline, "extract_dish_image_candidates", lambda path: {})
    monkeypatch.setattr(pipeline, "get_enabled_targets", lambda: ["mealie"])
    monkeypatch.setattr(pipeline, "find_linked_recipe",
                        lambda text: page if "chef.example/r" in text else None)
    monkeypatch.setattr(chef, "Chef", Chef)
    reporter = SimpleNamespace(is_cancelled=lambda: False, update=lambda *a, **k: None)

    result = pipeline.run_extraction_pipeline("https://www.youtube.com/watch?v=abc", reporter,
                                              work_dir=str(tmp_path), skip_upload=True)
    assert result.error is None, result.error
    assert asked["with_comments"] is True
    assert seen["creator_comments"] == ["Full recipe https://chef.example/r"]
    assert seen["linked_recipe"] is page
