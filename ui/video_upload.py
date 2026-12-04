"""Video files uploaded for import: POST /api/jobs/upload.

The Android share sheet can hand the app a video file instead of a link. The
file comes here as multipart/form-data and runs through the same transcribe
and vision pipeline as a downloaded video. contracts/fixtures/job-upload.v1.json
is the endpoint's contract.

Every step treats the file as hostile:

- Size: the body is read in chunks and the file part is written to disk as it
  arrives. Reading stops once the file passes MAX_BYTES (or the whole body
  passes MAX_BYTES plus a small allowance for the text fields), with or
  without a Content-Length. Nothing is buffered whole in memory.
- Stalls: a body that stops arriving is given up after READ_IDLE_TIMEOUT
  seconds with no bytes, so a phone that lost its network mid-upload does not
  hold the Idempotency-Key (and a receiving slot) until the connection dies.
- Type: the client's file name never picks anything, not even the extension.
  A sanitized copy (display_file_name) is kept only to show the user which
  file the recipe came from; it is never part of a path. The
  declared part type must be a video type (or absent / octet-stream), and the
  first bytes must be an ISO-BMFF video (MP4, MOV, 3GP; not HEIF/AVIF images)
  or Matroska/WebM. That sniff, not the client, picks the demuxer.
- ffmpeg: ffprobe and ffmpeg get only paths this module made, as list
  arguments (no shell), with the demuxer forced (`-f mov` or `-f matroska`),
  `-protocol_whitelist file` and a `file:` input, so a crafted file cannot be
  read as an HLS or concat playlist or reach another protocol. MOV external
  data references stay off (`-enable_drefs 0`). The worker remuxes the stored
  upload into a Matroska file of our own before the pipeline's own ffmpeg
  calls see it.
- Duration: ffprobe must find a video stream and a duration within
  MAX_SECONDS before a job is created.
- Files: the upload lands in DATA_DIR/uploads under a random name with a JSON
  sidecar recording its owner. The worker only takes a file whose sidecar
  names the job's own user. Temp files go on every error path, the worker
  deletes the upload and its remux when the pipeline ends, and prune() (run
  hourly) removes anything a crash left behind.
"""

from __future__ import annotations

import json
import os
import re
import secrets
import shutil
import socket
import subprocess
import tempfile
import threading
import time
import unicodedata
from dataclasses import dataclass

from werkzeug.exceptions import ClientDisconnected, RequestEntityTooLarge
from werkzeug.http import parse_options_header
from werkzeug.sansio.multipart import Data, Epilogue, Field, File, MultipartDecoder, NeedData

from config import DATA_DIR

# Cloudflare's free and pro plans refuse request bodies over 100 MB with a
# bare 413 before the app sees them, so the default stays under that. A
# server without such a proxy can raise it with UPLOAD_MAX_BYTES.
DEFAULT_MAX_BYTES = 95 * 1024 * 1024
MAX_BYTES_CEILING = 2 * 1024 * 1024 * 1024
_MAX_BYTES_FLOOR = 1024 * 1024


def max_bytes_from_env(raw: str | None = None) -> int:
    """UPLOAD_MAX_BYTES as a whole number of bytes, clamped to 1 MiB..2 GiB.

    Unset, empty or unreadable means DEFAULT_MAX_BYTES.
    """
    raw = os.environ.get('UPLOAD_MAX_BYTES', '') if raw is None else raw
    try:
        value = int(raw.strip().replace('_', ''))
    except ValueError:
        return DEFAULT_MAX_BYTES
    if value <= 0:
        return DEFAULT_MAX_BYTES
    return max(_MAX_BYTES_FLOOR, min(value, MAX_BYTES_CEILING))


