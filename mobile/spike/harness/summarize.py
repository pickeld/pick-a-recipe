#!/usr/bin/env python3
"""Manifests, sample validation and the run summary for the P1-0 spike.

P1-0 navigator spike only; never merged. Standard library only, plus
jsonschema when it is installed (CI installs it; without it a reduced check of
required fields and enums runs instead).

    summarize.py init --out DIR --job android-api35 --platform android --profile smoke
    summarize.py variant --manifest DIR/manifest.json --variant android-hotwire --status absent --reason "no build.gradle.kts"
    summarize.py set --manifest DIR/manifest.json device.api_level=35 toolchain.jdk=17
    summarize.py collect --samples SERVER_OUT/samples.jsonl --out DIR
    summarize.py finish --manifest DIR/manifest.json
    summarize.py validate FILE...
    summarize.py aggregate --in ARTIFACTS --out SUMMARY_DIR
    summarize.py check-contract

Absent variants and missing samples are reported as such and never count as passes.
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import re
import sys
import time
from collections import defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
SPIKE = HERE.parent
REPO = SPIKE.parents[1]
SCHEMA = json.loads((SPIKE / 'shared' / 'metrics.schema.json').read_text())
SCENARIOS = json.loads((SPIKE / 'shared' / 'scenarios.json').read_text())
COLUMNS = SCHEMA['sample_columns']


def now() -> str:
    return time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())


# Validation

def _validator(name: str):
    try:
        import jsonschema
    except ImportError:
        return None
    schema = dict(SCHEMA)
    schema.pop('oneOf', None)
    schema['$ref'] = f'#/$defs/{name}'
    return jsonschema.Draft202012Validator(schema, format_checker=jsonschema.FormatChecker())


_VALIDATORS = {name: _validator(name) for name in ('sample', 'manifest')}


def _reduced_errors(record: dict, name: str) -> list[str]:
    definition = SCHEMA['$defs'][name]
    errors = [f'missing {key}' for key in definition['required'] if key not in record]
    errors += [f'unexpected {key}' for key in record if key not in definition['properties']]
    for key, rule in definition['properties'].items():
        if key in record:
            if 'enum' in rule and record[key] not in rule['enum']:
                errors.append(f'{key}={record[key]!r} not in {rule["enum"]}')
            if 'const' in rule and record[key] != rule['const']:
                errors.append(f'{key} must be {rule["const"]!r}')
    return errors


def errors_for(record: object, name: str) -> list[str]:
    if not isinstance(record, dict):
        return ['not an object']
    validator = _VALIDATORS[name]
    if validator is None:
        return _reduced_errors(record, name)
    return [f'{"/".join(map(str, e.absolute_path)) or "(root)"}: {e.message}' for e in validator.iter_errors(record)]


def read_samples(path: Path) -> tuple[list[dict], list[str]]:
    samples, problems = [], []
    if not path.exists():
        return samples, problems
    for number, line in enumerate(path.read_text(encoding='utf-8').splitlines(), 1):
        if not line.strip():
            continue
        try:
            record = json.loads(line)
        except json.JSONDecodeError as error:
            problems.append(f'{path}:{number}: {error}')
            continue
        errors = errors_for(record, 'sample')
        if errors:
            problems.append(f'{path}:{number}: ' + '; '.join(errors))
        else:
            samples.append(record)
    return samples, problems


def write_csv(path: Path, samples: list[dict]) -> None:
    with open(path, 'w', newline='', encoding='utf-8') as handle:
        writer = csv.writer(handle)
        writer.writerow(COLUMNS)
        for sample in samples:
            writer.writerow([';'.join(sample[c]) if c == 'evidence' else ('' if sample[c] is None else sample[c]) for c in COLUMNS])


# Manifests

def load(path: Path) -> dict:
    return json.loads(path.read_text(encoding='utf-8'))


def save(path: Path, manifest: dict) -> None:
    path.write_text(json.dumps(manifest, indent=2, sort_keys=True) + '\n', encoding='utf-8')


def parse_value(raw: str) -> object:
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return raw


def cmd_init(args) -> int:
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    variants = [name for name, v in SCENARIOS['variants'].items() if v['platform'] == args.platform]
    manifest = {
        'schema': 'par-spike-manifest/1', 'run_id': args.run_id, 'source_sha': args.source_sha,
        'job': args.job, 'platform': args.platform, 'profile': args.profile,
        'started_at': now(), 'finished_at': None, 'runner': {}, 'toolchain': {}, 'device': {},
        'frontend_dist_sha256': None,
        'variants': [{'variant': v, 'status': 'pending', 'reason': 'not started'} for v in variants],
        'notes': [],
    }
    save(out / 'manifest.json', manifest)
    (out / 'samples.jsonl').touch()
    write_csv(out / 'samples.csv', [])
    print(out / 'manifest.json')
    return 0


def cmd_variant(args) -> int:
    path = Path(args.manifest)
    manifest = load(path)
    entry = next((v for v in manifest['variants'] if v['variant'] == args.variant), None)
    if entry is None:
        print(f'unknown variant {args.variant}', file=sys.stderr)
        return 2
    entry.update(status=args.status, reason=args.reason)
    if args.samples is not None:
        entry['samples'] = args.samples
    save(path, manifest)
    return 0


def cmd_set(args) -> int:
    path = Path(args.manifest)
    manifest = load(path)
    for assignment in args.assignments:
        key, _, raw = assignment.partition('=')
        target = manifest
        *parents, leaf = key.split('.')
        for part in parents:
            target = target.setdefault(part, {})
        target[leaf] = parse_value(raw)
    if args.note:
        manifest['notes'].append(args.note)
    save(path, manifest)
    return 0


def cmd_finish(args) -> int:
    path = Path(args.manifest)
    manifest = load(path)
    manifest['finished_at'] = now()
    for entry in manifest['variants']:
        if entry['status'] == 'pending':
            entry.update(status='test_failed', reason=f'job ended before this variant finished ({entry["reason"]})')
    save(path, manifest)
    errors = errors_for(manifest, 'manifest')
    for error in errors:
        print(f'{path}: {error}', file=sys.stderr)
    return 1 if errors else 0


def cmd_collect(args) -> int:
    out = Path(args.out)
    samples, problems = read_samples(Path(args.samples))
    existing, old_problems = read_samples(out / 'samples.jsonl')
    merged = existing + [s for s in samples if s not in existing]
    with open(out / 'samples.jsonl', 'w', encoding='utf-8') as handle:
        for sample in merged:
            handle.write(json.dumps(sample, sort_keys=True) + '\n')
    write_csv(out / 'samples.csv', merged)
    for problem in problems + old_problems:
        print(problem, file=sys.stderr)
    print(f'{len(samples)} valid, {len(problems)} rejected, {len(merged)} in {out}')
    return 1 if problems else 0


def cmd_validate(args) -> int:
    failed = False
    for name in args.files:
        path = Path(name)
        if path.suffix == '.jsonl':
            samples, problems = read_samples(path)
            for problem in problems:
                print(problem, file=sys.stderr)
            print(f'{path}: {len(samples)} valid samples, {len(problems)} invalid')
            failed |= bool(problems)
        else:
            errors = errors_for(load(path), 'manifest')
            for error in errors:
                print(f'{path}: {error}', file=sys.stderr)
            print(f'{path}: {"invalid" if errors else "valid"} manifest')
            failed |= bool(errors)
    return 1 if failed else 0


# Aggregation

def percentile(values: list[float], fraction: float) -> float | None:
    """Linear interpolation between closest ranks, as numpy's default."""
    if not values:
        return None
    ordered = sorted(values)
    position = (len(ordered) - 1) * fraction
    low, high = math.floor(position), math.ceil(position)
    return ordered[low] + (ordered[high] - ordered[low]) * (position - low)


