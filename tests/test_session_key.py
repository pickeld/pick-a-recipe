import os
import re
import stat
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest

from app_harness import result, run
from ui import session_key


SAMPLES = ('change-me-to-a-random-secret-key', 'your-secret', 'your-secure-secret-key')


@pytest.fixture
def storage(tmp_path, monkeypatch):
    data = tmp_path / 'data'
    legacy = tmp_path / 'ui'
    data.mkdir()
    legacy.mkdir()
    monkeypatch.setattr(session_key, '__file__', str(legacy / 'session_key.py'))
    monkeypatch.delenv('FLASK_SECRET_KEY', raising=False)
    return data / session_key.KEY_NAME, legacy / session_key.KEY_NAME


def put(path, value, mode=0o600):
    path.write_bytes(value)
    path.chmod(mode)


def test_explicit_key_is_not_trimmed_and_never_needs_storage(storage, monkeypatch):
    key = '  an explicit private setting\t'
    monkeypatch.setenv('FLASK_SECRET_KEY', key)
    monkeypatch.setenv('JWT_SECRET_KEY', 'a separate test setting')
    path, _ = storage
    assert session_key.get_or_create_session_key(path / 'missing') == key
    assert not path.exists()
    assert os.environ['JWT_SECRET_KEY'] == 'a separate test setting'


@pytest.mark.parametrize('value', [None, '', ' \t\n', *SAMPLES])
def test_first_start_and_reload(storage, monkeypatch, caplog, value):
    path, _ = storage
    if value is not None:
        monkeypatch.setenv('FLASK_SECRET_KEY', f'  {value}\t')
    with monkeypatch.context() as patch:
        patch.setattr(session_key.secrets, 'token_hex', lambda n: 'b' * (2 * n))
        key = session_key.get_or_create_session_key(path.parent)
    assert key == 'b' * 64
    assert path.read_text() == key
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert session_key.get_or_create_session_key(path.parent) == key
    assert list(path.parent.iterdir()) == [path]
    if value in SAMPLES:
        assert 'Ignoring a sample FLASK_SECRET_KEY' in caplog.text
        assert value not in caplog.text
    else:
        assert not caplog.records


def test_flask_uses_the_same_data_dir_key_after_restart(storage):
    path, legacy = storage
    probe = f'''
        from pathlib import Path
        import session_key
        session_key.__file__ = {str(legacy.with_name('session_key.py'))!r}
        from app import app
        emit(matches=app.secret_key == Path({str(path)!r}).read_text())
    '''
    for env_key in ('', 'your-secret'):
        proc = run(probe, DATA_DIR=str(path.parent), FLASK_SECRET_KEY=env_key, AUTH_MODE='local')
        assert result(proc)['matches']
        if not env_key:
            first_key = path.read_bytes()
    assert path.read_bytes() == first_key


@pytest.mark.parametrize('mode', [0o400, 0o600])
def test_reuses_a_safe_legacy_key(storage, mode):
    path, legacy = storage
    put(legacy, b'AB' * 32 + b'\n', mode)
    assert session_key.get_or_create_session_key(path.parent) == 'AB' * 32
    assert path.read_bytes() == b'AB' * 32
    legacy.unlink()
    put(legacy, b'c' * 64)
    assert session_key.get_or_create_session_key(path.parent) == 'AB' * 32


@pytest.mark.parametrize(('legacy_contents', 'mode'), [(b'a' * 64, 0o644), (b'invalid', 0o600)])
def test_unsafe_legacy_key_is_not_copied(storage, legacy_contents, mode):
    path, legacy = storage
    put(legacy, legacy_contents, mode)
    key = session_key.get_or_create_session_key(path.parent)
    assert re.fullmatch(r'[0-9a-f]{64}', key)
    assert key.encode() != legacy_contents
    assert path.read_text() == key
    assert legacy.read_bytes() == legacy_contents


@pytest.mark.parametrize('kind', ['public', 'unreadable', 'wrong-owner', 'symlink', 'dangling',
                                  'directory', 'fifo', 'empty', 'nonhex', 'oversized'])
def test_existing_unsafe_key_stops_startup(storage, monkeypatch, kind):
    path, legacy = storage
    put(legacy, b'c' * 64)  # An authoritative key must never fall back to legacy.
    if kind in ('symlink', 'dangling'):
        path.symlink_to(legacy if kind == 'symlink' else legacy / 'missing')
    elif kind == 'directory':
        path.mkdir()
    elif kind == 'fifo':
        os.mkfifo(path, 0o600)
    else:
        contents = {'empty': b'', 'nonhex': b'!' * 64, 'oversized': b'a' * 65}
        mode = {'public': 0o644, 'unreadable': 0o200}.get(kind, 0o600)
        put(path, contents.get(kind, b'a' * 64), mode)
        if kind == 'wrong-owner':
            monkeypatch.setattr(os, 'geteuid', lambda: path.stat().st_uid + 1)
    with pytest.raises(RuntimeError, match=r'FLASK_SECRET_KEY storage at ' + re.escape(str(path))):
        session_key.get_or_create_session_key(path.parent)
    assert list(path.parent.iterdir()) == [path]


def test_publication_failure_stops_startup_and_cleans_up(storage, monkeypatch):
    path, _ = storage

    def unwritable(*args):
        raise PermissionError('storage unavailable')

    monkeypatch.setattr(os, 'link', unwritable)
    with pytest.raises(RuntimeError, match=r'FLASK_SECRET_KEY.*storage unavailable'):
        session_key.get_or_create_session_key(path.parent)
    assert list(path.parent.iterdir()) == []


def test_overlapping_starts_use_the_same_complete_key(storage, monkeypatch):
    path, _ = storage
    link = os.link
    workers = 5
    barrier = Barrier(workers)

    def overlap(src, dest):
        info = os.stat(src)
        assert stat.S_IMODE(info.st_mode) == 0o600
        assert info.st_size == 64
        barrier.wait(timeout=10)
        link(src, dest)

    monkeypatch.setattr(os, 'link', overlap)
    with ThreadPoolExecutor(max_workers=workers) as pool:
        keys = list(pool.map(session_key.get_or_create_session_key, [path.parent] * workers))
    assert keys == [path.read_text()] * workers
    assert list(path.parent.iterdir()) == [path]
