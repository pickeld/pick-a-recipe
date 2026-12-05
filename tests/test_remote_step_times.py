"""Remote transcription keeps segment timestamps where the provider gives them.

The real OpenAI SDK talks to a mocked HTTP transport, so the request it sends
(response_format, timestamp_granularities) and the answer it parses are the
ones a gateway would see. No network.
"""

import json
import os
import sys
from types import SimpleNamespace
from unittest import mock
from unittest.mock import MagicMock, PropertyMock

import openai
import pytest

try:  # openai 3.x ships on httpx2; older releases on httpx.
    import httpx2 as httpx
except ImportError:  # pragma: no cover
    import httpx

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

sys.modules.setdefault('faster_whisper', MagicMock())

import ai_providers  # noqa: E402
from ai_providers import (  # noqa: E402
    ANTHROPIC, GEMINI, OPENAI, OPENAI_COMPATIBLE, SEGMENTS_NO, SEGMENTS_TRY, SEGMENTS_YES,
    AiProvider, AiSession, remote_segments, segment_support, transcribe_audio,
    transcribe_audio_timed,
)
from transcriber import Transcriber  # noqa: E402

OPENAI_PROVIDER = AiProvider(id='oa', name='OpenAI', api_type=OPENAI, api_key='k', model='whisper-1')
GROQ = AiProvider(id='groq', name='Groq', api_type=OPENAI_COMPATIBLE, api_key='k',
                  base_url='https://api.groq.com/openai/v1', model='whisper-large-v3')

VERBOSE = {
    'task': 'transcribe', 'language': 'english', 'duration': 70.0, 'text': 'Boil water. Add pasta.',
    'segments': [
        {'id': 0, 'start': 0.0, 'end': 3.2, 'text': ' Boil water.'},
        {'id': 1, 'start': 3.2, 'end': 4.0, 'text': ' '},
        {'id': 2, 'start': 65.437, 'end': 70.0, 'text': ' Add pasta.'},
    ],
}


@pytest.fixture(autouse=True)
def fresh_memory():
    ai_providers._PLAIN_ONLY.clear()
    yield
    ai_providers._PLAIN_ONLY.clear()


@pytest.fixture
def audio(tmp_path):
    path = tmp_path / 'audio.mp3'
    path.write_bytes(b'ID3 not really audio')
    return str(path)


class Gateway:
    """A transcription endpoint that records each request's form fields."""

    def __init__(self, *answers):
        self.answers = list(answers)
        self.requests: list[bytes] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        assert request.url.path.endswith('/audio/transcriptions')
        self.requests.append(request.read())
        status, body = self.answers.pop(0)
        if isinstance(body, str):
            return httpx.Response(status, text=body, headers={'content-type': 'text/plain'})
        return httpx.Response(status, json=body)

    def timed(self, n):
        body = self.requests[n]
        return b'verbose_json' in body and b'timestamp_granularities[]' in body

    def connect(self):
        client = openai.OpenAI(
            api_key='k', base_url='https://gateway.invalid/v1', max_retries=0,
            http_client=httpx.Client(transport=httpx.MockTransport(self.handler)),
        )
        return mock.patch.object(AiSession, 'client', new_callable=PropertyMock, return_value=client)


# ===== Which providers and models are asked for timestamps =====

@pytest.mark.parametrize('provider, model, expected', [
    (OPENAI_PROVIDER, 'whisper-1', SEGMENTS_YES),
    (GROQ, 'whisper-large-v3-turbo', SEGMENTS_YES),
    (GROQ, 'distil-whisper-large-v3-en', SEGMENTS_YES),
    (GROQ, 'openai/Whisper-1', SEGMENTS_YES),
    (OPENAI_PROVIDER, 'gpt-4o-transcribe', SEGMENTS_NO),
    (OPENAI_PROVIDER, 'gpt-4o-mini-transcribe', SEGMENTS_NO),
    (GROQ, 'voxtral-mini-latest', SEGMENTS_TRY),
    (AiProvider(id='g', name='G', api_type=GEMINI), 'whisper-1', SEGMENTS_NO),
    (AiProvider(id='a', name='A', api_type=ANTHROPIC), 'whisper-1', SEGMENTS_NO),
])
def test_segment_support_per_dialect_and_model(provider, model, expected):
    assert segment_support(provider, model) == expected


# ===== Requests and answers =====