GROUP_KEYS = ('platform', 'api_level', 'variant', 'scenario', 'case', 'metric', 'pool', 'locale', 'cache', 'block')


def numeric(sample: dict) -> float | None:
    value = sample['value']
    if isinstance(value, bool) or value is None or sample['outcome'] not in ('pass', 'fail'):
        return None
    return float(value)


def group(samples: list[dict]) -> list[dict]:
    groups: dict[tuple, list[dict]] = defaultdict(list)
    for sample in samples:
        groups[tuple(sample[k] for k in GROUP_KEYS)].append(sample)
    rows = []
    for key, members in sorted(groups.items(), key=lambda item: tuple('' if v is None else str(v) for v in item[0])):
        values = [v for v in map(numeric, members) if v is not None]
        outcomes = defaultdict(int)
        for member in members:
            outcomes[member['outcome']] += 1
        rows.append({
            **dict(zip(GROUP_KEYS, key)),
            'n': len(members), 'pass': outcomes['pass'], 'fail': outcomes['fail'], 'error': outcomes['error'],
            'unmeasured': outcomes['unmeasured'], 'deferred_ios': outcomes['deferred-ios'],
            'p50': percentile(values, 0.5), 'p90': percentile(values, 0.9),
            'reasons': sorted({m['reason'] for m in members if m['outcome'] != 'pass' and m['reason']})[:5],
        })
    return rows