MAX_BYTES = max_bytes_from_env()
MAX_SECONDS = 20 * 60
FIELD_MAX = {'title': 1024, 'text': 16 * 1024}
FILE_NAME_MAX = 200
FILE_FIELD = 'video'
# Allowance for the boundary lines, part headers and the text fields.
_FORM_SLACK = 64 * 1024
_CHUNK = 64 * 1024
# RFC 2046 caps a boundary at 70 characters.
_BOUNDARY_MAX = 70
# Werkzeug's MultipartDecoder applies max_form_memory_size to its whole
# buffer, not to form fields: it is the bytes held back from the last chunk
# (a CR or LF near the end that could start a boundary line, up to the
# boundary's length plus 4) plus the next chunk. With the cap at _CHUNK, any
# carry-over refused the next chunk as "a form field is too large", so most
# real videos failed. The cap now bounds the buffer: one chunk plus room for
# the carry-over and a part's headers. Form fields are capped in _decode.
_DECODER_BUFFER_MAX = _CHUNK + _FORM_SLACK
# Fields this module does not read are skipped, but capped all the same.
_OTHER_FIELD_MAX = max(FIELD_MAX.values())
_RECEIVE_DEADLINE = 30 * 60
# A phone that loses its network mid-upload (airplane mode, a dead cell)
# sends no FIN or RST, so without this a read on its connection blocks until
# the kernel gives up on it, hours later, or forever. All that time the
# request holds its Idempotency-Key, and every retry with that key (which the
# app sends on purpose, in case the first one did queue a job) gets 409 busy.
# Kept under job_intake.claim's 30 s wait: a retry that arrives after the
# dead request's last byte waits for it to give up, then goes ahead.
READ_IDLE_TIMEOUT = 25
_RECEIVING = threading.BoundedSemaphore(2)
ACTIVE_PER_USER = 3
# Keep this much free on the uploads volume after a full-size upload.
_FREE_SPACE_MARGIN = 512 * 1024 * 1024
URL_PREFIX = 'upload:'
_TOKEN_RE = re.compile(r'^[0-9a-f]{32}$')
_ALLOWED_PART_TYPES = ('application/octet-stream', '')
# ISO-BMFF major brands that are still images, not video.
_IMAGE_BRANDS = {b'avif', b'avis', b'heic', b'heix', b'heim', b'heis', b'hevc', b'hevx',
                 b'mif1', b'msf1', b'jpeg', b'jpgs', b'avci', b'crx '}
_DEMUXERS = ('mov', 'matroska')
_PROBE_TIMEOUT = 30
_REMUX_TIMEOUT = 300
_PART_MAX_AGE = 6 * 3600
_ORPHAN_GRACE = 3600
_UPLOAD_MAX_AGE = 48 * 3600


class UploadRejected(Exception):
    """An upload the endpoint refuses: HTTP status, stable code, message."""

    def __init__(self, status: int, code: str, message: str, retry_after: int | None = None):
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        self.retry_after = retry_after


class UploadUnavailable(Exception):
    """The worker's upload is gone (finished, pruned, or not this user's)."""


@dataclass
class Probed:
    duration: float
    has_audio: bool


@dataclass
class Received:
    path: str
    demuxer: str
    title: str
    text: str
    size: int
    file_name: str = ''


def uploads_dir() -> str:
    path = os.path.join(DATA_DIR, 'uploads')
    os.makedirs(path, mode=0o700, exist_ok=True)
    return path


def is_upload_url(url: str | None) -> bool:
    return isinstance(url, str) and url.startswith(URL_PREFIX)


def _unlink(path: str) -> None:
    try:
        os.unlink(path)
    except FileNotFoundError:
        pass


def display_file_name(raw: str | None) -> str:
    """The client's file name made safe to show: last path segment, no control
    or format characters (bidi overrides, zero-width), at most FILE_NAME_MAX
    characters. Display only; never used as a path."""
    name = re.split(r'[\\/]', raw or '')[-1]
    name = unicodedata.normalize('NFC', name)
    name = ''.join(ch for ch in name if unicodedata.category(ch)[0] != 'C')
    return ' '.join(name.split())[:FILE_NAME_MAX]


def _ffmpeg_input(demuxer: str, path: str) -> list[str]:
    """Input options that pin the demuxer and the file protocol."""
    if demuxer not in _DEMUXERS:
        raise ValueError(demuxer)
    opts = ['-protocol_whitelist', 'file', '-f', demuxer]
    if demuxer == 'mov':
        opts += ['-enable_drefs', '0']
    return opts + ['-i', 'file:' + os.path.abspath(path)]


# ===== Receiving =====

def check_capacity(path: str | None = None) -> None:
    """Refuse up front when the volume cannot hold another full-size upload."""
    free = shutil.disk_usage(path or uploads_dir()).free
    if free < MAX_BYTES + _FREE_SPACE_MARGIN:
        raise UploadRejected(503, 'storage_full', 'The server is low on disk space; try again later', 600)


