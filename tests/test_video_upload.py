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


class _StreamedBody(io.RawIOBase):
    """A multipart body of `size` file bytes, generated as it is read.

    Every 64 KiB of the body ends in b"\\r\\n--", the start of a boundary
    line, so the decoder has to hold those bytes back at each chunk edge.
    The rest is seeded random bytes, which are full of lone CR and LF too.
    """

    def __init__(self, size, fields=(), boundary=BOUNDARY, seed=7):
        import random
        self._rng = random.Random(seed)
        head = b''.join(f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode()
                        for k, v in fields)
        head += (f'--{boundary}\r\nContent-Disposition: form-data; name="video"; filename="big.mp4"\r\n'
                 'Content-Type: video/mp4\r\n\r\n').encode() + MP4_HEAD
        self._pending = bytearray(head)
        self._left = size - len(MP4_HEAD)
        self._offset = 0
        self._seek_end = None
        self._tail = f'\r\n--{boundary}--\r\n'.encode()
        self.length = len(head) + self._left + len(self._tail)

    def readable(self):
        return True

    def tell(self):
        return self._offset if self._seek_end is None else self._seek_end

    def seek(self, pos, whence=0):
        # Werkzeug's test client measures the stream with seek(0, 2) and
        # seeks back; nothing else is supported.
        if whence == 2 and pos == 0:
            self._seek_end = self.length
        elif whence == 0 and pos == self._offset:
            self._seek_end = None
        else:
            raise io.UnsupportedOperation('seek')
        return self.tell()

    def _refill(self):
        if self._left > 0:
            edge = 65536 - (self._offset + len(self._pending)) % 65536
            n = min(self._left, edge)
            piece = self._rng.randbytes(n)
            if n == edge and n >= 4:
                piece = piece[:-4] + b'\r\n--'
            self._pending += piece
            self._left -= n
        elif self._tail:
            self._pending += self._tail
            self._tail = b''

    def read(self, n=-1):
        n = self.length if n is None or n < 0 else n
        while len(self._pending) < n and (self._left > 0 or self._tail):
            self._refill()
        out = bytes(self._pending[:n])
        del self._pending[:n]
        self._offset += len(out)
        return out

    def readinto(self, b):
        data = self.read(len(b))
        b[:len(data)] = data
        return len(data)


def _receive_streamed(body, length='auto'):
    ctype = f'multipart/form-data; boundary={BOUNDARY}'
    return video_upload.receive(body, ctype, body.length if length == 'auto' else length)


@pytest.mark.parametrize('length', ['auto', None])
def test_a_large_file_with_boundary_like_bytes_at_chunk_edges_is_received(data_dir, length):
    size = 21 * 1024 * 1024
    got = _receive_streamed(_StreamedBody(size, fields=[('title', 'Big cake')]), length)
    assert (got.size, got.title, got.demuxer) == (size, 'Big cake', 'mov')
    assert os.path.getsize(got.path) == size
    with open(got.path, 'rb') as fh:
        fh.seek(65536 * 3 - 200)
        assert b'\r\n--' in fh.read(400)  # the held-back bytes were file data, kept


def test_an_oversize_file_is_still_refused_as_too_large(data_dir, monkeypatch):
    monkeypatch.setattr(video_upload, 'MAX_BYTES', 2 * 1024 * 1024)
    for length in ('auto', None):
        with pytest.raises(UploadRejected) as exc:
            _receive_streamed(_StreamedBody(3 * 1024 * 1024), length)
        assert (exc.value.status, exc.value.code, exc.value.message) == (
            413, 'too_large', 'The video is larger than the upload limit')
    assert _uploads(data_dir) == []


@pytest.mark.parametrize('name,size,message', [
    ('text', 200_000, 'text is too long'),
    ('title', 5_000_000, 'title is too long'),
    ('other', 5_000_000, 'A form field is too large'),  # a field nobody reads is capped too
])
def test_an_oversize_form_field_is_refused(data_dir, name, size, message):
    body = _StreamedBody(1024 * 1024, fields=[(name, 'x' * size)])
    with pytest.raises(UploadRejected) as exc:
        _receive_streamed(body)
    assert (exc.value.status, exc.value.code, exc.value.message) == (413, 'too_large', message)
    assert _uploads(data_dir) == []


