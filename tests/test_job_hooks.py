"""Extension hooks around imports: job.admit, job.measured (the pipeline gate), job.ended."""

import os
import sys
from types import SimpleNamespace

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, 'ui'))

import pytest  # noqa: E402

import pipeline  # noqa: E402
from app_harness import result, run  # noqa: E402
from extensions import Hooks, JobRefused  # noqa: E402

_ENV = {
    'AUTH_MODE': 'local',
    'KITCHEN_BACKFILL': 'false',
    'JWT_SECRET_KEY': 'test-only-signing-key-of-adequate-length-0123456789',
}

_SETUP = """
    import io, database, mobile_auth, passwords, extensions, video_upload
    import app as app_module
    from app import app

    app.config['TESTING'] = True
    database.claim_first_local_admin('admin', passwords.hash_password('a properly long passphrase'))
    user = database.get_user('admin')
    headers = {'Authorization': 'Bearer ' + mobile_auth.start_family('admin', user_id=user['id'])['access_token']}
    started = []
    app_module.get_job_manager().start_job = lambda job_id, *a, **k: started.append(job_id)
    client = app.test_client()
    events = []
"""


def test_notify_survives_a_failing_callback():
    registry, seen = Hooks(), []

    def broken(**kw):
        raise RuntimeError('boom')

    registry.on('job.ended', broken)
    registry.on('job.ended', lambda **kw: seen.append(kw))
    registry.notify('job.ended', job_id='j', status='failed')
    assert seen == [{'job_id': 'j', 'status': 'failed'}]
    with pytest.raises(RuntimeError):
        registry.emit('job.ended', job_id='j', status='failed')


def test_job_refused_carries_what_a_client_needs():
    exc = JobRefused('Out of credits', code='usage_limit', retry_after=5)
    assert (exc.message, exc.code, exc.status, exc.retry_after) == ('Out of credits', 'usage_limit', 402, 5)


def test_admit_refuses_a_link_with_the_shared_error_shape_and_creates_no_job():
    proc = run(_SETUP + """
    def admit(user, url, kind):
        events.append((user, url, kind))
        if 'blocked' in (url or ''):
            raise extensions.JobRefused('No imports left', code='usage_limit')
    extensions.hooks.on('job.admit', admit)

    ok = client.post('/api/jobs', headers=headers, json={'url': 'https://example.com/r'})
    no = client.post('/api/jobs', headers=headers, json={'url': 'https://blocked.example/x'})
    emit(ok=ok.status_code, no=[no.status_code, no.get_json()], started=len(started),
         events=events, jobs=len(database.get_active_jobs()))
    """, **_ENV)
    out = result(proc)
    assert out['ok'] == 200 and out['started'] == 1 and out['jobs'] == 1
    assert out['no'] == [402, {'error': 'No imports left', 'code': 'usage_limit'}]
    assert out['events'] == [['admin', 'https://example.com/r', 'url'],
                             ['admin', 'https://blocked.example/x', 'url']]


def test_admit_refuses_an_upload_before_its_body_is_read():
    proc = run(_SETUP + """
    def refuse(user, url, kind):
        events.append((url, kind))
        raise extensions.JobRefused('Free import used', code='usage_limit')
    extensions.hooks.on('job.admit', refuse)
    def never(*a, **k):
        raise AssertionError('the body was read')
    video_upload.receive = never

    reply = client.post('/api/jobs/upload', headers=headers, content_type='multipart/form-data',
                        data={'video': (io.BytesIO(b'x' * 100), 'a.mp4', 'video/mp4')})
    emit(status=reply.status_code, body=reply.get_json(), events=events)
    """, **_ENV)
    out = result(proc)
    assert out['status'] == 402 and out['body']['code'] == 'usage_limit'
    assert out['events'] == [[None, 'upload']]


def test_job_ended_fires_for_each_terminal_database_write_and_a_bad_callback_does_not_break_it():
    proc = run(_SETUP + """
    def broken(job_id, status):
        raise RuntimeError('extension bug')
    extensions.hooks.on('job.ended', broken)
    extensions.hooks.on('job.ended', lambda job_id, status: events.append(status))

    results = []
    for finish in (database.fail_job, database.cancel_job, database.complete_job):
        job_id = database.create_job('https://example.com/' + finish.__name__, user_id='admin')
        results.append(finish(job_id, 'x') if finish is database.fail_job else finish(job_id))
    missing = database.fail_job('no-such-job', 'x')
    emit(results=results, missing=missing, events=events)
    """, **_ENV)
    out = result(proc)
    assert out['results'] == [True, True, True] and out['missing'] is False
    assert out['events'] == ['failed', 'cancelled', 'completed']


