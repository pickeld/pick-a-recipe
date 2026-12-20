"""Resolve Flask's persistent cookie signing key (independent of mobile JWTs)."""

import logging
import os
import re
import secrets
import stat
import tempfile
from pathlib import Path


KEY_NAME = '.flask_secret_key'
_SAMPLE_KEYS = frozenset({
    'change-me-to-a-random-secret-key',
    'your-secret',
    'your-secure-secret-key',
})
_LOG = logging.getLogger(__name__)


def _check_private_file(info):
    mode = stat.S_IMODE(info.st_mode)
    if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
            or mode not in (0o400, 0o600)):
        raise ValueError('expected a regular file owned by the app user with mode 0600 or 0400')


def _read_key(path: Path) -> str | None:
    try:
        _check_private_file(path.lstat())
    except FileNotFoundError:
        return None
    # The descriptor check covers changes between lstat and open. Nonblocking
    # open also prevents a replaced file from hanging startup on a FIFO.
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, 'rb') as fh:
        _check_private_file(os.fstat(fh.fileno()))
        data = fh.read(66)
    if not re.fullmatch(rb'[0-9a-fA-F]{64}\n?', data):
        raise ValueError('expected a 64-digit hexadecimal key')
    return data.rstrip(b'\n').decode('ascii')


def _publish_key(path: Path, key: str) -> str:
    temp = tempfile.NamedTemporaryFile(dir=path.parent, prefix=f'{KEY_NAME}.', delete=False)
    try:
        with temp:
            os.fchmod(temp.fileno(), 0o600)
            temp.write(key.encode('ascii'))
            temp.flush()
            os.fsync(temp.fileno())
        # Create the final name only when its complete contents are ready,
        # without replacing another process's key.
        try:
            os.link(temp.name, path)
        except FileExistsError:
            winner = _read_key(path)
            if winner is None:
                raise ValueError('key disappeared during startup') from None
            return winner
        return key
    finally:
        os.unlink(temp.name)


def get_or_create_session_key(data_dir: str | Path) -> str:
    configured = os.environ.get('FLASK_SECRET_KEY', '')
    trimmed = configured.strip()
    if trimmed:
        if trimmed not in _SAMPLE_KEYS:
            return configured
        _LOG.warning('Ignoring a sample FLASK_SECRET_KEY; using persistent session-key storage')

    path = Path(data_dir) / KEY_NAME
    try:
        key = _read_key(path)
        if key is not None:
            return key

        legacy_path = Path(__file__).with_name(KEY_NAME)
        try:
            key = _read_key(legacy_path)
        except (OSError, ValueError):
            _LOG.warning('Could not reuse legacy Flask session key at %s', legacy_path)
            key = None
        return _publish_key(path, key if key is not None else secrets.token_hex(32))
    except (OSError, ValueError) as exc:
        raise RuntimeError(f'Cannot use FLASK_SECRET_KEY storage at {path}: {exc}') from None
