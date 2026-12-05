"""Recipes from an uploaded video say so, with the file's name for reference.

The upload keeps a sanitized copy of the client's file name (display only,
never a path). The pipeline marks the recipe as coming from an uploaded
video; the library stores source_kind 'upload' and the file name in a
nullable column, and keeps both out of schema_json, exports and public
share links.
"""

import json
import os
import sys
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, 'ui'))
sys.modules.setdefault('faster_whisper', MagicMock())

import pipeline  # noqa: E402
import video_upload  # noqa: E402
from kitchen import db, images  # noqa: E402


@pytest.mark.parametrize('raw, shown', [
    ('IMG_1234.MOV', 'IMG_1234.MOV'),
    ('../../etc/passwd.mp4', 'passwd.mp4'),
    ('C:\\Users\\me\\Videos\\pasta.mp4', 'pasta.mp4'),
    ('evil\u202egpj.mp4', 'evilgpj.mp4'),          # bidi override removed
    ('a\x00b\r\nc\tד.mp4', 'abcד.mp4'),             # control characters removed
    ('  two   spaces .mp4 ', 'two spaces .mp4'),
    ('x' * 500 + '.mp4', 'x' * 200),
    (None, ''),
    ('dir/', ''),
])
def test_display_file_name(raw, shown):
    assert video_upload.display_file_name(raw) == shown


def test_the_file_name_reaches_the_pipeline_and_titles_the_job(tmp_path, monkeypatch):
    monkeypatch.setattr(video_upload, 'DATA_DIR', str(tmp_path))
    part = tmp_path / 'recv.part'
    part.write_bytes(b'x')
    received = video_upload.Received(path=str(part), demuxer='mov', title='', text='', size=1,
                                     file_name='pasta night.mp4')
    url = video_upload.store(received, 'cook')
    token = url.split(':', 1)[1]
    with open(tmp_path / 'uploads' / f'{token}.json', encoding='utf-8') as fh:
        assert json.load(fh)['file_name'] == 'pasta night.mp4'

    seen = {}
    monkeypatch.setattr(video_upload, 'prepare', lambda u, user, work: (
        'upload_' + token, str(tmp_path / 'x.mkv'),
        {'title': '', 'text': '', 'file_name': 'pasta\u202e night.mp4'}))
    monkeypatch.setattr(pipeline, 'run_extraction_pipeline',
                        lambda u, r, *, work_dir, local_video, **kw: seen.update(local=local_video))
    video_upload.run_job({'url': url, 'user_id': 'cook'}, None, work_dir=str(tmp_path))
    # Sanitized again on the way out: the sidecar is only as safe as its writer.
    assert seen['local'].file_name == 'pasta night.mp4'
    assert seen['local'].title == 'pasta night.mp4'


def test_the_pipeline_marks_an_upload(tmp_path, monkeypatch):
    import chef

    class Transcriber:
        def __init__(self, path):
            pass

        def transcribe(self):
            return 'two eggs'

        def extract_visual_text(self):
            return ''

    class Chef:
        def __init__(self, **kw):
            pass

        def create_recipe(self):
            return {'name': 'Eggs', 'url': '', 'recipeIngredients': ['2 eggs']}

    monkeypatch.setattr(pipeline, 'config', SimpleNamespace(
        CREATOR_COMMENTS_ENABLED=False,
        reload=lambda: None, TARGET_LANGUAGE='', TRANSCRIPTION_MODE='local', CONFIRM_BEFORE_UPLOAD=False))
    monkeypatch.setattr(pipeline, 'Transcriber', Transcriber)
    monkeypatch.setattr(pipeline, 'extract_dish_image_candidates', lambda path: {})
    monkeypatch.setattr(pipeline, 'get_enabled_targets', lambda: ['library'])
    monkeypatch.setattr(pipeline, 'find_linked_recipe', lambda text: None)
    monkeypatch.setattr(chef, 'Chef', Chef)
    os.makedirs(tmp_path / 'upload_x', exist_ok=True)
    local = pipeline.LocalVideo(path=str(tmp_path / 'upload_x' / 'v.mkv'), vid_id='upload_x', title='Eggs',
                                description='', has_audio=True, file_name='eggs.mp4')
    reporter = SimpleNamespace(is_cancelled=lambda: False, update=lambda *a, **k: None)
    result = pipeline.run_extraction_pipeline('', reporter, work_dir=str(tmp_path), skip_upload=True,
                                              local_video=local)
    assert result.error is None, result.error
    assert result.recipe_data['uploadedVideo'] == {'fileName': 'eggs.mp4'}


@pytest.fixture
def kitchen(tmp_path, monkeypatch):
    monkeypatch.setattr(db, 'DB_FILE', str(tmp_path / 'test.db'))
    monkeypatch.setattr(db, 'IMAGES_DIR', str(tmp_path / 'images'))
    monkeypatch.setattr(images, 'IMAGES_DIR', str(tmp_path / 'images'))
    monkeypatch.setattr(db, '_initialized_for', None)
    db.migrate()
    return tmp_path


def _uploaded(file_name='IMG_1234.MOV'):
    return {'name': 'Shakshuka', 'url': '', 'recipeIngredient': ['4 eggs'],
            'recipeInstructions': ['Cook.'], 'video': {'@type': 'VideoObject', 'url': ''},
            'uploadedVideo': {'fileName': file_name}}


def test_the_library_stores_an_upload_as_its_own_source(kitchen):
    from kitchen.library import save_pipeline_recipe
    from kitchen.recipes import get_recipe, recipe_to_schema

    rid = save_pipeline_recipe(_uploaded(), None)
    got = get_recipe(rid)
    assert (got['source_kind'], got['source_file_name'], got['source_url']) == ('upload', 'IMG_1234.MOV', '')
    with db.connect() as conn:
        stored = json.loads(conn.execute('SELECT schema_json FROM recipes WHERE id = ?', (rid,)).fetchone()[0])
    assert 'uploadedVideo' not in stored
    assert 'IMG_1234' not in json.dumps(recipe_to_schema(rid))

    # Two uploads never merge into one recipe (they have no source URL).
    assert save_pipeline_recipe(_uploaded('other.mp4'), None) != rid


def test_an_upload_without_a_file_name_and_other_sources(kitchen):
    from kitchen.library import save_pipeline_recipe
    from kitchen.recipes import get_recipe

    got = get_recipe(save_pipeline_recipe(_uploaded(''), None))
    assert (got['source_kind'], got['source_file_name']) == ('upload', None)
    web = {'name': 'Soup', 'url': 'https://example.com/soup', 'recipeIngredient': ['water'],
           'recipeInstructions': ['Boil.']}
    got = get_recipe(save_pipeline_recipe(web, None))
    assert (got['source_kind'], got['source_file_name']) == ('web', None)


def test_public_share_leaves_the_file_name_out(kitchen):
    from flask import Flask
    from kitchen import public_api, tokens
    from kitchen.library import save_pipeline_recipe

    rid = save_pipeline_recipe(_uploaded(), None)
    token = tokens.create_share_link(rid, 'cook')
    app = Flask(__name__)
    app.register_blueprint(public_api.bp)
    resp = app.test_client().get(f'/api/public/share/{token}')
    assert resp.status_code == 200 and resp.get_json()['name'] == 'Shakshuka'
    assert 'IMG_1234' not in resp.get_data(as_text=True)