def test_oversize_part_headers_and_boundaries_are_refused(data_dir):
    junk = b'X-Junk: ' + b'a' * 300_000 + b'\r\n'
    body = f'--{BOUNDARY}\r\n'.encode() + junk * 2 + b'\r\n' + b'\x00' * 100
    with pytest.raises(UploadRejected) as exc:
        _receive(body)
    assert (exc.value.status, exc.value.code) == (413, 'too_large')
    long = 'b' * 71  # RFC 2046 allows at most 70
    with pytest.raises(UploadRejected) as exc:
        body = _body([('video', MP4_HEAD, 'a.mp4', 'video/mp4')]).replace(BOUNDARY.encode(), long.encode())
        video_upload.receive(io.BytesIO(body), f'multipart/form-data; boundary={long}', len(body))
    assert (exc.value.status, exc.value.message) == (400, 'The multipart boundary is too long')
    assert _uploads(data_dir) == []


def test_concurrent_receives_are_bounded(data_dir, monkeypatch):
    sem = video_upload.threading.BoundedSemaphore(1)
    monkeypatch.setattr(video_upload, '_RECEIVING', sem)
    sem.acquire()
    with pytest.raises(UploadRejected) as exc:
        _receive(_body([('video', MP4_HEAD, 'a.mp4', 'video/mp4')]))
    assert (exc.value.status, exc.value.code, exc.value.retry_after) == (503, 'busy', 30)


class _CutStream(io.RawIOBase):
    """`data`, then `error` raised (or, with error None, a short end).

    It claims to be `length` bytes long, so Werkzeug's test client sends that
    as the Content-Length.
    """

    def __init__(self, data, error=None, length=None):
        self._data, self._error = io.BytesIO(data), error
        self.length = len(data) if length is None else length
        self._at_end = False

    def readable(self):
        return True

    def tell(self):
        return self.length if self._at_end else self._data.tell()

    def seek(self, pos, whence=0):
        # Werkzeug's test client measures the stream with seek(0, 2) and seeks back.
        self._at_end = whence == 2
        return self.tell()

    def readinto(self, b):
        n = self._data.readinto(b)
        if n or self._error is None:
            return n
        raise self._error


def _limited(stream, length):
    from werkzeug.wsgi import LimitedStream
    return LimitedStream(stream, length)


@pytest.mark.parametrize('error, status, code', [
    (None, 400, 'bad_request'),                       # the body ended before its Content-Length
    (ConnectionResetError(), 400, 'bad_request'),     # the connection dropped
    (TimeoutError(), 503, 'stalled'),                 # nothing arrived for READ_IDLE_TIMEOUT
])
def test_a_cut_off_body_is_refused_and_frees_its_slot(data_dir, monkeypatch, error, status, code):
    sem = video_upload.threading.BoundedSemaphore(1)
    monkeypatch.setattr(video_upload, '_RECEIVING', sem)
    body = _body([('video', MP4_HEAD + b'\x00' * 200_000, 'a.mp4', 'video/mp4')])
    for stream in (_limited(_CutStream(body[:100_000], error), len(body)),  # with a Content-Length
                   _CutStream(body[:100_000], error)):                      # chunked, read as is
        with pytest.raises(UploadRejected) as exc:
            video_upload.receive(stream, f'multipart/form-data; boundary={BOUNDARY}', None)
        assert (exc.value.status, exc.value.code) == (status, code)
        assert _uploads(data_dir) == []
        assert sem.acquire(blocking=False)
        sem.release()


def test_a_stalled_connection_times_out_instead_of_blocking(data_dir, monkeypatch):
    import socket
    monkeypatch.setattr(video_upload, 'READ_IDLE_TIMEOUT', 0.3)
    server, client = socket.socketpair()
    try:
        body = _body([('video', MP4_HEAD + b'\x00' * 200_000, 'a.mp4', 'video/mp4')])
        client.sendall(body[:100_000])  # then the phone loses its network: no FIN, no RST
        started = time.monotonic()
        with pytest.raises(UploadRejected) as exc:
            video_upload.receive(_limited(server.makefile('rb'), len(body)),
                                 f'multipart/form-data; boundary={BOUNDARY}', len(body), sock=server)
        assert (exc.value.status, exc.value.code, exc.value.retry_after) == (503, 'stalled', None)
        assert time.monotonic() - started < 5
        assert _uploads(data_dir) == []
    finally:
        server.close()
        client.close()


