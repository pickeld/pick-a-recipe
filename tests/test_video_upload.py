"""Receiving an uploaded video file (ui/video_upload.py), before any job exists.

These tests pin the size cap while streaming, the type sniff, the ffprobe
duration cap, the forced-demuxer ffmpeg arguments, and that temp files go on
every error path. Tests that need ffmpeg skip without it.
"""

import io
import os
import shutil
import subprocess
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, 'ui'))

import video_upload  # noqa: E402
from video_upload import UploadRejected  # noqa: E402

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

def test_receives_the_file_and_fields_ignoring_the_file_name(data_dir):
    got = _receive(_body([
        ('title', 'Pasta'.encode(), None, None),
        ('text', 'מתכון #pasta'.encode(), None, None),
        ('video', MP4_HEAD + b'\x00' * 100, '../../etc/passwd.mp4', 'video/mp4'),
    ]))
    assert (got.title, got.text, got.demuxer, got.size) == ('Pasta', 'מתכון #pasta', 'mov', len(MP4_HEAD) + 100)
    assert os.path.dirname(got.path) == os.path.join(data_dir, 'uploads')
    assert os.path.basename(got.path).startswith('recv-') and 'passwd' not in got.path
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
    assert 1.5 < video_upload.probe(str(mp4), 'mov') < 2.5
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