def receive(stream, content_type: str | None, content_length: int | None, sock=None) -> Received:
    """Read a multipart body into a temp file under uploads_dir().

    ``sock`` is the client connection under the stream, when the server gives
    it (Werkzeug's ``werkzeug.socket``): its reads then time out after
    READ_IDLE_TIMEOUT seconds with no bytes. The timeout stays set; Werkzeug
    closes every connection after one request, and it also bounds the server's
    drain of an unread body after a refusal.

    Raises UploadRejected; the temp file is gone by then.
    """
    mimetype, options = parse_options_header(content_type or '')
    boundary = options.get('boundary', '')
    if mimetype != 'multipart/form-data' or not boundary:
        raise UploadRejected(400, 'bad_request', 'Send the video as multipart/form-data')
    if len(boundary) > _BOUNDARY_MAX:
        raise UploadRejected(400, 'bad_request', 'The multipart boundary is too long')
    body_max = MAX_BYTES + _FORM_SLACK
    if content_length is not None and content_length > body_max:
        raise UploadRejected(413, 'too_large', 'The video is larger than the upload limit')
    if not _RECEIVING.acquire(blocking=False):
        raise UploadRejected(503, 'busy', 'Other uploads are still arriving; try again shortly', 30)
    try:
        fd, tmp = tempfile.mkstemp(prefix='recv-', suffix='.part', dir=uploads_dir())
    except BaseException:
        _RECEIVING.release()
        raise
    try:
        if sock is not None:
            try:
                sock.settimeout(READ_IDLE_TIMEOUT)
            except OSError:
                pass
        with os.fdopen(fd, 'wb') as out:
            fields, size, file_name = _decode(stream, boundary.encode('latin-1'), out, body_max)
        if size == 0:
            raise UploadRejected(400, 'bad_request', 'The video file is missing or empty')
        demuxer = sniff(tmp)
        return Received(path=tmp, demuxer=demuxer, title=fields.get('title', ''),
                        text=fields.get('text', ''), size=size, file_name=file_name)
    except BaseException:
        _unlink(tmp)
        raise
    finally:
        _RECEIVING.release()


def _decode(stream, boundary: bytes, out, body_max: int) -> tuple[dict[str, str], int, str]:
    decoder = MultipartDecoder(boundary, max_form_memory_size=_DECODER_BUFFER_MAX, max_parts=8)
    fields: dict[str, str] = {}
    part: tuple[str, str, bytearray] | None = None  # (kind, name, text buffer)
    skipped = 0
    seen_file = False
    file_name = ''
    total = written = 0
    deadline = time.monotonic() + _RECEIVE_DEADLINE
    try:
        while True:
            try:
                chunk = stream.read(_CHUNK)
            except (ClientDisconnected, OSError) as exc:
                raise _cut_off(exc) from exc
            total += len(chunk)
            if total > body_max:
                raise UploadRejected(413, 'too_large', 'The video is larger than the upload limit')
            if time.monotonic() > deadline:
                raise UploadRejected(408, 'timeout', 'The upload took too long')
            decoder.receive_data(chunk or None)
            event = decoder.next_event()
            while not isinstance(event, (NeedData, Epilogue)):
                if isinstance(event, File):
                    if event.name != FILE_FIELD or seen_file:
                        raise UploadRejected(400, 'bad_request', 'Send exactly one file, in the "video" field')
                    declared = parse_options_header(event.headers.get('Content-Type', ''))[0].lower()
                    if not (declared.startswith('video/') or declared in _ALLOWED_PART_TYPES):
                        raise UploadRejected(415, 'unsupported_type', 'Only video files can be imported')
                    seen_file = True
                    file_name = display_file_name(event.filename)
                    part = ('file', event.name, bytearray())
                elif isinstance(event, Field):
                    part = ('field' if event.name in FIELD_MAX else 'skip', event.name, bytearray())
                elif isinstance(event, Data) and part is not None:
                    kind, name, buf = part
                    if kind == 'file':
                        written += len(event.data)
                        if written > MAX_BYTES:
                            raise UploadRejected(413, 'too_large', 'The video is larger than the upload limit')
                        out.write(event.data)
                    elif kind == 'field':
                        buf += event.data
                        if len(buf) > FIELD_MAX[name]:
                            raise UploadRejected(413, 'too_large', f'{name} is too long')
                    else:
                        skipped += len(event.data)
                        if skipped > _OTHER_FIELD_MAX:
                            raise UploadRejected(413, 'too_large', 'A form field is too large')
                    if not event.more_data:
                        if kind == 'field':
                            try:
                                fields[name] = buf.decode('utf-8').strip()
                            except UnicodeDecodeError:
                                raise UploadRejected(400, 'bad_request', f'{name} must be UTF-8 text')
                        part = None
                event = decoder.next_event()
            if isinstance(event, Epilogue):
                break
            if not chunk:
                raise UploadRejected(400, 'bad_request', 'The upload ended early')
    except RequestEntityTooLarge:
        # Too many parts, or part headers that overflow the decoder buffer.
        raise UploadRejected(413, 'too_large', 'A form field is too large')
    except ValueError:
        raise UploadRejected(400, 'bad_request', 'The multipart body is malformed')
    if not seen_file:
        raise UploadRejected(400, 'bad_request', 'The "video" file field is missing')
    return fields, written, file_name


