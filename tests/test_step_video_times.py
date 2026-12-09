"""Each step remembers the second of the source video where it starts.

Local Whisper keeps its segment timings; the recipe model sees the transcript
with [mm:ss] markers and gives each step a start_s; the server keeps only
valid ones. A remote transcript has timings only when its provider returns
segment timestamps (tests/test_remote_step_times.py); otherwise its steps
have none. The time is stored per step and returned as start_s, while the
Tandoor and Mealie payloads, the Schema.org export and the public share stay
as they were.
"""

import copy
import json
import os
import sys
from types import SimpleNamespace
from unittest import mock
from unittest.mock import MagicMock

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

sys.modules.setdefault('faster_whisper', MagicMock())

import nutrition  # noqa: E402
import pipeline  # noqa: E402
from chef import Chef, apply_confirmed_recipe, postprocess_recipe, timed_transcript  # noqa: E402
from config import config, set_config_value  # noqa: E402
from kitchen import db, images  # noqa: E402
from mealie import Mealie  # noqa: E402
from recipe_schema import (  # noqa: E402
    MAX_START_S, bound_step_times, carry_step_times, clean_steps, valid_start_s,
)
from tandoor import Tandoor  # noqa: E402
from transcriber import Transcriber, timed_segments  # noqa: E402

URL = 'https://www.youtube.com/watch?v=abcdefghijk'


# ===== Segment capture =====

def _seg(start, text):
    return SimpleNamespace(start=start, text=text)


def test_whisper_segments_keep_their_start_and_text():
    got = timed_segments([_seg(0.0, ' Hello '), _seg(4.236, ''), _seg(12.5, 'Chop the onion.'),
                          _seg(None, 'no time'), _seg(-3, 'negative'), _seg(float('nan'), 'nan')])
    assert got == [
        {'start': 0.0, 'text': 'Hello'},
        {'start': 12.5, 'text': 'Chop the onion.'},
        {'start': 0.0, 'text': 'no time'},
        {'start': 0.0, 'text': 'negative'},
        {'start': 0.0, 'text': 'nan'},
    ]


def _transcriber(segments):
    t = Transcriber('/tmp/no-such-video.mp4')
    t._extract_audio = MagicMock(return_value='/tmp/no-such-audio.wav')
    t._load_model = MagicMock()
    t.model = MagicMock()
    t.model.transcribe.return_value = (iter(segments), SimpleNamespace(language='en'))
    return t


@pytest.fixture
def local_mode():
    set_config_value('transcription_mode', 'local')
    config.reload()
    yield
    config.reload()


def test_local_whisper_exposes_segments_beside_the_same_text(local_mode):
    t = _transcriber([_seg(0.0, 'Hello.'), _seg(65.4, 'Now fry it.')])
    with mock.patch.object(Transcriber, '_transcribe_with_provider', return_value=None):
        assert t.transcribe() == 'Hello. Now fry it.'
    assert t.segments == [{'start': 0.0, 'text': 'Hello.'}, {'start': 65.4, 'text': 'Now fry it.'}]


def test_remote_transcription_without_timestamps_has_no_segments(local_mode):
    t = _transcriber([_seg(0.0, 'unused')])
    t.segments = [{'start': 1, 'text': 'left over from an earlier run'}]
    with mock.patch.object(Transcriber, '_transcribe_with_provider', return_value='plain text'):
        assert t.transcribe() == 'plain text'
    assert t.segments is None


def test_timed_transcript_marks_each_segment():
    assert timed_transcript([
        {'start': 0.4, 'text': 'Hi'}, {'start': 65.9, 'text': ' Fry  it '},
        {'start': 3725, 'text': 'Done'}, {'start': True, 'text': 'bad'}, {'start': 5, 'text': ''},
    ]) == '[00:00] Hi\n[01:05] Fry it\n[1:02:05] Done'
    assert timed_transcript(None) == ''
    assert timed_transcript([]) == ''


# ===== Validation and clamping =====

@pytest.mark.parametrize('value, duration, expected', [
    (0, None, 0), (65, None, 65), (65.0, None, 65), (MAX_START_S, None, MAX_START_S),
    (MAX_START_S + 1, None, None), (-1, None, None), (-5, None, None), (12.5, None, None),
    (True, None, None), ('12', None, None), (None, None, None), ([3], None, None),
    (90, 90.4, 90), (91, 90.4, None), (5, 0.0, 5),
])
def test_valid_start_s(value, duration, expected):
    assert valid_start_s(value, duration) == expected