def test_whisper_asks_for_verbose_json_and_keeps_the_segments(audio):
    gw = Gateway((200, VERBOSE))
    with gw.connect():
        text, segments = transcribe_audio_timed(OPENAI_PROVIDER, audio, model='whisper-1', language='en')
    assert gw.timed(0) and b'name="language"' in gw.requests[0]
    assert text == 'Boil water. Add pasta.'
    assert segments == [{'start': 0.0, 'text': 'Boil water.'}, {'start': 65.44, 'text': 'Add pasta.'}]


def test_transcribe_audio_still_returns_plain_text(audio):
    gw = Gateway((200, VERBOSE))
    with gw.connect():
        assert transcribe_audio(GROQ, audio, model='whisper-large-v3') == 'Boil water. Add pasta.'


def test_a_json_only_model_takes_the_plain_request(audio):
    gw = Gateway((200, {'text': 'Boil water.'}))
    with gw.connect():
        assert transcribe_audio_timed(OPENAI_PROVIDER, audio, model='gpt-4o-transcribe') == ('Boil water.', None)
    assert len(gw.requests) == 1 and not gw.timed(0)
    assert b'response_format' not in gw.requests[0]


def test_a_refused_timestamp_request_falls_back_once_and_is_remembered(audio):
    refusal = {'error': {'message': "response_format 'verbose_json' is not supported", 'type': 'invalid_request_error'}}
    gw = Gateway((400, refusal), (200, {'text': 'Boil water.'}), (200, {'text': 'Again.'}))
    with gw.connect():
        assert transcribe_audio_timed(GROQ, audio, model='voxtral-mini-latest') == ('Boil water.', None)
        assert gw.timed(0) and not gw.timed(1)
        # The next job in this process goes straight to the plain request.
        assert transcribe_audio_timed(GROQ, audio, model='voxtral-mini-latest') == ('Again.', None)
    assert len(gw.requests) == 3 and not gw.timed(2)
    assert ai_providers._PLAIN_ONLY == {('groq', 'https://api.groq.com/openai/v1', 'voxtral-mini-latest')}


def test_a_refusal_that_the_plain_request_shares_is_raised_and_not_remembered(audio):
    too_big = {'error': {'message': 'file too large', 'type': 'invalid_request_error'}}
    gw = Gateway((400, too_big), (400, too_big))
    with gw.connect(), pytest.raises(openai.BadRequestError):
        transcribe_audio_timed(GROQ, audio, model='whisper-large-v3')
    assert ai_providers._PLAIN_ONLY == set()


def test_a_server_error_is_not_retried(audio):
    gw = Gateway((500, {'error': {'message': 'down'}}))
    with gw.connect(), pytest.raises(openai.InternalServerError):
        transcribe_audio_timed(GROQ, audio, model='whisper-large-v3')
    assert len(gw.requests) == 1 and ai_providers._PLAIN_ONLY == set()


def test_a_text_answer_to_the_timed_request_means_no_segments(audio):
    gw = Gateway((200, 'Boil water.'))
    with gw.connect():
        assert transcribe_audio_timed(GROQ, audio, model='voxtral-mini-latest') == ('Boil water.', None)


@pytest.mark.parametrize('segments', [
    None, [], 'nope', [{'start': 'zero', 'text': 'a'}], [{'start': True, 'text': 'a'}],
    [{'start': -1, 'text': 'a'}], [{'start': float('inf'), 'text': 'a'}], [{'text': 'a'}],
    [{'start': 5, 'text': 'a'}, {'start': 2, 'text': 'b'}], [{'start': 1, 'text': None}],
    ['a string'], [{'start': 1, 'text': '   '}],
])
def test_malformed_segments_mean_no_segments(segments):
    assert remote_segments({'text': 'a', 'segments': segments}) is None


def test_malformed_segments_never_fail_the_job(audio):
    gw = Gateway((200, {'text': 'Boil water.', 'segments': [{'start': 'x', 'text': 1}]}))
    with gw.connect():
        assert transcribe_audio_timed(GROQ, audio, model='whisper-large-v3') == ('Boil water.', None)


def test_transcript_text_is_never_logged(audio, caplog):
    gw = Gateway((200, VERBOSE))
    with gw.connect(), caplog.at_level('DEBUG'):
        transcribe_audio_timed(OPENAI_PROVIDER, audio, model='whisper-1')
    assert 'Boil' not in caplog.text and 'pasta' not in caplog.text


# ===== Transcriber and pipeline =====