def test_the_idle_timeout_is_under_the_idempotency_wait():
    import inspect
    import job_intake
    wait = inspect.signature(job_intake.claim).parameters['wait'].default
    assert video_upload.READ_IDLE_TIMEOUT + 3 <= wait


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
    import werkzeug.test
    # Werkzeug's random multipart boundary is 71 or 72 characters in about one body of
    # 600, over the 70 that RFC 2046 allows and video_upload.receive refuses.
    werkzeug.test.random = lambda: 0.5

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


_ORIGIN_SCRIPT = """
    import io
    import database, mobile_auth, passwords, video_upload
    import app as app_module
    from app import app
    import werkzeug.test
    # Werkzeug's random multipart boundary is 71 or 72 characters in about one body of
    # 600, over the 70 that RFC 2046 allows and video_upload.receive refuses.
    werkzeug.test.random = lambda: 0.5

    app.config['TESTING'] = True
    database.claim_first_local_admin('admin', passwords.hash_password('a properly long passphrase'))
    user = database.get_user('admin')
    bearer = {'Authorization': 'Bearer ' + mobile_auth.start_family('admin', user_id=user['id'])['access_token']}
    app_module.get_job_manager().start_job = lambda job_id, *a, **k: None
    video_upload.probe = lambda path, demuxer: video_upload.Probed(2.0, True)
    video_upload.ACTIVE_PER_USER = 100
    cookie = app.test_client()
    signed_in = cookie.post('/auth/local/login',
                            json={'username': 'admin', 'password': 'a properly long passphrase'}).status_code
    anonymous = app.test_client()
    head = b'\\x00\\x00\\x00\\x18ftypisom\\x00\\x00\\x02\\x00isomiso2'

    def up(client, headers, **kw):
        form = {'video': (io.BytesIO(head + b'\\x00' * 100), 'cake.mp4', 'video/mp4')}
        return client.post('/api/jobs/upload', headers=headers, data=form,
                           content_type='multipart/form-data', **kw).status_code

    behind_proxy = {'X-Forwarded-Proto': 'https', 'X-Forwarded-Host': 'recipes.example.test'}
    emit(signed_in=signed_in, cases={
        'cookie_own_origin': up(cookie, {'Origin': 'http://localhost'}),
        'cookie_own_origin_port_spelled': up(cookie, {'Origin': 'http://localhost:80'}),
        'cookie_foreign_origin': up(cookie, {'Origin': 'http://evil.example.test'}),
        'cookie_sibling_origin': up(cookie, {'Origin': 'http://evil.localhost'}),
        'cookie_other_port': up(cookie, {'Origin': 'http://localhost:8080'}),
        'cookie_other_scheme': up(cookie, {'Origin': 'https://localhost'}),
        'cookie_null_origin': up(cookie, {'Origin': 'null'}),
        'cookie_origin_with_path': up(cookie, {'Origin': 'http://localhost/x'}),
        'cookie_no_headers': up(cookie, {}),
        'cookie_same_origin': up(cookie, {'Sec-Fetch-Site': 'same-origin'}),
        'cookie_same_site': up(cookie, {'Sec-Fetch-Site': 'same-site', 'Origin': 'http://localhost'}),
        'cookie_cross_site': up(cookie, {'Sec-Fetch-Site': 'cross-site'}),
        'cookie_unknown_site': up(cookie, {'Sec-Fetch-Site': 'junk'}),
        'bearer_no_headers': up(anonymous, bearer),
        'bearer_foreign_origin': up(anonymous, {**bearer, 'Origin': 'http://evil.example.test'}),
        'bearer_same_site': up(anonymous, {**bearer, 'Sec-Fetch-Site': 'same-site'}),
        'proxy_public_origin': up(cookie, {**behind_proxy, 'Origin': 'https://recipes.example.test'}),
        'proxy_http_origin': up(cookie, {**behind_proxy, 'Origin': 'http://recipes.example.test'}),
        'proxy_inner_origin': up(cookie, {**behind_proxy, 'Origin': 'http://localhost'}),
        'public_url_origin': up(cookie, {'Origin': 'https://public.example.test'}),
        'public_url_sibling': up(cookie, {'Origin': 'https://evil.public.example.test'}),
    })
"""


def _origin_cases(**env):
    _result, _run = _harness()
    res = _result(_run(_ORIGIN_SCRIPT, **_ENV, **env))
    assert res['signed_in'] == 200
    return res['cases']


