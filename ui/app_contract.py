"""Rules for the native-app contract files in contracts/.

contracts/parity.yaml says how the native apps present each web route and
contracts/bridge-contract.json describes the bridge. The checks live here,
importable without Flask, so tests, server startup and the path-config export
apply the same rules.
"""

import json
import os
import re

import yaml

CONTRACTS_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'contracts')
PARITY_YAML = os.path.join(CONTRACTS_DIR, 'parity.yaml')
BRIDGE_JSON = os.path.join(CONTRACTS_DIR, 'bridge-contract.json')
APP_COMPAT_JSON = os.path.join(CONTRACTS_DIR, 'app-compat.json')

TOP_LEVEL_KEYS = ('tabs', 'native_root_tabs', 'rules')
PRESENTATIONS = {'native_auth', 'external', 'push', 'replace_root', 'fullscreen', 'modal'}
UNTITLED_PRESENTATIONS = {'native_auth', 'external'}
REQUIRED_RULE_FIELDS = ('pattern', 'presentation', 'tab', 'title_key', 'pull_to_refresh', 'since')
OPTIONAL_RULE_FIELDS = ('read_only',)
REQUIRED_COMPONENTS = ('clipboard',)
REQUIRED_EVENTS = ('navigate', 'overlayState', 'visitProposed')
# Tabs whose root screen both apps build natively. parity.yaml is exempt from the
# mobile-impact gate and this file is not, so a new native root starts here.
NATIVE_ROOT_SCREENS = frozenset({'more'})

LITERAL_SEGMENT = re.compile(r'[A-Za-z0-9_-]+')
PARAM_SEGMENT = re.compile(r':[A-Za-z_][A-Za-z0-9_]*')
_MERGE_TAG = 'tag:yaml.org,2002:merge'


class _UniqueKeyLoader(yaml.SafeLoader):
    """SafeLoader that rejects duplicate, unhashable and merge (<<) keys."""

    def construct_mapping(self, node, deep=False):
        seen = set()
        for key_node, _ in node.value:
            # Checked before construction: SafeLoader flattens merges silently.
            if key_node.tag == _MERGE_TAG:
                raise yaml.constructor.ConstructorError(
                    'while constructing a mapping', node.start_mark,
                    'merge keys (<<) are not supported; write the fields out',
                    key_node.start_mark)
            key = self.construct_object(key_node, deep=deep)
            try:
                hash(key)
            except TypeError:
                raise yaml.constructor.ConstructorError(
                    'while constructing a mapping', node.start_mark,
                    'found unhashable key', key_node.start_mark) from None
            if key in seen:
                raise yaml.constructor.ConstructorError(
                    None, None, f'duplicate key {_show(key)}', key_node.start_mark)
            seen.add(key)
        return super().construct_mapping(node, deep=deep)


def load_parity_yaml(text: str) -> object:
    return yaml.load(text, Loader=_UniqueKeyLoader)


def _reject_duplicate_pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f'duplicate key {key!r}')
        result[key] = value
    return result


def load_bridge_json(text: str | bytes) -> object:
    return json.loads(text, object_pairs_hook=_reject_duplicate_pairs)


def _is_bool(value):
    return type(value) is bool


def _is_int(value):
    return type(value) is int


def _show(value):
    """repr(), except for ints too long to print; YAML hex, binary and base-60 ints load at any length."""
    try:
        return repr(value)
    except ValueError:
        if _is_int(value):
            return f'<int of {value.bit_length()} bits>'
        return f'<{type(value).__name__}>'


def _keys(keys):
    """List keys of any type in a stable order."""
    return '[' + ', '.join(sorted(_show(k) for k in keys)) + ']'


def _tab_ids(data, key, errors, allow_empty):
    """The tab ids under key, or None when the value is malformed."""
    tabs = data.get(key)
    if (not isinstance(tabs, list) or (not tabs and not allow_empty)
            or not all(isinstance(t, str) and t for t in tabs)):
        kind = 'list' if allow_empty else 'non-empty list'
        errors.append(f'{key} must be a {kind} of strings')
        return None
    if len(set(tabs)) != len(tabs):
        errors.append(f'tab ids in {key} must be unique: {tabs}')
    return tabs


def _segments(pattern):
    """Split a route pattern into segments; '/' has none."""
    return [] if pattern == '/' else pattern[1:].split('/')


def _overlaps(a, b):
    return len(a) == len(b) and all(
        x.startswith(':') or y.startswith(':') or x.lower() == y.lower()
        for x, y in zip(a, b))


