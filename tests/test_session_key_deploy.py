"""Verify tracked defaults and run the migration with local command doubles."""

import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys

import pytest
import yaml


ROOT = Path(__file__).resolve().parents[1]
PRIVATE = 'synthetic-migration-key+9=' * 4
SAMPLES = ('change-me-to-a-random-secret-key', 'your-secret', 'your-secure-secret-key')


@pytest.mark.parametrize('path', ['docker-compose.yml', 'docker-compose.srv2.yml',
                                 'portainer/stack.yml', 'portainer/stack.dev.yml', 'README.md'])
def test_compose_leaves_key_optional_and_mounts_data(path):
    body = (ROOT / path).read_text()
    if path == 'README.md':
        body = body.split('```yaml\n', 1)[1].split('```', 1)[0]
    service, = yaml.safe_load(body)['services'].values()
    env = service['environment']
    if isinstance(env, list):
        env = dict(value.split('=', 1) for value in env)
    assert env['FLASK_SECRET_KEY'] == '${FLASK_SECRET_KEY:-}'
    assert any(mount.endswith(':/app/data') for mount in service['volumes'])


@pytest.mark.parametrize('path', ['.env.example', 'portainer/stack.env'])
def test_env_templates_leave_key_blank(path):
    lines = (ROOT / path).read_text().splitlines()
    assert [line for line in lines if line.startswith('FLASK_SECRET_KEY=')] == ['FLASK_SECRET_KEY=']


FAKE_COMMAND = r'''
import json, os, sys
from pathlib import Path

command = Path(sys.argv[0]).name
if command == 'hostname':
    print('127.0.0.1')
if command != 'docker':
    sys.exit(0)  # curl and sleep are also stubbed; no network and no waiting.
args = sys.argv[1:]
if args[0] == 'ps' and os.environ['OLD_CONTAINER'] == 'yes':
    print('pick-a-recipe')
elif args[0] == 'inspect':
    print(os.environ['OLD_ENV_JSON'])
elif args[0] == 'run' and '-i' in args:
    payload = sys.stdin.read()
    if 'alpine' in args:
        Path('synced.env').write_text(payload)
elif args[0] == 'compose' and 'up' in args:
    assert 'FLASK_SECRET_KEY' not in os.environ, 'inherited setting would override --env-file'
    Path('compose.env').write_bytes(Path(args[args.index('--env-file') + 1]).read_bytes())
'''


@pytest.mark.parametrize(('local', 'old', 'expected'), [
    ('', PRIVATE, PRIVATE),
    ('FLASK_SECRET_KEY=   # left blank\n', PRIVATE, PRIVATE),
    ('FLASK_SECRET_KEY=\t\n', None, ''),
    ('FLASK_SECRET_KEY="\\t"\n', PRIVATE, PRIVATE),
    ('', None, None),
    ('FLASK_SECRET_KEY=operator-owned\n', PRIVATE, 'operator-owned'),
    *((f'FLASK_SECRET_KEY=" {sample} " # old example\n', PRIVATE, PRIVATE) for sample in SAMPLES),
    *((f'FLASK_SECRET_KEY={sample}\n', f'  {sample}\t', '') for sample in SAMPLES),
    ('', 'your-secret', None),
])
def test_direct_migration_uses_post_migration_env(tmp_path, local, old, expected):
    for filename in ('scripts/migrate-legacy-data.sh', 'scripts/migrate-session-key.py',
                     'scripts/portainer-migrate.sh', 'portainer/stack.yml'):
        dst = tmp_path / filename
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / filename, dst)
    bin_dir = tmp_path / 'bin'
    bin_dir.mkdir()
    for name in ('docker', 'curl', 'sleep', 'hostname'):
        fake = bin_dir / name
        fake.write_text(f'#!{sys.executable}\n{FAKE_COMMAND}')
        fake.chmod(0o700)
    settings = tmp_path / 'portainer/stack.env.local'
    settings.write_text(f'LOG_LEVEL=debug\n{local}')
    env = dict(os.environ, PATH=f'{bin_dir}{os.pathsep}{os.environ["PATH"]}',
               OLD_CONTAINER='no' if old is None else 'yes', FLASK_SECRET_KEY='stale-shell-value',
               OLD_ENV_JSON=json.dumps([] if old is None else [f'FLASK_SECRET_KEY={old}']),
               PORTAINER_URL='')
    proc = subprocess.run(['bash', 'scripts/portainer-migrate.sh'], cwd=tmp_path, env=env,
                          capture_output=True, text=True, timeout=20)
    assert proc.returncode == 0, proc.stderr
    assignment = '' if expected is None else f'FLASK_SECRET_KEY={expected}\n'
    assert settings.read_text() == f'LOG_LEVEL=debug\n{assignment}'
    assert (tmp_path / 'synced.env').read_text() == assignment
    assert (tmp_path / 'compose.env').read_bytes() == settings.read_bytes()
    if expected == PRIVATE:
        assert stat.S_IMODE(settings.stat().st_mode) == 0o600
    assert PRIVATE not in proc.stdout + proc.stderr