ALLOWED = {'cookie_own_origin', 'cookie_own_origin_port_spelled', 'cookie_same_origin',
           'bearer_no_headers', 'bearer_foreign_origin', 'proxy_public_origin'}


def test_a_cookie_upload_without_sec_fetch_site_needs_this_servers_origin():
    cases = _origin_cases()
    assert {name for name, status in cases.items() if status == 200} == ALLOWED
    assert {status for name, status in cases.items() if name not in ALLOWED} == {403}


def test_public_url_is_one_of_the_servers_origins():
    cases = _origin_cases(PUBLIC_URL='https://public.example.test/')
    assert {name for name, status in cases.items() if status == 200} == ALLOWED | {'public_url_origin'}
    assert {status for name, status in cases.items() if name not in ALLOWED | {'public_url_origin'}} == {403}


def test_without_trust_proxy_forwarded_headers_name_no_origin():
    cases = _origin_cases(TRUST_PROXY='false')
    assert cases['proxy_public_origin'] == 403
    assert cases['proxy_inner_origin'] == 200


_LARGE_SCRIPT = """
    import os, sys
    import database, mobile_auth, passwords, video_upload
    import app as app_module
    from app import app
    sys.path.insert(0, os.path.join(os.getcwd(), 'tests'))
    from test_video_upload import BOUNDARY, _StreamedBody

    app.config['TESTING'] = True
    database.claim_first_local_admin('admin', passwords.hash_password('a properly long passphrase'))
    user = database.get_user('admin')
    auth = {'Authorization': 'Bearer ' + mobile_auth.start_family('admin', user_id=user['id'])['access_token']}
    app_module.get_job_manager().start_job = lambda job_id, *a, **k: None
    video_upload.probe = lambda path, demuxer: video_upload.Probed(2.0, True)
    client = app.test_client()

    def up(key, size):
        body = _StreamedBody(size, fields=[('title', 'Big cake')])
        r = client.post('/api/jobs/upload', input_stream=body, content_length=body.length,
                        content_type=f'multipart/form-data; boundary={BOUNDARY}',
                        headers={**auth, 'Idempotency-Key': key})
        return {'status': r.status_code, 'body': r.get_json()}

    out = {'large': up('upload-large-000001', 22 * 1024 * 1024)}
    video_upload.MAX_BYTES = 2 * 1024 * 1024
    out['over'] = up('upload-large-000002', 3 * 1024 * 1024)
    emit(**out)
"""


def test_http_upload_of_a_large_video_with_boundary_like_bytes():
    _result, _run = _harness()
    res = _result(_run(_LARGE_SCRIPT, **_ENV))
    assert res['large']['status'] == 200, res['large']
    assert res['large']['body']['status'] == 'queued'
    assert res['over']['status'] == 413
    assert res['over']['body'] == {'error': 'The video is larger than the upload limit', 'code': 'too_large',
                                   'max_bytes': 2 * 1024 * 1024}