def pool_gate(samples: list[dict], profile: str) -> dict:
    gate = SCENARIOS['pool_gate']
    blocks_needed = SCENARIOS['profiles'][profile]['blocks']
    per_block_needed = SCENARIOS['profiles'][profile]['push_samples_per_block']
    decisions = {}
    levels = sorted({s['api_level'] for s in samples if s['variant'] == 'android-navigator'})
    for level in levels:
        mine = [s for s in samples if s['variant'] == 'android-navigator' and s['api_level'] == level]
        push = [s for s in mine if s['metric'] == gate['metric'] and s['cache'] == gate['cache']]
        blocks = []
        for block in range(1, blocks_needed + 1):
            entry = {'block': block}
            for pool in ('off', 'standby'):
                values = [v for v in map(numeric, (s for s in push if s['pool'] == pool and s['block'] == block)) if v is not None]
                entry[pool] = {'n': len(values), 'p90': percentile(values, 0.9)}
            off, on = entry['off']['p90'], entry['standby']['p90']
            if off is None or on is None or min(entry['off']['n'], entry['standby']['n']) < per_block_needed:
                entry['holds'] = None
            else:
                gain = off - on
                entry.update(gain_ms=gain, gain_ratio=gain / off if off else None)
                entry['holds'] = gain >= gate['min_p90_gain_ms'] and off > 0 and gain / off >= gate['min_p90_gain_ratio']
            blocks.append(entry)

        def memory(pool: str) -> float | None:
            # The standby's page lives in the shared renderer, so the delta sums every listed metric's mean.
            means = []
            for metric in gate['memory_metrics']:
                values = [v for v in map(numeric, (s for s in mine if s['metric'] == metric and s['pool'] == pool)) if v is not None]
                if not values:
                    return None
                means.append(sum(values) / len(values))
            return sum(means)

        mem_off, mem_on = memory('off'), memory('standby')
        delta = None if mem_off is None or mem_on is None else mem_on - mem_off

        def failures(pool: str) -> int:
            return sum(1 for s in mine if s['pool'] == pool and s['outcome'] in ('fail', 'error'))

        regression = failures('standby') > failures('off')
        if any(b['holds'] is None for b in blocks) or delta is None:
            decision = 'undecided: not enough samples in every block, or no memory measurement'
        elif all(b['holds'] for b in blocks) and delta <= gate['max_memory_delta_mib'] and not regression:
            decision = gate['decision_if_met']
        else:
            decision = gate['decision_otherwise']
        decisions[str(level)] = {'blocks': blocks, 'memory_delta_mib': delta, 'correctness_regression': regression, 'decision': decision}
    overall = {d['decision'] for d in decisions.values()}
    return {
        'thresholds': gate,
        'per_api_level': decisions,
        'android': overall.pop() if len(overall) == 1 else ('undecided: API levels disagree' if overall else 'undecided: no android-navigator samples'),
        'android-hotwire': 'n/a (Hotwire has no added pool; not zero benefit)',
    }