def test_clean_steps_keeps_only_valid_starts_and_the_old_shape_without_them():
    steps = clean_steps([
        {'text': 'Boil.', 'start_s': 3},
        {'text': 'Mix.', 'start_s': -1},
        {'text': 'Bake.', 'start_s': 'soon'},
        'Serve.',
    ])
    assert steps == [
        {'@type': 'HowToStep', 'text': 'Boil.', 'start_s': 3},
        {'@type': 'HowToStep', 'text': 'Mix.'},
        {'@type': 'HowToStep', 'text': 'Bake.'},
        {'@type': 'HowToStep', 'text': 'Serve.'},
    ]


def test_bound_step_times_drops_starts_past_the_video_or_without_markers():
    steps = [{'text': 'a', 'start_s': 10}, {'text': 'b', 'start_s': 200}, {'text': 'c'}]
    assert bound_step_times(steps, 120.0, timed=True) == [{'text': 'a', 'start_s': 10}, {'text': 'b'}, {'text': 'c'}]
    assert bound_step_times(steps, None, timed=False) == [{'text': 'a'}, {'text': 'b'}, {'text': 'c'}]


def test_carry_step_times_keeps_unchanged_steps_once():
    stored = [{'text': 'Stir.', 'start_s': 5}, {'text': 'Stir.', 'start_s': 9}, {'text': 'Bake.', 'start_s': 30}]
    edited = [{'text': ' stir. '}, {'text': 'Stir.'}, {'text': 'Stir.'}, {'text': 'Bake it.'}, 'Bake.']
    assert [s.get('start_s') for s in carry_step_times(stored, edited)] == [5, 9, None, None, 30]


# ===== Chef =====

def _extraction(steps):
    return json.dumps({
        'is_recipe': True, 'rejection_reason': '', 'name': 'Pasta', 'description': 'Simple pasta.',
        'datePublished': '2026-12-04T00:00:00Z', 'recipeYield': '2 servings',
        'recipeInstructions': steps,
        'recipeIngredients': [{'food': 'pasta', 'quantity': '200', 'unit': 'g', 'notes': '', 'raw': '200 g pasta',
                               'section': ''}],
    })


MODEL_STEPS = [
    {'text': 'Boil the water.', 'section': '', 'start_s': 4},
    {'text': 'Cook the pasta.', 'section': '', 'start_s': 95},
    {'text': 'Season.', 'section': '', 'start_s': 400},
    {'text': 'Serve.', 'section': '', 'start_s': -1},
]


def _chef(segments, duration=None, steps=MODEL_STEPS):
    with mock.patch('chef.AiSession'):
        chef = Chef(source_url=URL, description='', transcription='Boil. Cook.',
                    segments=segments, duration_s=duration)
    chef._call_llm = MagicMock(return_value=_extraction(steps))
    chef._enrich_yield_and_nutrition = lambda recipe: recipe
    chef._ground_ingredients = lambda recipe: recipe
    return chef


def test_chef_sends_markers_and_keeps_starts_inside_the_video():
    chef = _chef([{'start': 4.2, 'text': 'Boil.'}, {'start': 95, 'text': 'Cook.'}], duration=300.0)
    recipe = chef.create_recipe()
    payload = json.loads(chef._call_llm.call_args.args[1])
    assert payload['audio_transcript'] == '[00:04] Boil.\n[01:35] Cook.'
    assert [s.get('start_s') for s in recipe['recipeInstructions']] == [4, 95, None, None]


def test_chef_without_segments_keeps_the_plain_transcript_and_no_starts():
    chef = _chef(None)
    recipe = chef.create_recipe()
    payload = json.loads(chef._call_llm.call_args.args[1])
    assert payload['audio_transcript'] == 'Boil. Cook.'
    assert all('start_s' not in s for s in recipe['recipeInstructions'])


def test_chef_survives_a_model_that_omits_start_s():
    chef = _chef([{'start': 1, 'text': 'Boil.'}], steps=[{'text': 'Boil.', 'section': ''}])
    recipe = chef.create_recipe()
    assert recipe['recipeInstructions'] == [{'@type': 'HowToStep', 'text': 'Boil.'}]


