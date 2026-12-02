#!/usr/bin/env python3
"""Write the compiled path configuration to the golden file and the app bundles.

    python scripts/export_path_config.py          # write every copy
    python scripts/export_path_config.py --check  # read-only; fail on a missing or stale copy

Run it after changing contracts/parity.yaml or the compiler in
ui/app_contract.py, and commit what it writes. Every copy holds the exact
bytes GET /api/app/path-config serves at the newest bridge level; the apps
bundle theirs as the fallback for a first launch offline. An app copy is kept
as soon as that app's root directory exists.
"""

import argparse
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


def expected_body() -> bytes:
    """The response body for the bridge api_level in contracts/bridge-contract.json."""
    bridge = app_contract.load_bridge_json(Path(app_contract.BRIDGE_JSON).read_bytes())
    app_contract.validate_bridge_contract(bridge)
    level = bridge['api_level']
    _, configs = app_contract.load_path_configs(Path(app_contract.PARITY_YAML), level)
    return configs[level][0]


def _targets(root: Path) -> list[Path]:
    return [root / GOLDEN] + [root / copy for app, copy in APP_COPIES if (root / app).is_dir()]


def _outdated(root: Path, body: bytes) -> list[tuple[Path, str]]:
    problems = []
    for path in _targets(root):
        if not path.is_file():
            problems.append((path, 'missing'))
        elif path.read_bytes() != body:
            problems.append((path, 'stale'))
    return problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('--check', action='store_true',
                        help='write nothing; exit 1 if any copy is missing or stale')
    parser.add_argument('--root', type=Path, default=ROOT,
                        help='where the copies live (default: this repository)')
    args = parser.parse_args(argv)
    try:
        body = expected_body()
    except (OSError, ValueError) as exc:
        print(f'export_path_config: {exc}', file=sys.stderr)
        return 1
    outdated = _outdated(args.root, body)
    for path, problem in outdated:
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
