"""POST /api/jobs/upload: a video file imported like a video link.

The contract is contracts/fixtures/job-upload.v1.json. These tests pin the
size cap while streaming, the type sniff, the ffprobe duration cap, the
forced-demuxer ffmpeg calls, owner binding, and that temp files go on every
path. Tests that need ffmpeg skip without it.
"""

import io
import json
import os
import shutil
import subprocess
import sys
import time

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, 'ui'))

import video_upload  # noqa: E402
from video_upload import UploadRejected, UploadUnavailable  # noqa: E402

FIXTURE = os.path.join(ROOT, 'contracts', 'fixtures', 'job-upload.v1.json')
HAVE_FFMPEG = bool(shutil.which('ffmpeg') and shutil.which('ffprobe'))
needs_ffmpeg = pytest.mark.skipif(not HAVE_FFMPEG, reason='ffmpeg not installed')

MP4_HEAD = b'\x00\x00\x00\x18ftypisom\x00\x00\x02\x00isomiso2'
WEBM_HEAD = b'\x1a\x45\xdf\xa3\x9f\x42\x86\x81\x01'
BOUNDARY = 'testboundary123'


@pytest.fixture
def data_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(video_upload, 'DATA_DIR', str(tmp_path))
    return tmp_path


def _uploads(data_dir):
    return sorted(os.listdir(os.path.join(data_dir, 'uploads')))


def _body(parts):
    """parts: (name, value bytes, filename or None, content type or None)."""
    out = b''
    for name, value, filename, ctype in parts:
        disp = f'form-data; name="{name}"' + (f'; filename="{filename}"' if filename else '')
        out += f'--{BOUNDARY}\r\nContent-Disposition: {disp}\r\n'.encode()
        if ctype:
            out += f'Content-Type: {ctype}\r\n'.encode()
        out += b'\r\n' + value + b'\r\n'
    return out + f'--{BOUNDARY}--\r\n'.encode()


def _receive(body, length='auto'):
    ctype = f'multipart/form-data; boundary={BOUNDARY}'
    return video_upload.receive(io.BytesIO(body), ctype, len(body) if length == 'auto' else length)


def _make_video(path, seconds=2, fmt='mp4'):
    codec = ['-c:v', 'mpeg4', '-c:a', 'aac'] if fmt == 'mp4' else ['-c:v', 'libvpx', '-an']
    audio = ['-f', 'lavfi', '-i', f'sine=duration={seconds}'] if fmt == 'mp4' else []
    subprocess.run(['ffmpeg', '-v', 'error', '-y', '-f', 'lavfi', '-i',
                    f'testsrc=size=64x64:rate=5:duration={seconds}', *audio, '-shortest', *codec, str(path)],
                   check=True, capture_output=True)
    return path


# ===== Receiving =====

def test_receives_the_file_and_fields_never_using_the_file_name_as_a_path(data_dir):
    got = _receive(_body([
        ('title', 'Pasta'.encode(), None, None),
        ('text', 'מתכון #pasta'.encode(), None, None),
        ('video', MP4_HEAD + b'\x00' * 100, '../../etc/passwd.mp4', 'video/mp4'),
    ]))
    assert (got.title, got.text, got.demuxer, got.size) == ('Pasta', 'מתכון #pasta', 'mov', len(MP4_HEAD) + 100)
    assert os.path.dirname(got.path) == os.path.join(data_dir, 'uploads')
    assert os.path.basename(got.path).startswith('recv-') and 'passwd' not in got.path
    assert got.file_name == 'passwd.mp4'  # display only: the last segment, sanitized
    assert open(got.path, 'rb').read().startswith(MP4_HEAD)


def test_webm_and_octet_stream_are_accepted(data_dir):
    got = _receive(_body([('video', WEBM_HEAD + b'x' * 10, 'clip', 'application/octet-stream')]))
    assert got.demuxer == 'matroska'