def _remote_transcriber(monkeypatch, answer):
    monkeypatch.setattr('transcriber.config', SimpleNamespace(
        TRANSCRIPTION_MODE='provider', TRANSCRIPTION_MODEL='whisper-1', WHISPER_MODEL='base', TARGET_LANGUAGE=''))
    monkeypatch.setattr(ai_providers, 'transcription_provider', lambda: OPENAI_PROVIDER)
    t = Transcriber('/tmp/no-such-video.mp4')
    t._extract_audio = MagicMock(return_value='/tmp/no-such-audio.wav')
    t._transcribe_locally = MagicMock(side_effect=AssertionError('local Whisper must not run'))
    monkeypatch.setattr(ai_providers, 'transcribe_audio_timed', MagicMock(return_value=answer))
    return t


def test_transcriber_exposes_remote_segments(monkeypatch):
    segs = [{'start': 0.0, 'text': 'Boil water.'}, {'start': 65.44, 'text': 'Add pasta.'}]
    t = _remote_transcriber(monkeypatch, ('Boil water. Add pasta.', segs))
    t.segments = [{'start': 9, 'text': 'left over from an earlier run'}]
    assert t.transcribe() == 'Boil water. Add pasta.'
    assert t.segments == segs


def test_transcriber_remote_without_segments_clears_them(monkeypatch):
    t = _remote_transcriber(monkeypatch, ('Boil water.', None))
    t.segments = [{'start': 9, 'text': 'left over from an earlier run'}]
    assert t.transcribe() == 'Boil water.'
    assert t.segments is None


def test_pipeline_gets_segments_from_a_remote_run(tmp_path, monkeypatch, audio):
    """Remote segments travel the same path as Whisper's: cache file and Chef."""
    import chef
    import pipeline

    seen = {}
    gw = Gateway((200, VERBOSE))

    class FakeChef:
        def __init__(self, **kw):
            seen.update(kw)

        def create_recipe(self):
            return {'name': 'Pasta', 'url': 'https://www.youtube.com/watch?v=abcdefghijk',
                    'recipeIngredients': ['200g pasta']}

    class Downloader:
        def __init__(self, url):
            pass

        def _get_info(self, with_comments=False):
            return {'description': '', 'title': 'Pasta'}

        def _download_video(self):
            os.makedirs(tmp_path / 'abc', exist_ok=True)
            return 'abc', str(tmp_path / 'abc' / 'abc.mp4')

    monkeypatch.setattr('transcriber.config', SimpleNamespace(
        TRANSCRIPTION_MODE='provider', TRANSCRIPTION_MODEL='whisper-1', WHISPER_MODEL='base', TARGET_LANGUAGE=''))
    monkeypatch.setattr(ai_providers, 'transcription_provider', lambda: OPENAI_PROVIDER)
    monkeypatch.setattr(Transcriber, '_extract_audio', lambda self, overwrite=False: audio)
    monkeypatch.setattr(Transcriber, '_get_video_duration', lambda self: 70.0)
    monkeypatch.setattr(Transcriber, '_transcribe_locally',
                        MagicMock(side_effect=AssertionError('local Whisper must not run')))
    monkeypatch.setattr(Transcriber, 'extract_visual_text', lambda self: '')
    monkeypatch.setattr(pipeline, 'assert_public_http_url', lambda url: url)
    monkeypatch.setattr(pipeline, 'config', SimpleNamespace(
        CREATOR_COMMENTS_ENABLED=False,
        reload=lambda: None, TARGET_LANGUAGE='', TRANSCRIPTION_MODE='provider', CONFIRM_BEFORE_UPLOAD=False))
    monkeypatch.setattr(pipeline, 'VideoDownloader', Downloader)
    monkeypatch.setattr(pipeline, 'extract_dish_image_candidates', lambda path: {})
    monkeypatch.setattr(pipeline, 'get_enabled_targets', lambda: ['mealie'])
    monkeypatch.setattr(pipeline, 'find_linked_recipe', lambda text: None)
    monkeypatch.setattr(chef, 'Chef', FakeChef)
    reporter = SimpleNamespace(is_cancelled=lambda: False, update=lambda *a, **k: None)

    with gw.connect():
        result = pipeline.run_extraction_pipeline(
            'https://www.youtube.com/watch?v=abcdefghijk', reporter,
            work_dir=str(tmp_path), skip_upload=True)
    assert result.error is None, result.error
    expected = [{'start': 0.0, 'text': 'Boil water.'}, {'start': 65.44, 'text': 'Add pasta.'}]
    assert seen['segments'] == expected
    assert seen['duration_s'] == 70.0
    with open(tmp_path / 'abc' / 'transcription_segments.json', encoding='utf-8') as f:
        assert json.load(f) == expected