def test_web_recipe_steps_have_no_start():
    chef = _chef(None)
    recipe = chef.create_recipe_from_web_content(page_text='Boil water. Cook pasta.', source_url='https://e.com/p')
    assert all('start_s' not in s for s in recipe['recipeInstructions'])


def test_preview_confirm_keeps_unchanged_steps_times():
    stored = postprocess_recipe({'name': 'Pasta', 'recipeInstructions': [
        {'text': 'Boil.', 'start_s': 4}, {'text': 'Cook.', 'start_s': 95}]}, URL)
    with mock.patch.object(nutrition, '_lookup_enabled', return_value=False):
        result = apply_confirmed_recipe(stored, {'recipeInstructions': [
            {'text': 'Boil.', 'section': ''}, {'text': 'Cook for 9 minutes.', 'section': ''}]})
    assert [s.get('start_s') for s in result['recipeInstructions']] == [4, None]


# ===== Pipeline =====

class FakeTranscriber:
    result = ''
    segments_result = None

    def __init__(self, path):
        self.segments = None

    def transcribe(self):
        self.segments = FakeTranscriber.segments_result
        return FakeTranscriber.result

    def extract_visual_text(self):
        return ''

    def _get_video_duration(self):
        return 120.0


@pytest.fixture
def fake_pipeline(tmp_path, monkeypatch):
    seen = {}

    class FakeChef:
        def __init__(self, **kw):
            seen.update(kw)

        def create_recipe(self):
            return {'name': 'Cake', 'url': URL, 'recipeIngredients': ['200g flour']}

    class Downloader:
        def __init__(self, url):
            pass

        def _get_info(self, with_comments=False):
            return {'description': '', 'title': 'Cake'}

        def _download_video(self):
            os.makedirs(tmp_path / 'abc', exist_ok=True)
            return 'abc', str(tmp_path / 'abc' / 'abc.mp4')

    import chef
    monkeypatch.setattr(pipeline, 'assert_public_http_url', lambda url: url)
    monkeypatch.setattr(pipeline, 'config', SimpleNamespace(
        CREATOR_COMMENTS_ENABLED=False,
        reload=lambda: None, TARGET_LANGUAGE='', TRANSCRIPTION_MODE='local', CONFIRM_BEFORE_UPLOAD=False))
    monkeypatch.setattr(pipeline, 'VideoDownloader', Downloader)
    monkeypatch.setattr(pipeline, 'Transcriber', FakeTranscriber)
    monkeypatch.setattr(pipeline, 'extract_dish_image_candidates', lambda path: {})
    monkeypatch.setattr(pipeline, 'get_enabled_targets', lambda: ['mealie'])
    monkeypatch.setattr(pipeline, 'find_linked_recipe', lambda text: None)
    monkeypatch.setattr(chef, 'Chef', FakeChef)
    reporter = SimpleNamespace(is_cancelled=lambda: False, update=lambda *a, **k: None)

    def run():
        seen.clear()
        result = pipeline.run_extraction_pipeline(URL, reporter, work_dir=str(tmp_path), skip_upload=True)
        assert result.error is None, result.error
        return seen

    return SimpleNamespace(run=run, dir=tmp_path / 'abc')


def test_pipeline_hands_whisper_segments_and_duration_to_chef_and_caches_them(fake_pipeline):
    FakeTranscriber.result = 'Boil.'
    FakeTranscriber.segments_result = [{'start': 1.0, 'text': 'Boil.'}]
    seen = fake_pipeline.run()
    assert seen['segments'] == [{'start': 1.0, 'text': 'Boil.'}]
    assert seen['duration_s'] == 120.0
    # A second run reads both caches instead of transcribing again.
    FakeTranscriber.segments_result = None
    assert fake_pipeline.run()['segments'] == [{'start': 1.0, 'text': 'Boil.'}]


def test_pipeline_with_a_remote_transcript_passes_no_segments(fake_pipeline):
    FakeTranscriber.result = 'Boil.'
    FakeTranscriber.segments_result = None
    seen = fake_pipeline.run()
    assert seen['segments'] is None and seen['duration_s'] is None
    assert not os.path.exists(fake_pipeline.dir / 'transcription_segments.json')


# ===== Storage and exports =====