@pytest.mark.parametrize('head,ctype', [
    (b'\x00\x00\x00\x18ftypheic\x00\x00\x00\x00mif1heic', 'video/mp4'),  # a HEIF photo
    (b'\x00\x00\x00\x18ftypavif\x00\x00\x00\x00avifmif1', 'video/mp4'),
    (b'ffconcat version 1.0\nfile /etc/passwd\n', 'video/mp4'),  # concat playlist
    (b'#EXTM3U\n#EXT-X-TARGETDURATION:1\nhttp://169.254.169.254/x\n', 'video/mp4'),  # HLS
    (b'\x89PNG\r\n\x1a\n' + b'\x00' * 20, 'video/mp4'),
    (MP4_HEAD, 'image/jpeg'),  # declared as an image
    (MP4_HEAD, 'text/html'),
])
def test_type_is_sniffed_not_trusted(data_dir, head, ctype):
    with pytest.raises(UploadRejected) as exc:
        _receive(_body([('video', head + b'\x00' * 50, 'cake.mp4', ctype)]))
    assert (exc.value.status, exc.value.code) == (415, 'unsupported_type')
    assert _uploads(data_dir) == []


def test_size_cap_from_content_length_reads_nothing(data_dir, monkeypatch):
    monkeypatch.setattr(video_upload, 'MAX_BYTES', 1000)

    class Unreadable(io.BytesIO):
        def read(self, *a):
            raise AssertionError('the body must not be read')

    with pytest.raises(UploadRejected) as exc:
        video_upload.receive(Unreadable(), f'multipart/form-data; boundary={BOUNDARY}', 10_000_000)
    assert (exc.value.status, exc.value.code) == (413, 'too_large')


def test_size_cap_while_streaming_without_content_length(data_dir, monkeypatch):
    monkeypatch.setattr(video_upload, 'MAX_BYTES', 100_000)
    reads = []

    class Counting(io.BytesIO):
        def read(self, n=-1):
            reads.append(n)
            return super().read(n)

    body = _body([('video', MP4_HEAD + b'\x00' * 1_000_000, 'big.mp4', 'video/mp4')])
    with pytest.raises(UploadRejected) as exc:
        video_upload.receive(Counting(body), f'multipart/form-data; boundary={BOUNDARY}', None)
    assert (exc.value.status, exc.value.code) == (413, 'too_large')
    assert all(n == video_upload._CHUNK for n in reads)
    assert len(reads) * video_upload._CHUNK < 300_000  # stopped early, not after the whole body
    assert _uploads(data_dir) == []


@pytest.mark.parametrize('parts,status', [
    ([('title', b'x', None, None)], 400),  # no file
    ([('video', b'', 'a.mp4', 'video/mp4')], 400),  # empty
    ([('video', MP4_HEAD, 'a.mp4', 'video/mp4'), ('video', MP4_HEAD, 'b.mp4', 'video/mp4')], 400),
    ([('photo', MP4_HEAD, 'a.mp4', 'video/mp4')], 400),  # wrong field
    ([('title', b'x' * 2000, None, None), ('video', MP4_HEAD, 'a.mp4', 'video/mp4')], 413),
    ([('text', b'\xff\xfe', None, None), ('video', MP4_HEAD, 'a.mp4', 'video/mp4')], 400),
])
def test_malformed_forms_are_refused_and_leave_nothing(data_dir, parts, status):
    with pytest.raises(UploadRejected) as exc:
        _receive(_body(parts))
    assert exc.value.status == status
    assert _uploads(data_dir) == []


def test_truncated_body_and_non_multipart(data_dir):
    body = _body([('video', MP4_HEAD + b'\x00' * 100, 'a.mp4', 'video/mp4')])
    with pytest.raises(UploadRejected) as exc:
        _receive(body[:-30], length=None)
    assert exc.value.status == 400
    with pytest.raises(UploadRejected) as exc:
        video_upload.receive(io.BytesIO(b'{}'), 'application/json', 2)
    assert exc.value.status == 400
    assert _uploads(data_dir) == []


def test_concurrent_receives_are_bounded(data_dir, monkeypatch):
    sem = video_upload.threading.BoundedSemaphore(1)
    monkeypatch.setattr(video_upload, '_RECEIVING', sem)
    sem.acquire()
    with pytest.raises(UploadRejected) as exc:
        _receive(_body([('video', MP4_HEAD, 'a.mp4', 'video/mp4')]))
    assert (exc.value.status, exc.value.code, exc.value.retry_after) == (503, 'busy', 30)


# ===== ffprobe and ffmpeg =====