def coverage(manifests: list[dict], samples: list[dict]) -> list[dict]:
    """Every expected (job, variant, scenario) with what happened to it."""
    rows = []
    harness = [s for s in SCENARIOS['scenarios'] if s['driver'] in ('harness', 'workflow') and s['status'] == 'active']
    deferred = [s['id'] for s in SCENARIOS['scenarios'] if s['status'] == 'deferred-ios']
    for manifest in manifests:
        level = manifest.get('device', {}).get('api_level')
        for entry in manifest['variants']:
            for scenario in harness:
                found = [s for s in samples if s['variant'] == entry['variant'] and s['scenario'] == scenario['id'] and s['api_level'] == level]
                if entry['status'] != 'tested':
                    state = entry['status']
                elif not found:
                    state = 'missing'
                elif any(s['outcome'] in ('fail', 'error') for s in found):
                    state = 'failed'
                elif all(s['outcome'] == 'pass' for s in found):
                    state = 'passed'
                else:
                    state = 'partial'
                rows.append({'job': manifest['job'], 'api_level': level, 'variant': entry['variant'], 'scenario': scenario['id'], 'state': state, 'samples': len(found), 'reason': entry['reason'] if entry['status'] != 'tested' else ''})
    rows += [{'job': '-', 'api_level': None, 'variant': '-', 'scenario': d, 'state': 'deferred-ios', 'samples': 0, 'reason': 'iOS parked'} for d in deferred]
    return rows


def fmt(value) -> str:
    if value is None:
        return '–'
    if isinstance(value, float):
        return f'{value:.1f}'
    return str(value)


