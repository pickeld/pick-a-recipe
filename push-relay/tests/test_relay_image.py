"""The image's build context is an allow-list: every copied file must be in it."""

from pathlib import Path

RELAY = Path(__file__).resolve().parent.parent


def test_every_copied_file_is_in_the_build_context():
    copied = set()
    for line in (RELAY / 'Dockerfile').read_text().splitlines():
        if line.startswith('COPY '):
            copied.update(line.split()[1:-1])
    allowed = {
        line[1:] for line in (RELAY / '.dockerignore').read_text().splitlines() if line.startswith('!')
    }
    assert copied and copied <= allowed, copied - allowed
    assert all((RELAY / name).is_file() for name in copied)


def test_every_relay_module_is_copied():
    copied = {name for line in (RELAY / 'Dockerfile').read_text().splitlines() if line.startswith('COPY ')
              for name in line.split()[1:-1]}
    assert {p.name for p in RELAY.glob('*.py')} <= copied