def test_ffmpeg_inputs_pin_the_demuxer_and_file_protocol():
    args = video_upload._ffmpeg_input('mov', 'x/y.video')
    assert args[:4] == ['-protocol_whitelist', 'file', '-f', 'mov']
    assert ['-enable_drefs', '0'] == args[4:6]
    assert args[-2] == '-i' and args[-1].startswith('file:/')
    with pytest.raises(ValueError):
        video_upload._ffmpeg_input('concat', 'x')
    with pytest.raises(ValueError):
        video_upload._ffmpeg_input('hls', 'x')


@needs_ffmpeg
def test_probe_reads_duration_and_caps_it(tmp_path, monkeypatch):
    mp4 = _make_video(tmp_path / 'a.mp4', seconds=2)
    assert 1.5 < video_upload.probe(str(mp4), 'mov').duration < 2.5
    monkeypatch.setattr(video_upload, 'MAX_SECONDS', 1)
    with pytest.raises(UploadRejected) as exc:
        video_upload.probe(str(mp4), 'mov')
    assert (exc.value.status, exc.value.code) == (422, 'too_long')


@needs_ffmpeg
def test_probe_refuses_a_header_with_junk_behind_it(tmp_path):
    junk = tmp_path / 'junk'
    junk.write_bytes(MP4_HEAD + os.urandom(2000))
    with pytest.raises(UploadRejected) as exc:
        video_upload.probe(str(junk), 'mov')
    assert (exc.value.status, exc.value.code) == (422, 'unreadable')


@needs_ffmpeg
def test_store_prepare_and_run_job_clean_up(data_dir, tmp_path, monkeypatch):
    import pipeline

    src = _make_video(tmp_path / 'in.mp4')
    body = _body([('title', b'Cake', None, None), ('video', src.read_bytes(), 'in.mp4', 'video/mp4')])
    received = _receive(body)
    video_upload.probe(received.path, received.demuxer)
    url = video_upload.store(received, 'cook')
    token = url.split(':', 1)[1]
    assert url.startswith('upload:') and len(token) == 32
    assert _uploads(data_dir) == [token + '.json', token + '.video']

    with pytest.raises(UploadUnavailable):
        video_upload.prepare(url, 'someone-else', str(tmp_path / 'work'))
    with pytest.raises(UploadUnavailable):
        video_upload.prepare('upload:../../etc/passwd', 'cook', str(tmp_path / 'work'))

    seen = {}

    def fake_pipeline(url_arg, reporter, *, work_dir, local_video, **kw):
        seen.update(url=url_arg, local=local_video, size=os.path.getsize(local_video.path))
        with open(local_video.path, 'rb') as fh:
            seen['head'] = fh.read(4)
        return pipeline.PipelineResult(error='cancelled')

    monkeypatch.setattr(pipeline, 'run_extraction_pipeline', fake_pipeline)
    result = video_upload.run_job({'url': url, 'user_id': 'cook'}, None, work_dir=str(tmp_path / 'work'))
    assert result.error == 'cancelled'
    assert seen['url'] == '' and seen['local'].title == 'Cake' and seen['size'] > 0
    assert seen['head'] == b'\x1a\x45\xdf\xa3'  # our own Matroska remux, not the upload
    assert _uploads(data_dir) == []
    assert not os.path.exists(seen['local'].path)

    again = video_upload.run_job({'url': url, 'user_id': 'cook'}, None, work_dir=str(tmp_path / 'work'))
    assert 'no longer on the server' in again.error


def test_prune_keeps_active_and_fresh_uploads(data_dir):
    root = os.path.join(data_dir, 'uploads')
    os.makedirs(root)
    now = time.time()
    names = {
        'recv-old.part': now - 7 * 3600, 'recv-new.part': now - 60,
        'a' * 32 + '.video': now - 2 * 3600, 'a' * 32 + '.json': now - 2 * 3600,  # orphan
        'b' * 32 + '.video': now - 2 * 3600,  # still queued
        'c' * 32 + '.video': now - 60,  # job not created yet
        'd' * 32 + '.video': now - 49 * 3600,  # queued but too old
        'unrelated.txt': now - 99 * 3600,
    }
    for name, mtime in names.items():
        path = os.path.join(root, name)
        open(path, 'w').close()
        os.utime(path, (mtime, mtime))
    removed = video_upload.prune({'upload:' + 'b' * 32, 'upload:' + 'd' * 32}, now=now)
    assert removed == 4
    assert _uploads(data_dir) == sorted(['recv-new.part', 'b' * 32 + '.video', 'c' * 32 + '.video', 'unrelated.txt'])