def cmd_aggregate(args) -> int:
    root = Path(args.input)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    manifests, problems, samples = [], [], []
    for path in sorted(root.rglob('manifest.json')):
        manifest = load(path)
        errors = errors_for(manifest, 'manifest')
        problems += [f'{path}: {e}' for e in errors]
        manifest['_path'] = str(path.relative_to(root))
        manifests.append(manifest)
    # A lane's samples.jsonl and its server/samples.jsonl hold the same samples; count each once.
    seen = set()
    for path in sorted(root.rglob('samples.jsonl')):
        found, bad = read_samples(path)
        for sample in found:
            key = json.dumps(sample, sort_keys=True)
            if key not in seen:
                seen.add(key)
                samples.append(sample)
        problems += bad
    profiles = {m['profile'] for m in manifests} or {'smoke'}
    profile = 'full' if 'full' in profiles else 'smoke'
    rows = group(samples)
    summary = {
        'schema': 'par-spike-summary/1', 'generated_at': now(), 'profile': profile,
        'jobs': [{k: m.get(k) for k in ('job', 'platform', 'source_sha', 'device', 'toolchain', 'variants', 'notes', '_path')} for m in manifests],
        'groups': rows, 'coverage': coverage([m for m in manifests if m['platform'] == 'android'], samples),
        'pool_gate': pool_gate(samples, profile), 'invalid': problems,
    }
    (out / 'summary.json').write_text(json.dumps(summary, indent=2, sort_keys=True) + '\n')
    with open(out / 'summary.csv', 'w', newline='', encoding='utf-8') as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]) if rows else list(GROUP_KEYS))
        writer.writeheader()
        for row in rows:
            writer.writerow({**row, 'reasons': ' | '.join(row.get('reasons', []))})

    lines = [f'# P1-0 spike summary ({profile})', '']
    lines += ['## Jobs and variants', '', '| Job | Variant | Status | Reason |', '|---|---|---|---|']
    for manifest in manifests:
        for entry in manifest['variants']:
            lines.append(f'| {manifest["job"]} | {entry["variant"]} | {entry["status"]} | {entry["reason"]} |')
    lines += ['', '## Push-to-paint (ms)', '', '| API | Variant | Pool | Locale | Cache | Block | n | fail | p50 | p90 |', '|---|---|---|---|---|---|---|---|---|---|']
    for row in rows:
        if row['metric'] == 'push_to_paint_ms':
            lines.append(f'| {row["api_level"]} | {row["variant"]} | {row["pool"]} | {row["locale"]} | {row["cache"]} | {fmt(row["block"])} | {row["n"]} | {row["fail"] + row["error"]} | {fmt(row["p50"])} | {fmt(row["p90"])} |')
    gate = summary['pool_gate']
    lines += ['', '## Pool gate', '']
    if profile == 'smoke':
        lines.append('Smoke profile: one block of a few samples per condition. Not decision evidence; run the full profile.')
        lines.append('')
    lines += [f'- Android: **{gate["android"]}**', f'- Hotwire: {gate["android-hotwire"]}']
    for level, decision in gate['per_api_level'].items():
        lines.append(f'- API {level}: {decision["decision"]} (memory delta {fmt(decision["memory_delta_mib"])} MiB)')
    lines += ['', '## Coverage', '', '| Job | Variant | Scenario | State | Samples |', '|---|---|---|---|---|']
    for row in summary['coverage']:
        lines.append(f'| {row["job"]} | {row["variant"]} | {row["scenario"]} | {row["state"]} | {row["samples"]} |')
    notes = [f'- {m["job"]}: {note}' for m in manifests for note in m.get('notes', [])]
    if notes:
        lines += ['', '## Notes', ''] + notes
    failed = [x for x in samples if x['outcome'] in ('fail', 'error')]
    if failed:
        lines += ['', '## Failed samples', '', '| API | Variant | Scenario | Case | Metric | Outcome | Reason |', '|---|---|---|---|---|---|---|']
        for x in failed[:80]:
            reason = str(x.get('reason') or '').replace('|', '/').replace('\n', ' ')[:160]
            lines.append(f'| {x["api_level"]} | {x["variant"]} | {x["scenario"]} | {x.get("case") or ""} | {x["metric"]} | {x["outcome"]} | {reason} |')
    if problems:
        lines += ['', '## Invalid artifacts', ''] + [f'- {p}' for p in problems[:50]]
    (out / 'summary.md').write_text('\n'.join(lines) + '\n')
    print(f'{len(samples)} samples, {len(manifests)} manifests, {len(problems)} invalid -> {out}')
    return 1 if problems else 0


# Contract self-check