def _cut_off(exc: BaseException) -> UploadRejected:
    """The refusal for a body read that failed: the client went away or stalled.

    Werkzeug's LimitedStream (a body with a Content-Length) turns a short read
    and any OSError, a socket timeout included, into ClientDisconnected; the
    OSError is then its context.

    A stall is answered 503 ``stalled`` with no Retry-After, not 408
    ``timeout``: a client treats ``timeout`` (the 30-minute deadline) as final,
    while a stall is a network loss that a retry with the same key gets past.
    A client that knows no ``stalled`` reads it by its status, as a server it
    could not reach.
    """
    cause = exc if isinstance(exc, OSError) else exc.__context__
    if isinstance(cause, TimeoutError):
        return UploadRejected(503, 'stalled', f'No data arrived for {READ_IDLE_TIMEOUT} seconds; send it again')
    return UploadRejected(400, 'bad_request', 'The upload ended early')


def end_stall(wsgi_input, sock) -> None:
    """Let the server drain the body of a stalled upload without a traceback.

    After a read timeout, Python's socket file refuses every later read with
    OSError("cannot read from timed out object"). Werkzeug's server drains an
    unread body after the response through that same file (its handler's
    rfile is ``wsgi.input`` for a body with a Content-Length) and logs that
    OSError as "Error on request". Clearing the flag and shutting the read
    side lets the drain read what is buffered and then end at EOF; the
    response still goes out on the write side.
    """
    raw = getattr(wsgi_input, 'raw', None)
    if isinstance(raw, socket.SocketIO):
        raw._timeout_occurred = False
    if sock is not None:
        try:
            sock.shutdown(socket.SHUT_RD)
        except OSError:
            pass


def sniff(path: str) -> str:
    """The demuxer for this file's first bytes: 'mov' or 'matroska'."""
    with open(path, 'rb') as fh:
        head = fh.read(16)
    if head[:4] == b'\x1a\x45\xdf\xa3':
        return 'matroska'
    if len(head) >= 12 and head[4:8] == b'ftyp' and head[8:12] not in _IMAGE_BRANDS:
        return 'mov'
    raise UploadRejected(415, 'unsupported_type', 'Only MP4, MOV, 3GP, WebM and MKV videos can be imported')


def probe(path: str, demuxer: str) -> Probed:
    """Duration in seconds and whether there is an audio stream.

    UploadRejected when the file is unreadable or too long. A video with no
    audio (a silent clip with text overlays) is fine: the worker skips
    speech to text and reads what is on screen.
    """
    cmd = ['ffprobe', '-v', 'error', *_ffmpeg_input(demuxer, path),
           '-show_entries', 'format=duration:stream=codec_type', '-of', 'json']
    try:
        done = subprocess.run(cmd, capture_output=True, text=True, timeout=_PROBE_TIMEOUT, check=False)
        info = json.loads(done.stdout or '{}') if done.returncode == 0 else {}
    except (subprocess.TimeoutExpired, OSError, ValueError):
        info = {}
    streams = {s.get('codec_type') for s in info.get('streams') or [] if isinstance(s, dict)}
    try:
        duration = float((info.get('format') or {}).get('duration'))
    except (TypeError, ValueError):
        duration = 0.0
    if 'video' not in streams or not duration > 0:
        raise UploadRejected(422, 'unreadable', 'The file could not be read as a video')
    if duration > MAX_SECONDS:
        raise UploadRejected(422, 'too_long', f'The video is longer than {MAX_SECONDS // 60} minutes')
    return Probed(duration=duration, has_audio='audio' in streams)


# ===== Storing for the worker =====