def validate_parity(data: object) -> list[str]:
    """Return every problem in a parsed contracts/parity.yaml; empty means valid."""
    if not isinstance(data, dict):
        return ['parity.yaml must be a mapping']
    errors = []
    unknown = set(data) - set(TOP_LEVEL_KEYS)
    if unknown:
        errors.append(f'unknown top-level keys: {_keys(unknown)}')

    tabs = _tab_ids(data, 'tabs', errors, allow_empty=False) or []
    native_roots = _tab_ids(data, 'native_root_tabs', errors, allow_empty=True)
    rejected_roots = set()
    if native_roots is not None:
        outside = [t for t in dict.fromkeys(native_roots) if t not in tabs]
        if outside:
            errors.append(f'native_root_tabs {outside} are not in tabs')
        unbuilt = [t for t in dict.fromkeys(native_roots)
                   if t in tabs and t not in NATIVE_ROOT_SCREENS]
        if unbuilt:
            errors.append(f'native_root_tabs {unbuilt} have no native screen in the apps; '
                          f'add one and list it in NATIVE_ROOT_SCREENS in ui/app_contract.py')
        rejected_roots = set(outside) | set(unbuilt)

    rules = data.get('rules')
    if not isinstance(rules, list) or not rules:
        errors.append('rules must be a non-empty list')
        rules = []

    patterns = {}
    roots = {}
    for index, rule in enumerate(rules):
        if not isinstance(rule, dict):
            errors.append(f'rules[{index}] must be a mapping')
            continue
        label = f"rule {_show(rule.get('pattern', index))}"
        missing = [f for f in REQUIRED_RULE_FIELDS if f not in rule]
        if missing:
            errors.append(f'{label}: missing fields {missing}')
        unknown = set(rule) - set(REQUIRED_RULE_FIELDS) - set(OPTIONAL_RULE_FIELDS)
        if unknown:
            errors.append(f'{label}: unknown fields {_keys(unknown)}')

        pattern = rule.get('pattern')
        segments = None
        if not isinstance(pattern, str) or not pattern.startswith('/'):
            errors.append(f"{label}: pattern must be a string starting with '/'")
        else:
            bad = [s for s in _segments(pattern)
                   if not (LITERAL_SEGMENT.fullmatch(s) or PARAM_SEGMENT.fullmatch(s))]
            if bad:
                errors.append(f'{label}: segments {bad} must be letters, digits, _ or -, '
                              'or a whole :param')
            elif pattern in patterns:
                errors.append(f'{label}: duplicate pattern')
            else:
                segments = _segments(pattern)
                patterns[pattern] = segments

        presentation = rule.get('presentation')
        if not (isinstance(presentation, str) and presentation in PRESENTATIONS):
            errors.append(f'{label}: presentation must be one of {sorted(PRESENTATIONS)}')
            presentation = None

        tab = rule.get('tab')
        tab_rejected = tab is not None and not isinstance(tab, str)
        if tab_rejected:
            errors.append(f'{label}: tab must be a tab id or null')
            tab = None
        elif tab is not None and tab not in tabs:
            errors.append(f'{label}: tab {tab!r} is not in tabs')

        title_key = rule.get('title_key')
        if title_key is None:
            if 'title_key' in rule and presentation and presentation not in UNTITLED_PRESENTATIONS:
                errors.append(f'{label}: title_key may be null only for {sorted(UNTITLED_PRESENTATIONS)}')
        elif not isinstance(title_key, str) or not title_key:
            errors.append(f'{label}: title_key must be a non-empty string or null')

        if 'pull_to_refresh' in rule and not _is_bool(rule['pull_to_refresh']):
            errors.append(f'{label}: pull_to_refresh must be true or false')
        since = rule.get('since')
        if 'since' in rule and not (_is_int(since) and since >= 1):
            errors.append(f'{label}: since must be a positive integer')
        if 'read_only' in rule and not _is_bool(rule['read_only']):
            errors.append(f'{label}: read_only must be true or false')

        if presentation == 'replace_root':
            if segments and any(s.startswith(':') for s in segments):
                errors.append(f'{label}: a replace_root pattern cannot contain :params')
            if tab is None and not tab_rejected:
                errors.append(f'{label}: replace_root needs a tab')
            elif tab in tabs:
                roots.setdefault(tab, []).append(pattern)

    # A malformed native_root_tabs leaves no way to tell which tabs need a root.
    checked_tabs = [] if native_roots is None else dict.fromkeys(tabs)
    for tab in checked_tabs:
        count = len(roots.get(tab, []))
        if tab in rejected_roots:
            continue
        if tab in native_roots:
            if count:
                errors.append(f'tab {tab!r} has a native root, so it takes no replace_root rule')
        elif count != 1:
            errors.append(f'tab {tab!r} needs exactly one replace_root rule, found {count}')

    checked = list(patterns.items())
    for i, (a, a_segments) in enumerate(checked):
        for b, b_segments in checked[i + 1:]:
            if _overlaps(a_segments, b_segments):
                errors.append(f'patterns {a!r} and {b!r} overlap; one URL would match both')
    return errors


def validate_bridge_contract(data: object) -> None:
    """Raise ValueError listing every problem in a parsed bridge-contract.json."""
    errors = []
    if not isinstance(data, dict):
        raise ValueError('bridge-contract.json must be an object')
    level = data.get('api_level')
    if not (_is_int(level) and level >= 1):
        errors.append('api_level must be an integer of at least 1')
    for section, required in (('components', REQUIRED_COMPONENTS), ('events', REQUIRED_EVENTS)):
        entries = data.get(section)
        if not isinstance(entries, dict):
            errors.append(f'{section} must be an object')
            continue
        for name in required:
            if name not in entries:
                errors.append(f'{section} must include {name!r}')
    if errors:
        raise ValueError('Invalid bridge-contract.json:\n- ' + '\n- '.join(errors))


def assert_since_within_api_level(rules: list[dict], api_level: int) -> None:
    """A rule gated above the current bridge level would never reach any app."""
    too_new = [
        f"{_show(rule['pattern'])} has since {_show(rule['since'])}"
        for rule in rules
        if _is_int(rule.get('since')) and rule['since'] > api_level
    ]
    if too_new:
        raise AssertionError(
            f'Rules above bridge api_level {api_level} (bump api_level in '
            'contracts/bridge-contract.json with the capability): ' + ', '.join(too_new)
        )
