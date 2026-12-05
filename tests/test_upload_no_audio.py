"""An uploaded video with no audio still becomes a recipe.

Silent clips with text overlays are common. The upload's ffprobe records
whether there is an audio stream; without one the worker skips speech to
text and the recipe comes from the on-screen text, the way a link with no
speech already works. An upload whose audio cannot be transcribed goes the
same way, while a link keeps failing as before.
"""

import json
import os
import shutil
import subprocess
import sys
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, 'ui'))

# The transcriber imports faster-whisper at module level; none of these
# tests may load a model.
sys.modules.setdefault('faster_whisper', MagicMock())

import pipeline  # noqa: E402
import video_upload  # noqa: E402

HAVE_FFMPEG = bool(shutil.which('ffmpeg') and shutil.which('ffprobe'))
needs_ffmpeg = pytest.mark.skipif(not HAVE_FFMPEG, reason='ffmpeg not installed')


def _make_mp4(path, audio):
    sound = ['-f', 'lavfi', '-i', 'sine=duration=2'] if audio else []
    codecs = ['-c:a', 'aac'] if audio else ['-an']
    subprocess.run(['ffmpeg', '-v', 'error', '-y', '-f', 'lavfi', '-i', 'testsrc=size=64x64:rate=5:duration=2',
                    *sound, '-shortest', '-c:v', 'mpeg4', *codecs, str(path)], check=True, capture_output=True)
    return path


class FakeTranscriber:
    """Stands in for transcriber.Transcriber; records what the pipeline asked."""

    calls = []
    transcribe_result = ''

    def __init__(self, path):
        self.path = path

    def transcribe(self):
        FakeTranscriber.calls.append('transcribe')
        result = FakeTranscriber.transcribe_result
        if isinstance(result, Exception):
            raise result
        return result

    def extract_visual_text(self):
        FakeTranscriber.calls.append('visual')
        return '200g flour\n2 eggs\nMix and bake 20 minutes'


@pytest.fixture
def fake_pipeline(tmp_path, monkeypatch):
    """The pipeline with its downloads, models and targets stubbed out."""
    FakeTranscriber.calls = []
    FakeTranscriber.transcribe_result = ''
    seen = {}

    class Chef:
        def __init__(self, **kw):
            seen.update(kw)

        def create_recipe(self):
            return {'name': 'Cake', 'url': seen['source_url'], 'recipeIngredients': ['200g flour']}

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
    monkeypatch.setattr(chef, 'Chef', Chef)
    messages = []
    reporter = SimpleNamespace(is_cancelled=lambda: False,
                               update=lambda stage, message, *a, **k: messages.append((stage, message)))
    return SimpleNamespace(seen=seen, messages=messages, reporter=reporter, work_dir=tmp_path)


def _local(work_dir, has_audio):
    os.makedirs(work_dir / 'upload_x', exist_ok=True)
    return pipeline.LocalVideo(path=str(work_dir / 'upload_x' / 'upload_x.mkv'), vid_id='upload_x',
                               title='Cake', description='', has_audio=has_audio)


def _run(fx, url='', local=None):
    return pipeline.run_extraction_pipeline(url, fx.reporter, work_dir=str(fx.work_dir),
                                            skip_upload=True, local_video=local)


def test_an_upload_without_audio_takes_the_vision_path(fake_pipeline):
    result = _run(fake_pipeline, local=_local(fake_pipeline.work_dir, has_audio=False))
    assert result.error is None, result.error
    assert result.recipe_data['name'] == 'Cake'
    assert FakeTranscriber.calls == ['visual']  # never asked to transcribe
    assert fake_pipeline.seen['transcription'] == ''
    assert '200g flour' in fake_pipeline.seen['visual_text']
    assert ('transcribe', 'No audio; reading the on-screen text') in fake_pipeline.messages
    assert not os.path.exists(fake_pipeline.work_dir / 'upload_x' / 'transcription.txt')