_RETRY_SCRIPT = """
    import io, os, sys, threading
    import database, job_intake, mobile_auth, passwords, video_upload
    import app as app_module
    from app import app
    sys.path.insert(0, os.path.join(os.getcwd(), 'tests'))
    from test_video_upload import BOUNDARY, MP4_HEAD, _CutStream, _body

    app.config['TESTING'] = True
    database.claim_first_local_admin('admin', passwords.hash_password('a properly long passphrase'))
    user = database.get_user('admin')
    auth = {'Authorization': 'Bearer ' + mobile_auth.start_family('admin', user_id=user['id'])['access_token']}
    starts = []
    app_module.get_job_manager().start_job = lambda job_id, *a, **k: starts.append(job_id)
    video_upload.probe = lambda path, demuxer: video_upload.Probed(2.0, True)
    video_upload.ACTIVE_PER_USER = 100
    real_claim = job_intake.claim
    job_intake.claim = lambda user, key, wait=30.0: real_claim(user, key, wait=0.5)
    client = app.test_client()
    body = _body([('title', b'Cake', None, None), ('video', MP4_HEAD + b'\\x00' * 300_000, 'a.mp4', 'video/mp4')])
    uploads = os.path.join(os.environ['DATA_DIR'], 'uploads')

    def up(key, stream=None):
        r = client.post('/api/jobs/upload', input_stream=stream or io.BytesIO(body), content_length=len(body),
                        content_type=f'multipart/form-data; boundary={BOUNDARY}',
                        headers={**auth, 'Idempotency-Key': key})
        return {'status': r.status_code, 'body': r.get_json(), 'replayed': r.headers.get('Idempotent-Replayed'),
                'retry_after': r.headers.get('Retry-After')}

    out = {}
    # (1) The body ends early: refused, and the key is free for the retry.
    out['short'] = up('retry-short-0001', _CutStream(body[:150_000], length=len(body)))
    out['short_retry'] = up('retry-short-0001')
    # (2) The connection drops, stalls, or the read raises.
    out['reset'] = up('retry-reset-0001', _CutStream(body[:150_000], ConnectionResetError(), len(body)))
    out['reset_retry'] = up('retry-reset-0001')
    out['stall'] = up('retry-stall-0001', _CutStream(body[:150_000], TimeoutError(), len(body)))
    out['stall_retry'] = up('retry-stall-0001')
    real_receive = video_upload.receive

    def broken(*a, **k):
        raise RuntimeError('boom')
    video_upload.receive = broken
    try:
        out['error'] = up('retry-error-0001')
    except RuntimeError:
        out['error'] = 'raised'
    video_upload.receive = real_receive
    out['error_retry'] = up('retry-error-0001')
    # (3) A key that queued a job replays it.
    out['replay'] = up('retry-short-0001')
    out['starts_before_concurrent'] = len(starts)

    # (4) A second request while the first is still streaming gets 409.
    class Slow(_CutStream):
        def __init__(self):
            super().__init__(body)
            self.reading, self.go = threading.Event(), threading.Event()

        def readinto(self, b):
            if self._data.tell() >= 150_000:
                self.reading.set()
                self.go.wait(10)
            return self._data.readinto(b)
    slow, first = Slow(), {}
    worker = threading.Thread(target=lambda: first.update(up('retry-busy-00001', slow)))
    worker.start()
    slow.reading.wait(10)
    out['concurrent'] = up('retry-busy-00001')
    slow.go.set()
    worker.join(10)
    out['first'] = first
    out['after_first'] = up('retry-busy-00001')
    out['starts'] = len(starts)
    out['jobs'] = len(set(starts))
    out['parts_left'] = [n for n in os.listdir(uploads) if n.endswith('.part')]
    emit(**out)
"""


def test_a_cut_off_upload_frees_its_idempotency_key():
    _result, _run = _harness()
    res = _result(_run(_RETRY_SCRIPT, **_ENV))
    for name, status, code in (('short', 400, 'bad_request'), ('reset', 400, 'bad_request'),
                               ('stall', 503, 'stalled')):
        assert (res[name]['status'], res[name]['body']['code']) == (status, code), name
    assert res['error'] in ('raised', {'status': 500, 'body': None, 'replayed': None, 'retry_after': None})
    for name in ('short_retry', 'reset_retry', 'stall_retry', 'error_retry'):
        assert (res[name]['status'], res[name]['replayed'], res[name]['body']['status']) == (200, None, 'queued'), name
    assert res['replay']['replayed'] == 'true'
    assert res['replay']['body']['job_id'] == res['short_retry']['body']['job_id']
    assert res['starts_before_concurrent'] == 4
    assert (res['concurrent']['status'], res['concurrent']['body']['code']) == (409, 'busy')
    assert res['concurrent']['retry_after'] == '5'
    assert res['first']['status'] == 200
    assert (res['after_first']['replayed'], res['after_first']['body']['job_id']) == \
        ('true', res['first']['body']['job_id'])
    assert res['starts'] == res['jobs'] == 5
    assert res['parts_left'] == []