def test_job_ended_fires_when_a_manager_transition_ends_a_job():
    proc = run(_SETUP + """
    extensions.hooks.on('job.ended', lambda job_id, status: events.append((job_id, status)))
    jm = app_module.get_job_manager()
    job_id = database.create_job('https://example.com/x', user_id='admin')
    jm.transition(job_id, 'running', force=True)
    jm.transition(job_id, 'cancelled')
    emit(job_id=job_id, events=events)
    """, **_ENV)
    out = result(proc)
    assert out['events'] == [[out['job_id'], 'cancelled']]


# ----- the pipeline gate -----

class _Transcriber:
    def __init__(self, path):
        pass

    def _get_video_duration(self):
        return 45.0

    def transcribe(self):
        raise AssertionError('transcribed a refused video')


@pytest.fixture
def stubbed(monkeypatch, tmp_path):
    calls = SimpleNamespace(info=0, download=0, fetch=0)
    info = {'description': '', 'title': 'Cake', 'duration': 42}

    class Downloader:
        def __init__(self, url):
            pass

        def _get_info(self, with_comments=False):
            calls.info += 1
            return dict(info)

        def _download_video(self):
            calls.download += 1
            return 'abc', str(tmp_path / 'abc.mp4')

    def fetch(url):
        calls.fetch += 1
        raise RuntimeError('fetch reached')

    monkeypatch.setattr(pipeline, 'assert_public_http_url', lambda url: url)
    monkeypatch.setattr(pipeline, 'config', SimpleNamespace(
        CREATOR_COMMENTS_ENABLED=False, reload=lambda: None, TARGET_LANGUAGE='',
        TRANSCRIPTION_MODE='local', CONFIRM_BEFORE_UPLOAD=False))
    monkeypatch.setattr(pipeline, 'VideoDownloader', Downloader)
    monkeypatch.setattr(pipeline, 'Transcriber', _Transcriber)
    monkeypatch.setattr(pipeline, 'fetch_web_recipe', fetch)
    reporter = SimpleNamespace(is_cancelled=lambda: False, update=lambda *a, **k: None)
    return calls, info, reporter


def test_gate_sees_the_reported_length_and_stops_before_the_download(stubbed):
    calls, info, reporter = stubbed
    seen = []

    def gate(kind, seconds):
        seen.append((kind, seconds))
        return 'Free imports are limited to 60 seconds'

    outcome = pipeline.run_extraction_pipeline('https://example.com/v', reporter, gate=gate)
    assert outcome.error == 'Free imports are limited to 60 seconds'
    assert seen == [('video', 42.0)]
    assert (calls.info, calls.download) == (1, 0)


@pytest.mark.parametrize('duration', [None, 0, -5, True, 'long'])
def test_an_unknown_length_reaches_the_gate_as_none(stubbed, duration):
    calls, info, reporter = stubbed
    info['duration'] = duration
    seen = []
    pipeline.run_extraction_pipeline('https://example.com/v', reporter,
                                     gate=lambda kind, seconds: seen.append(seconds) or 'stop')
    assert seen == [None]


def test_a_gate_that_allows_changes_nothing(stubbed):
    calls, info, reporter = stubbed
    gate_calls = []
    pipeline.run_extraction_pipeline('https://example.com/v', reporter,
                                     gate=lambda kind, seconds: gate_calls.append(kind))
    assert gate_calls == ['video'] and calls.download == 1


def test_gate_for_an_uploaded_file_measures_it_with_ffprobe(stubbed):
    calls, info, reporter = stubbed
    local = pipeline.LocalVideo(path='/tmp/none.mp4', vid_id='abc', title='t', description='')
    seen = []
    outcome = pipeline.run_extraction_pipeline(
        '', reporter, local_video=local, gate=lambda kind, seconds: seen.append((kind, seconds)) or 'no')
    assert outcome.error == 'no' and seen == [('video', 45.0)]


def test_gate_for_a_web_page_runs_before_the_fetch(stubbed):
    calls, info, reporter = stubbed
    seen = []
    outcome = pipeline.run_web_recipe_pipeline(
        'https://example.com/recipe', reporter, gate=lambda kind, seconds: seen.append((kind, seconds)) or 'no')
    assert outcome.error == 'no' and seen == [('page', None)] and calls.fetch == 0


def test_without_a_gate_the_pipeline_is_unchanged(stubbed):
    calls, info, reporter = stubbed
    outcome = pipeline.run_extraction_pipeline('https://example.com/v', reporter)
    assert 'transcribed a refused video' in outcome.error  # got as far as the stub transcriber
    assert calls.download == 1