def cmd_check_contract(_args) -> int:
    problems = []
    ids = [s['id'] for s in SCENARIOS['scenarios']]
    if len(ids) != len(set(ids)):
        problems.append('duplicate scenario ids')
    harness_sources = '\n'.join(p.read_text() for p in (HERE / 'android').glob('*.kt'))
    web_sources = (REPO / 'ui/frontend/src/lib/native/spike-ui.tsx').read_text() + (REPO / 'ui/frontend/src/pages/login-page.tsx').read_text()
    readme = (SPIKE / 'README.md').read_text()
    for scenario in SCENARIOS['scenarios']:
        if scenario['status'] == 'active' and scenario['driver'] in ('harness', 'workflow') and f'"{scenario["id"]}"' not in harness_sources:
            problems.append(f'scenario {scenario["id"]} is not driven by harness/android')
        if f'`{scenario["id"]}`' not in readme:
            problems.append(f'scenario {scenario["id"]} is not described in README.md')
    automation = SCENARIOS['automation']
    for name in automation['web']['links'] + automation['web']['overlay']:
        if name not in web_sources:
            problems.append(f'web automation id {name} missing from spike-ui.tsx')
    for name in automation['web']['login']:
        if name.rsplit('.', 1)[1] not in web_sources:
            problems.append(f'login automation id {name} missing from login-page.tsx')
    for name in automation['web']['ready']:
        route = name.rsplit('.', 1)[1]
        if f"'{route}'" not in web_sources:
            problems.append(f'ready marker route {route} missing from spike-ui.tsx')
    for name in automation['android_resource_ids'] + automation['web']['links'] + automation['web']['overlay']:
        if name not in harness_sources:
            problems.append(f'automation id {name} unused by harness/android')
        if f'`{name}`' not in readme:
            problems.append(f'automation id {name} not documented in README.md')

    parity = (REPO / 'contracts' / 'parity.yaml').read_text()
    config = json.loads((SPIKE / 'shared' / 'path-config.json').read_text())
    for rule in config['rules']:
        if rule['presentation'] != 'auth_fallback' and f'"{rule["pattern"]}"' not in parity:
            problems.append(f'path-config pattern {rule["pattern"]} is not in contracts/parity.yaml')
        regex = re.compile(rule['regex'])
        sample = rule['pattern'].replace(':recipeId', 'abc123')
        if not regex.fullmatch(sample):
            problems.append(f'path-config regex {rule["regex"]} does not match {sample}')
    matches = {r['pattern']: [o['pattern'] for o in config['rules'] if re.fullmatch(o['regex'], r['pattern'].replace(':recipeId', 'abc123'))] for r in config['rules']}
    for pattern, hits in matches.items():
        if len(hits) != 1:
            problems.append(f'path-config rules are not disjoint for {pattern}: {hits}')
    profile = (SPIKE / 'shared' / 'profile').read_text().strip()
    if profile not in SCENARIOS['profiles']:
        problems.append(f'shared/profile is {profile!r}; expected one of {sorted(SCENARIOS["profiles"])}')
    for problem in problems:
        print(problem, file=sys.stderr)
    print(f'contract check: {len(problems)} problem(s)')
    return 1 if problems else 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    commands = parser.add_subparsers(dest='command', required=True)
    init = commands.add_parser('init')
    init.add_argument('--out', required=True)
    init.add_argument('--job', required=True)
    init.add_argument('--platform', required=True, choices=['web', 'android'])
    init.add_argument('--profile', required=True, choices=sorted(SCENARIOS['profiles']))
    init.add_argument('--run-id', default='local')
    init.add_argument('--source-sha', default='local')
    variant = commands.add_parser('variant')
    variant.add_argument('--manifest', required=True)
    variant.add_argument('--variant', required=True)
    variant.add_argument('--status', required=True, choices=SCHEMA['$defs']['variantStatus']['properties']['status']['enum'])
    variant.add_argument('--reason', required=True)
    variant.add_argument('--samples', type=int)
    setter = commands.add_parser('set')
    setter.add_argument('--manifest', required=True)
    setter.add_argument('--note')
    setter.add_argument('assignments', nargs='*')
    finish = commands.add_parser('finish')
    finish.add_argument('--manifest', required=True)
    collect = commands.add_parser('collect')
    collect.add_argument('--samples', required=True)
    collect.add_argument('--out', required=True)
    validate = commands.add_parser('validate')
    validate.add_argument('files', nargs='+')
    aggregate = commands.add_parser('aggregate')
    aggregate.add_argument('--in', dest='input', required=True)
    aggregate.add_argument('--out', required=True)
    commands.add_parser('check-contract')
    args = parser.parse_args()
    handlers = {
        'init': cmd_init, 'variant': cmd_variant, 'set': cmd_set, 'finish': cmd_finish, 'collect': cmd_collect,
        'validate': cmd_validate, 'aggregate': cmd_aggregate, 'check-contract': cmd_check_contract,
    }
    return handlers[args.command](args)


if __name__ == '__main__':
    sys.exit(main())