_STALL_SCRIPT = """
    import http.client, json, logging, os, socket, sys, threading, time
    import database, mobile_auth, passwords, video_upload
    import app as app_module
    from app import app
    from werkzeug.serving import make_server
    sys.path.insert(0, os.path.join(os.getcwd(), 'tests'))
    from test_video_upload import BOUNDARY, MP4_HEAD, _body

    database.claim_first_local_admin('admin', passwords.hash_password('a properly long passphrase'))
    user = database.get_user('admin')
    token = mobile_auth.start_family('admin', user_id=user['id'])['access_token']
    starts = []
    app_module.get_job_manager().start_job = lambda job_id, *a, **k: starts.append(job_id)
    video_upload.probe = lambda path, demuxer: video_upload.Probed(2.0, True)
    video_upload.READ_IDLE_TIMEOUT = 0.5  # job_intake.claim keeps its real 30 s wait
    receiving = threading.Event()
    real_receive = video_upload.receive

    def spy(*a, **k):
        receiving.set()
        try:
            return real_receive(*a, **k)
        except video_upload.UploadRejected:
            # The network comes back just as the server gives up: its drain
            # of the unread body then finds bytes to read.
            phone.sendall(b'\\x00' * 4096)
            raise
    video_upload.receive = spy
    logged = []

    class Keep(logging.Handler):
        def emit(self, record):
            logged.append(self.format(record))
    logging.getLogger('werkzeug').addHandler(Keep())
    # The production server: socketio.run in threading mode serves through
    # this same Werkzeug request handler, which puts werkzeug.socket in the environ.
    server = make_server('127.0.0.1', 0, app, threaded=True)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    port = server.server_port
    body = _body([('title', b'Cake', None, None), ('video', MP4_HEAD + b'\\x00' * 300_000, 'a.mp4', 'video/mp4')])
    headers = {'Authorization': 'Bearer ' + token, 'Idempotency-Key': 'stall-real-0001',
               'Content-Type': f'multipart/form-data; boundary={BOUNDARY}', 'Content-Length': str(len(body))}
    uploads = os.path.join(os.environ['DATA_DIR'], 'uploads')

    # The phone loses its network halfway: no more bytes, and no FIN or RST.
    phone = socket.create_connection(('127.0.0.1', port))
    head = 'POST /api/jobs/upload HTTP/1.1\\r\\nHost: localhost\\r\\n'
    head += ''.join(f'{k}: {v}\\r\\n' for k, v in headers.items()) + '\\r\\n'
    phone.sendall(head.encode() + body[:150_000])
    out = {'receiving': receiving.wait(10)}

    # Its retry with the same key, sent while the first request still holds it.
    started = time.monotonic()
    conn = http.client.HTTPConnection('127.0.0.1', port, timeout=60)
    conn.request('POST', '/api/jobs/upload', body=body, headers=headers)
    r = conn.getresponse()
    out['retry'] = {'status': r.status, 'body': json.loads(r.read() or b'null'),
                    'replayed': r.getheader('Idempotent-Replayed')}
    out['retry_seconds'] = time.monotonic() - started

    phone.settimeout(5)
    answer = b''
    try:
        while chunk := phone.recv(65536):
            answer += chunk
    except TimeoutError:
        pass  # still blocked: the first request never gave up
    phone.close()
    status_line, _, rest = answer.partition(b'\\r\\n')
    out['stalled'] = {'status_line': status_line.decode(), 'retry_after': b'retry-after:' in rest.lower(),
                      'body': json.loads(rest.split(b'\\r\\n\\r\\n', 1)[1]) if answer else None}
    out['starts'] = len(starts)
    out['parts_left'] = [n for n in os.listdir(uploads) if n.endswith('.part')]
    server.shutdown()
    out['logged'] = logged
    emit(**out)
"""


def test_a_stalled_upload_on_a_real_connection_frees_its_key_for_the_retry():
    """The airplane-mode case end to end, through the server's own socket.

    Without the read timeout on environ['werkzeug.socket'] the first request
    blocks for good, and the retry waits out claim's 30 s and gets 409.
    """
    _result, _run = _harness()
    proc = _run(_STALL_SCRIPT, **_ENV)
    res = _result(proc)
    assert res['receiving']
    assert res['retry']['status'] == 200, res['retry']  # 409 busy after 30 s without the timeout
    assert (res['retry']['replayed'], res['retry']['body']['status']) == (None, 'queued')
    assert res['retry_seconds'] < 10
    assert res['stalled']['status_line'].split()[1:2] == ['503'], res['stalled']
    assert res['stalled']['body']['code'] == 'stalled'
    assert not res['stalled']['retry_after']
    assert res['starts'] == 1
    assert res['parts_left'] == []
    # Werkzeug drains the unread body after the 503; a read on the timed-out
    # socket file there used to log an OSError traceback.
    for marker in ('Traceback', 'OSError', 'Error on request'):
        assert marker not in proc.stderr, proc.stderr
        assert not [line for line in res['logged'] if marker in line], res['logged']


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
