#!/usr/bin/env python3
"""Write the compiled path configuration to the golden file and the app bundles.

    python scripts/export_path_config.py          # write every copy
    python scripts/export_path_config.py --check  # read-only; fail on a missing or stale copy

Run it after changing contracts/parity.yaml or the compiler in
ui/app_contract.py, and commit what it writes. The golden holds the exact
bytes GET /api/app/path-config serves at the newest bridge level. Each app
bundles the bytes served at the level it speaks, pinned in
<app root>/.bridge-level, as the fallback for a first launch offline. An app
copy is kept as soon as that app's root directory exists, and then the pin
is required.
"""

import argparse
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'ui'))

import app_contract  # noqa: E402

GOLDEN = 'contracts/generated/path-config.json'
# (app root, bundled copy): the copy is required once the app root exists.
APP_COPIES = (
    ('mobile/android-next', 'mobile/android-next/app/src/main/assets/json/path-configuration.json'),
    ('mobile/ios', 'mobile/ios/PickARecipe/Resources/path-configuration.json'),
)
# In each app root: the bridge level that app speaks. Raise it with the app's handlers for that level.
PIN_FILE = '.bridge-level'


def _compiled() -> tuple[int, dict[int, tuple[bytes, str]]]:
    """The api_level in contracts/bridge-contract.json and the response body served at every level."""
    bridge = app_contract.load_bridge_json(Path(app_contract.BRIDGE_JSON).read_bytes())
    app_contract.validate_bridge_contract(bridge)
    level = bridge['api_level']
    _, configs = app_contract.load_path_configs(Path(app_contract.PARITY_YAML), level)
    return level, configs


def expected_body(level: int | None = None) -> bytes:
    """The response body at bridge `level`; by default the newest, as in the golden."""
    api_level, configs = _compiled()
    if level is None:
        return configs[api_level][0]
    if level not in configs:
        raise ValueError(f'bridge level {level} is not between 1 and api_level {api_level}')
    return configs[level][0]


def pinned_level(root: Path, app: str, api_level: int) -> int:
    """The level in <app>/.bridge-level; a missing or invalid pin is an error, never the newest level."""
    path = root / app / PIN_FILE
    name = f'{app}/{PIN_FILE}'
    try:
        text = path.read_text(encoding='ascii').strip()
    except FileNotFoundError:
        raise ValueError(f'{name} is missing; write the bridge level that app speaks') from None
    except (OSError, UnicodeDecodeError) as exc:
        raise ValueError(f'{name} cannot be read: {exc}') from exc
    if not re.fullmatch(r'[1-9][0-9]*', text) or int(text) > api_level:
        raise ValueError(f'{name} must hold a bridge level from 1 to api_level {api_level}, got {text!r}')
    return int(text)


def _expected(root: Path) -> list[tuple[Path, bytes]]:
    api_level, configs = _compiled()
    targets = [(root / GOLDEN, configs[api_level][0])]
    for app, copy in APP_COPIES:
        if (root / app).is_dir():
            targets.append((root / copy, configs[pinned_level(root, app, api_level)][0]))
    return targets


def _outdated(targets: list[tuple[Path, bytes]]) -> list[tuple[Path, bytes, str]]:
    problems = []
    for path, body in targets:
        if not path.is_file():
            problems.append((path, body, 'missing'))
        elif path.read_bytes() != body:
            problems.append((path, body, 'stale'))
    return problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('--check', action='store_true',
                        help='write nothing; exit 1 if any copy is missing or stale')
    parser.add_argument('--root', type=Path, default=ROOT,
                        help='where the copies live (default: this repository)')
    args = parser.parse_args(argv)
    try:
        targets = _expected(args.root)
    except (OSError, ValueError) as exc:
        print(f'export_path_config: {exc}', file=sys.stderr)
        return 1
    outdated = _outdated(targets)
    for path, body, problem in outdated:
        name = path.relative_to(args.root).as_posix()
        if args.check:
            print(f'export_path_config: {name} is {problem}', file=sys.stderr)
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(body)
            print(f'wrote {name}')
    if args.check and outdated:
        print('Run python scripts/export_path_config.py and commit the result.', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