# ===== HTTP =====

def _harness():
    from app_harness import result as _result, run as _run
    return _result, _run


_ENV = {
    'AUTH_MODE': 'local',
    'KITCHEN_BACKFILL': 'false',
    'JWT_SECRET_KEY': 'test-only-signing-key-of-adequate-length-0123456789',
}

_SCRIPT = """
    import io, os
    import database, mobile_auth, passwords, job_intake, video_upload
    import app as app_module
    from app import app

    app.config['TESTING'] = True
    database.claim_first_local_admin('admin', passwords.hash_password('a properly long passphrase'))
    user = database.get_user('admin')
    auth = {'Authorization': 'Bearer ' + mobile_auth.start_family('admin', user_id=user['id'])['access_token']}
    starts = []
    app_module.get_job_manager().start_job = lambda job_id, *a, **k: starts.append(job_id)
    video_upload.probe = lambda path, demuxer: video_upload.Probed(2.0, True)  # ffprobe has its own tests
    client = app.test_client()
    head = b'\\x00\\x00\\x00\\x18ftypisom\\x00\\x00\\x02\\x00isomiso2'

    def up(key=None, data=None, headers=None):
        h = dict(auth if headers is None else headers)
        if key:
            h['Idempotency-Key'] = key
        form = {'title': 'Cake', 'video': (io.BytesIO(head + b'\\x00' * 100), 'cake.mp4', 'video/mp4')}
        r = client.post('/api/jobs/upload', headers=h, data=form if data is None else data,
                        content_type='multipart/form-data')
        return {'status': r.status_code, 'body': r.get_json(),
                'replayed': r.headers.get('Idempotent-Replayed'), 'retry_after': r.headers.get('Retry-After')}

    uploads = os.path.join(os.environ['DATA_DIR'], 'uploads')
    out = {}
    out['anon'] = client.post('/api/jobs/upload', data={}).status_code
    out['anon_limits'] = client.get('/api/jobs/upload').status_code
    out['limits'] = client.get('/api/jobs/upload', headers=auth).get_json()
    out['cross_site'] = up(headers={**auth, 'Sec-Fetch-Site': 'same-site'})['status']
    out['first'] = up('upload-0001-abcdef')
    out['again'] = up('upload-0001-abcdef')
    out['starts'] = len(starts)
    job = database.get_job(out['first']['body']['job_id'])
    out['job_url'] = job['url']
    out['job_user'] = job['user_id']
    out['files_after_first'] = sorted(os.listdir(uploads))
    out['image'] = up(data={'video': (io.BytesIO(b'\\x89PNG\\r\\n\\x1a\\n' + b'\\x00' * 40), 'a.mp4', 'video/mp4')})
    out['two_more'] = [up()['status'], up()['status']]
    out['fourth_active'] = up()
    # A key already seen is answered before the caps: the job it queued counts
    # against them, and a lost 200 must not turn into a refusal on retry.
    out['replay_at_cap'] = up('upload-0001-abcdef')
    out['new_key_at_cap'] = up('upload-0002-abcdef')
    video_upload.ACTIVE_PER_USER = 10
    out['new_key_after_cap'] = up('upload-0002-abcdef')
    real_capacity = video_upload.check_capacity

    def full(path=None):
        raise video_upload.UploadRejected(503, 'storage_full', 'Low on disk', 600)
    video_upload.check_capacity = full
    out['replay_when_full'] = up('upload-0001-abcdef')
    out['new_key_when_full'] = up('upload-0003-abcdef')
    video_upload.check_capacity = real_capacity
    out['new_key_after_full'] = up('upload-0003-abcdef')
    # A replay needs no body, nor one that would pass the checks today.
    out['replay_without_body'] = up('upload-0001-abcdef', data={})
    video_upload.MAX_BYTES = 50
    out['too_large'] = up()
    out['replay_over_cap'] = up('upload-0001-abcdef')
    out['files_at_end'] = len(os.listdir(uploads))
    out['parts_left'] = [n for n in os.listdir(uploads) if n.endswith('.part')]
    emit(**out)
"""