def store(received: Received, user_id: str | None, probed: Probed | None = None) -> str:
    """Move a checked upload into place; returns the job URL ('upload:<token>')."""
    token = secrets.token_hex(16)
    base = os.path.join(uploads_dir(), token)
    meta = {'user_id': user_id or '', 'demuxer': received.demuxer,
            'title': received.title, 'text': received.text, 'file_name': received.file_name}
    if probed is not None:
        meta['has_audio'] = probed.has_audio
    fd = os.open(base + '.json', os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, 'w', encoding='utf-8') as fh:
        json.dump(meta, fh)
    os.replace(received.path, base + '.video')
    return URL_PREFIX + token


def _token(url: str) -> str | None:
    token = url[len(URL_PREFIX):] if is_upload_url(url) else ''
    return token if _TOKEN_RE.match(token) else None


def discard(url: str) -> None:
    token = _token(url)
    if token:
        base = os.path.join(uploads_dir(), token)
        _unlink(base + '.video')
        _unlink(base + '.json')


def prepare(url: str, user_id: str | None, work_dir: str) -> tuple[str, str, dict]:
    """Remux the job's upload into work_dir: (video id, video path, sidecar)."""
    token = _token(url)
    if not token:
        raise UploadUnavailable(url)
    base = os.path.join(uploads_dir(), token)
    try:
        with open(base + '.json', encoding='utf-8') as fh:
            meta = json.load(fh)
    except (OSError, ValueError):
        raise UploadUnavailable(url)
    if not isinstance(meta, dict) or meta.get('user_id') != (user_id or '') \
            or meta.get('demuxer') not in _DEMUXERS or not os.path.exists(base + '.video'):
        raise UploadUnavailable(url)
    vid_id = f'upload_{token}'
    out_dir = os.path.join(work_dir, vid_id)
    os.makedirs(out_dir, exist_ok=True)
    out = os.path.join(out_dir, vid_id + '.mkv')
    # Video and audio only: no subtitle, data or attachment streams, cut at the cap.
    cmd = ['ffmpeg', '-nostdin', '-v', 'error', '-y', *_ffmpeg_input(meta['demuxer'], base + '.video'),
           '-map', '0:v:0', '-map', '0:a:0?', '-c', 'copy', '-sn', '-dn',
           '-t', str(MAX_SECONDS), '-f', 'matroska', 'file:' + out]
    try:
        subprocess.run(cmd, capture_output=True, timeout=_REMUX_TIMEOUT, check=True)
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired, OSError) as exc:
        _unlink(out)
        raise ValueError('The uploaded video could not be read') from exc
    return vid_id, out, meta


def run_job(job: dict, reporter, **pipeline_kwargs):
    """Run an upload job through the video pipeline; the files go either way."""
    from pipeline import LocalVideo, PipelineResult, run_extraction_pipeline

    url = job['url']
    work_dir = pipeline_kwargs.pop('work_dir', '/tmp')
    out = None
    try:
        try:
            vid_id, out, meta = prepare(url, job.get('user_id'), work_dir)
        except UploadUnavailable:
            return PipelineResult(error='The uploaded video is no longer on the server; share it again')
        except ValueError as exc:
            return PipelineResult(error=f'Error: {exc}')
        has_audio = meta.get('has_audio')
        file_name = display_file_name(meta.get('file_name') if isinstance(meta.get('file_name'), str) else '')
        local = LocalVideo(path=out, vid_id=vid_id, title=meta.get('title') or file_name or 'Uploaded video',
                           description=meta.get('text') or '', file_name=file_name,
                           has_audio=has_audio if isinstance(has_audio, bool) else None)
        return run_extraction_pipeline('', reporter, work_dir=work_dir, local_video=local, **pipeline_kwargs)
    finally:
        discard(url)
        if out:
            _unlink(out)


def prune(active_urls: set[str], now: float | None = None) -> int:
    """Delete stale partial uploads and uploads no active job will read."""
    now = time.time() if now is None else now
    removed = 0
    root = uploads_dir()
    for name in os.listdir(root):
        path = os.path.join(root, name)
        try:
            age = now - os.path.getmtime(path)
        except OSError:
            continue
        stem, _, ext = name.partition('.')
        if ext == 'part':
            stale = age > _PART_MAX_AGE
        elif ext in ('video', 'json') and _TOKEN_RE.match(stem):
            stale = age > _UPLOAD_MAX_AGE or (
                age > _ORPHAN_GRACE and URL_PREFIX + stem not in active_urls)
        else:
            continue
        if stale:
            _unlink(path)
            removed += 1
    return removed