@pytest.fixture
def kitchen(tmp_path, monkeypatch):
    monkeypatch.setattr(db, 'DB_FILE', str(tmp_path / 'test.db'))
    monkeypatch.setattr(db, 'IMAGES_DIR', str(tmp_path / 'images'))
    monkeypatch.setattr(images, 'IMAGES_DIR', str(tmp_path / 'images'))
    monkeypatch.setattr(db, '_initialized_for', None)
    db.migrate()
    with mock.patch.object(nutrition, '_lookup_enabled', return_value=False):
        yield tmp_path


def _recipe(timed):
    steps = [{'text': 'Boil the water.', 'section': 'Pasta', 'start_s': 4},
             {'text': 'Cook the pasta.', 'section': 'Pasta', 'start_s': 95},
             {'text': 'Serve.', 'section': ''}]
    if not timed:
        steps = [{k: v for k, v in s.items() if k != 'start_s'} for s in steps]
    return postprocess_recipe({
        'name': 'Pasta', 'url': URL,
        'recipeIngredients': [{'food': 'pasta', 'quantity': '200', 'unit': 'g', 'notes': '', 'raw': '200 g pasta'}],
        'recipeInstructions': steps,
    }, URL)


def test_start_s_column_is_added_to_recipe_steps(kitchen):
    with db.connect() as conn:
        columns = {r[1]: r[2] for r in conn.execute('PRAGMA table_info(recipe_steps)')}
    assert columns['start_s'] == 'INTEGER'


def test_start_s_round_trips_through_the_library(kitchen):
    from kitchen.library import save_pipeline_recipe
    from kitchen.recipes import get_recipe, update_recipe

    rid = save_pipeline_recipe(_recipe(timed=True), None)
    assert [s['start_s'] for s in get_recipe(rid)['steps']] == [4, 95, None]

    # The editor sends text and section only: unchanged steps keep their time.
    update_recipe(rid, {'steps': [
        {'text': 'Boil the water.', 'section': 'Pasta'},
        {'text': 'Cook the pasta for 9 minutes.', 'section': 'Pasta'},
        {'text': 'Serve.', 'section': ''},
    ]})
    assert [s['start_s'] for s in get_recipe(rid)['steps']] == [4, None, None]

    # Rewriting steps for an ingredient edit keeps the times too.
    update_recipe(rid, {'ingredients': [{'food': 'pasta', 'quantity': '250', 'unit': 'g'}]})
    assert [s['start_s'] for s in get_recipe(rid)['steps']] == [4, None, None]


def test_recipe_without_times_reads_null(kitchen):
    from kitchen.library import save_pipeline_recipe
    from kitchen.recipes import get_recipe

    rid = save_pipeline_recipe(_recipe(timed=False), None)
    assert [s['start_s'] for s in get_recipe(rid)['steps']] == [None, None, None]


def _exports(recipe):
    from kitchen.library import save_pipeline_recipe
    from kitchen.recipes import recipe_to_schema

    out = {'tandoor': Tandoor.__new__(Tandoor)._to_tandoor_payload(copy.deepcopy(recipe))}
    units = {'g': {'id': 'u-g', 'name': 'g'}}
    foods = {'pasta': {'id': 'f-pasta', 'name': 'pasta'}}
    mealie = Mealie.__new__(Mealie)
    mealie._name = 'Mealie'
    out['mealie'] = mealie._build_update_payload(copy.deepcopy(recipe), {}, units, foods)
    rid = save_pipeline_recipe(copy.deepcopy(recipe), None)
    out['export'] = recipe_to_schema(rid)
    out['export'].pop('datePublished', None)
    return out, rid


def test_exports_are_unchanged_by_step_times(kitchen):
    timed, timed_id = _exports(_recipe(timed=True))
    # Same source URL: the second save replaces the first recipe.
    plain, plain_id = _exports(_recipe(timed=False))
    assert timed_id == plain_id
    assert timed == plain
    assert 'start_s' not in json.dumps(timed)


def test_public_share_has_no_step_times(kitchen):
    import flask

    from kitchen import public_api, tokens
    from kitchen.library import save_pipeline_recipe

    rid = save_pipeline_recipe(_recipe(timed=True), None)
    token = tokens.create_share_link(rid, 'dana')
    app = flask.Flask(__name__)
    app.register_blueprint(public_api.bp)
    body = app.test_client().get(f'/api/public/share/{token}').get_json()
    assert [s['text'] for s in body['steps']] == ['Boil the water.', 'Cook the pasta.', 'Serve.']
    assert all('start_s' not in s for s in body['steps'])