def test_http_upload_contract():
    _result, _run = _harness()
    res = _result(_run(_SCRIPT, **_ENV))
    with open(FIXTURE) as fh:
        fixture = json.load(fh)

    assert res['anon'] == 401
    assert res['cross_site'] == 403
    assert res['anon_limits'] == 401
    assert res['limits'] == {'max_bytes': video_upload.MAX_BYTES, 'max_seconds': video_upload.MAX_SECONDS}
    assert set(res['limits']) == set(fixture['limits_endpoint']['response'])
    first = res['first']
    assert first['status'] == 200
    for key, value in fixture['response'].items():
        assert type(first['body'][key]) is type(value), key
    assert first['body']['status'] == 'queued'
    assert first['body']['url'] == res['job_url'] and res['job_url'].startswith('upload:')
    assert res['job_user'] == 'admin'
    assert res['again']['replayed'] == 'true' and res['again']['body']['job_id'] == first['body']['job_id']
    assert res['starts'] == 1
    assert len(res['files_after_first']) == 2
    assert (res['image']['status'], res['image']['body']['code']) == (415, 'unsupported_type')
    assert res['two_more'] == [200, 200]
    assert (res['fourth_active']['status'], res['fourth_active']['body']['code']) == (429, 'too_many_uploads')
    assert res['fourth_active']['retry_after'] == '60'
    assert first['body']['max_bytes'] == video_upload.MAX_BYTES

    job_id = first['body']['job_id']
    for name in ('replay_at_cap', 'replay_when_full', 'replay_without_body', 'replay_over_cap'):
        assert (res[name]['status'], res[name]['replayed'], res[name]['body']['job_id']) == (200, 'true', job_id), name
        assert res[name]['body']['max_bytes'] == video_upload.MAX_BYTES, name
    # A refused new key is released: the same key works once the cap allows.
    assert (res['new_key_at_cap']['status'], res['new_key_at_cap']['body']['code']) == (429, 'too_many_uploads')
    assert (res['new_key_after_cap']['status'], res['new_key_after_cap']['replayed']) == (200, None)
    assert (res['new_key_when_full']['status'], res['new_key_when_full']['body']['code']) == (503, 'storage_full')
    assert (res['new_key_after_full']['status'], res['new_key_after_full']['replayed']) == (200, None)
    assert res['too_large']['status'] == 413
    assert res['too_large']['body'] == {'error': res['too_large']['body']['error'], 'code': 'too_large', 'max_bytes': 50}
    assert res['files_at_end'] == 10
    assert res['parts_left'] == []


@pytest.mark.parametrize('raw, expected', [
    ('', 95 * 1024 * 1024),
    ('   ', 95 * 1024 * 1024),
    ('not a number', 95 * 1024 * 1024),
    ('0', 95 * 1024 * 1024),
    ('-5', 95 * 1024 * 1024),
    ('500000000', 500_000_000),
    ('1_000_000_000', 1_000_000_000),
    ('10', 1024 * 1024),
    ('99999999999', 2 * 1024 ** 3),
])
def test_upload_max_bytes_comes_from_the_environment(raw, expected):
    assert video_upload.max_bytes_from_env(raw) == expected


def test_the_default_cap_fits_under_cloudflare():
    assert video_upload.DEFAULT_MAX_BYTES == 99614720 < 100_000_000
    assert video_upload.max_bytes_from_env(None) == video_upload.MAX_BYTES  # no UPLOAD_MAX_BYTES in tests


def test_fixture_matches_the_limits_and_codes():
    with open(FIXTURE) as fh:
        fixture = json.load(fh)
    assert fixture['limits']['max_bytes'] == video_upload.DEFAULT_MAX_BYTES == fixture['response']['max_bytes']
    assert fixture['limits']['max_seconds'] == video_upload.MAX_SECONDS
    assert fixture['limits']['active_uploads_per_user'] == video_upload.ACTIVE_PER_USER
    import job_intake
    assert fixture['limits']['jobs_per_minute_per_user'] == job_intake._RATE_LIMIT
    assert set(fixture['request']['fields']) == {video_upload.FILE_FIELD, *video_upload.FIELD_MAX}
    for name, limit in video_upload.FIELD_MAX.items():
        assert str(limit) in fixture['request']['fields'][name]
    source = open(video_upload.__file__).read() + open(os.path.join(ROOT, 'ui', 'app.py')).read()
    for err in fixture['errors']:
        if err['code']:
            assert f"'{err['code']}'" in source, err['code']
