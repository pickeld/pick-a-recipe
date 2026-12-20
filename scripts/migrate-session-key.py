"""Keep an existing private setting, or recover one from the old container.

Read Docker's JSON environment from stdin; never print any values.
"""

import json
import os
from pathlib import Path
import re
import sys
import tempfile


_SETTING = re.compile(r'^\s*(?:export\s+)?FLASK_SECRET_KEY\s*(?:=(.*))?$')
_SAMPLES = {'change-me-to-a-random-secret-key', 'your-secret', 'your-secure-secret-key'}


def is_private(value):
    return bool(value.strip()) and value.strip() not in _SAMPLES


def dotenv_value(value):
    value = (value or '').strip()
    quoted = re.fullmatch(r'''(['"])(.*?)\1\s*(?:#.*)?''', value)
    if quoted:
        if quoted[1] == '"':
            return quoted[2].replace(r'\t', '\t').replace(r'\r', '\r').replace(r'\n', '\n')
        return quoted[2]
    return re.split(r'\s+#', value, maxsplit=1)[0] if not value.startswith('#') else ''


def migrate(path, container_env):
    try:
        lines = path.read_text().splitlines(keepends=True)
    except FileNotFoundError:
        lines = []

    local = [_SETTING.fullmatch(line.rstrip('\r\n')) for line in lines]
    settings = [match for match in local if match is not None]
    if settings and is_private(dotenv_value(settings[-1][1])):
        return

    secret = next((line.partition('=')[2] for line in container_env
                   if line.startswith('FLASK_SECRET_KEY=')), '')
    if is_private(secret):
        # The env file is read by both Compose and the Portainer API deploy
        # script. Preserve only values both can read literally, not mangled keys.
        if (secret != secret.strip() or secret.startswith(('\'', '"', '#'))
                or any(c in secret for c in '\r\n$') or re.search(r'\s+#', secret)):
            raise SystemExit('[migrate-data] Existing FLASK_SECRET_KEY cannot be copied verbatim; '
                             'configure it explicitly before migrating.')
    elif not settings:
        return
    else:
        secret = ''

    body = ''.join(line for line, match in zip(lines, local) if match is None)
    if body and not body.endswith('\n'):
        body += '\n'
    body += f'FLASK_SECRET_KEY={secret}\n'
    # mkstemp creates a new owner-only file, even if the original was broader.
    with tempfile.NamedTemporaryFile(mode='w', dir=path.parent, prefix=f'{path.name}.',
                                     delete=False) as fh:
        temp_path = Path(fh.name)
        try:
            fh.write(body)
            fh.close()
            temp_path.replace(path)
        finally:
            temp_path.unlink(missing_ok=True)
    print('[migrate-data] Updated FLASK_SECRET_KEY in portainer/stack.env.local')


if __name__ == '__main__':
    migrate(Path(sys.argv[1]), json.load(sys.stdin))