@pytest.mark.parametrize('has_audio', [True, None])
def test_an_upload_whose_audio_cannot_be_read_still_makes_a_recipe(fake_pipeline, has_audio):
    FakeTranscriber.transcribe_result = RuntimeError('ffmpeg audio extraction failed (exit 1)')
    result = _run(fake_pipeline, local=_local(fake_pipeline.work_dir, has_audio=has_audio))
    assert result.error is None, result.error
    assert FakeTranscriber.calls == ['transcribe', 'visual']
    assert fake_pipeline.seen['transcription'] == ''
    assert '200g flour' in fake_pipeline.seen['visual_text']
    # No empty cache, so a later run with readable audio transcribes again.
    assert not os.path.exists(fake_pipeline.work_dir / 'upload_x' / 'transcription.txt')


def test_an_upload_with_silent_audio_uses_the_empty_transcript(fake_pipeline):
    result = _run(fake_pipeline, local=_local(fake_pipeline.work_dir, has_audio=True))
    assert result.error is None, result.error
    assert FakeTranscriber.calls == ['transcribe', 'visual']
    assert fake_pipeline.seen['transcription'] == ''


def test_a_link_without_audio_behaves_as_before(fake_pipeline):
    # Transcriber.transcribe returns '' when the file has no audio stream.
    result = _run(fake_pipeline, url='https://www.youtube.com/watch?v=abc')
    assert result.error is None, result.error
    assert FakeTranscriber.calls == ['transcribe', 'visual']
    assert fake_pipeline.seen['transcription'] == ''
    assert fake_pipeline.seen['source_url'] == 'https://www.youtube.com/watch?v=abc'
    assert ('transcribe', 'Audio transcribed') in fake_pipeline.messages


def test_a_link_whose_transcription_fails_still_fails(fake_pipeline):
    FakeTranscriber.transcribe_result = RuntimeError('ffmpeg audio extraction failed (exit 1)')
    result = _run(fake_pipeline, url='https://www.youtube.com/watch?v=abc')
    assert result.error and 'ffmpeg audio extraction failed' in result.error
    assert FakeTranscriber.calls == ['transcribe']


@needs_ffmpeg
def test_probe_reports_the_audio_stream(tmp_path):
    silent = video_upload.probe(str(_make_mp4(tmp_path / 'silent.mp4', audio=False)), 'mov')
    sound = video_upload.probe(str(_make_mp4(tmp_path / 'sound.mp4', audio=True)), 'mov')
    assert (silent.has_audio, sound.has_audio) == (False, True)
    assert silent.duration > 0 and sound.duration > 0


@needs_ffmpeg
def test_a_silent_upload_reaches_the_pipeline_marked_silent(tmp_path, monkeypatch):
    monkeypatch.setattr(video_upload, 'DATA_DIR', str(tmp_path))
    src = _make_mp4(tmp_path / 'in.mp4', audio=False)
    part = tmp_path / 'recv.part'
    shutil.copy(src, part)
    received = video_upload.Received(path=str(part), demuxer='mov', title='Cake', text='', size=part.stat().st_size)
    url = video_upload.store(received, 'cook', video_upload.probe(str(part), 'mov'))
    token = url.split(':', 1)[1]
    with open(tmp_path / 'uploads' / f'{token}.json', encoding='utf-8') as fh:
        assert json.load(fh)['has_audio'] is False

    seen = {}

    def fake_run(url_arg, reporter, *, work_dir, local_video, **kw):
        seen['local'] = local_video
        return pipeline.PipelineResult(error='cancelled')

    monkeypatch.setattr(pipeline, 'run_extraction_pipeline', fake_run)
    video_upload.run_job({'url': url, 'user_id': 'cook'}, None, work_dir=str(tmp_path / 'work'))
    assert seen['local'].has_audio is False


@needs_ffmpeg
def test_the_real_transcriber_returns_nothing_for_a_silent_remux(tmp_path, monkeypatch):
    """The remuxed upload has no audio track; transcribe() must not reach Whisper."""
    import transcriber
    monkeypatch.setattr(transcriber, 'config', SimpleNamespace(TRANSCRIPTION_MODE='local', WHISPER_MODEL='tiny'))
    src = _make_mp4(tmp_path / 'in.mp4', audio=False)
    out = tmp_path / 'x.mkv'
    subprocess.run(['ffmpeg', '-v', 'error', '-y', '-i', str(src), '-map', '0:v:0', '-map', '0:a:0?',
                    '-c', 'copy', str(out)], check=True, capture_output=True)
    t = transcriber.Transcriber(str(out))
    t._load_model = MagicMock(side_effect=AssertionError('whisper loaded'))
    assert t.transcribe() == ''
