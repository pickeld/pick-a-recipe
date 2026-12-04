"""The compiled path configuration: compiler, exporter and GET /api/app/path-config."""

import contextlib
import copy
import hashlib
import io
import json
import os
import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'ui'))
sys.path.insert(0, os.path.join(ROOT, 'scripts'))

import app_contract  # noqa: E402
import export_path_config  # noqa: E402
from app_harness import result as _result, run as _run  # noqa: E402

GOLDEN = Path(ROOT, export_path_config.GOLDEN)
API_LEVEL = app_contract.load_bridge_json(Path(app_contract.BRIDGE_JSON).read_bytes())['api_level']

# Plan P0-8 B, in source order.
EXPECTED_LIVE_RULES = json.loads(r"""[
  {"patterns": ["(?i)^/login/*(?:\\?.*)?$"],
   "properties": {"par_presentation": "native_auth", "presentation": "none", "pull_to_refresh_enabled": false}},
  {"patterns": ["(?i)^/library/[^/?]+/cook/*(?:\\?.*)?$"],
   "properties": {"context": "modal", "modal_style": "full", "par_presentation": "fullscreen", "presentation": "default", "pull_to_refresh_enabled": false, "tab": "library", "title_key": "cook.title"}},
  {"patterns": ["(?i)^/+(?:\\?.*)?$"],
   "properties": {"context": "default", "par_presentation": "replace_root", "presentation": "replace_root", "pull_to_refresh_enabled": true, "tab": "extract", "title_key": "nav.extraction"}}
]""")
BASE_RULE = {'patterns': ['.*'], 'properties': {
    'context': 'default', 'presentation': 'default', 'pull_to_refresh_enabled': False}}

SYNTHETIC_YAML = """\
tabs: [home, lib, more]
native_root_tabs: [more]
rules:
  - {pattern: "/", presentation: replace_root, tab: home, title_key: t.home, pull_to_refresh: true, since: 1}
  - {pattern: "/lib/:id", presentation: push, tab: lib, title_key: t.lib, pull_to_refresh: true, since: 2}
  - {pattern: "/lib", presentation: replace_root, tab: lib, title_key: t.lib, pull_to_refresh: false, since: 2}
  - {pattern: "/lib/:id/edit", presentation: modal, tab: lib, title_key: t.edit, pull_to_refresh: false, since: 3}
  - {pattern: "/login", presentation: native_auth, tab: null, title_key: null, pull_to_refresh: false, since: 1}
"""
# /lib/:id reaches level 1, where tab lib has no root yet.
EARLY_LIB_ITEM_YAML = SYNTHETIC_YAML.replace('pull_to_refresh: true, since: 2', 'pull_to_refresh: true, since: 1')


def _patterns(document):
    return [r['patterns'][0] for r in document['rules']]


def _versionless_hash(configs):
    """sha256 over every level's served document without settings.version, in level order."""
    digest = hashlib.sha256()
    for level in sorted(configs):
        document = json.loads(configs[level][0])
        del document['settings']['version']
        digest.update((json.dumps(document, sort_keys=True, indent=2) + '\n').encode())
    return digest.hexdigest()


def _nulls(value):
    if value is None:
        return 1
    if isinstance(value, dict):
        return sum(_nulls(v) for v in value.values())
    if isinstance(value, list):
        return sum(_nulls(v) for v in value)
    return 0


class GoldenTests(unittest.TestCase):
    def setUp(self):
        self.body = export_path_config.expected_body()
        self.document = json.loads(self.body)

    def test_golden_is_the_served_bytes(self):
        self.assertEqual(GOLDEN.read_bytes(), self.body,
                         'run python scripts/export_path_config.py and commit the result')
        self.assertTrue(self.body.isascii())

    def test_patterns_use_only_portable_constructs(self):
        # Plain literals, [^/?]+ and the fixed head and tail: nothing that
        # Python re, ICU (iOS) and java.util.regex (Android) read differently.
        portable = re.compile(r'\(\?i\)\^(?:/(?:[A-Za-z0-9_-]+|\[\^/\?\]\+))*(?:/\*|/\+)'
                              r'\(\?:\\\?\.\*\)\?\$')
        for pattern in _patterns(self.document)[1:]:
            with self.subTest(pattern):
                self.assertRegex(pattern, '^' + portable.pattern + '$')
                re.compile(pattern)

    def test_existing_app_copies_are_fresh(self):
        with contextlib.redirect_stderr(io.StringIO()) as err:
            self.assertEqual(export_path_config.main(['--check']), 0, err.getvalue())

    def test_live_rules_compile_as_planned(self):
        self.assertEqual(self.document['rules'][0], BASE_RULE)
        by_pattern = {r['patterns'][0]: r for r in self.document['rules']}
        picked = [by_pattern[r['patterns'][0]] for r in EXPECTED_LIVE_RULES]
        self.assertEqual(picked, EXPECTED_LIVE_RULES)
        order = _patterns(self.document)
        self.assertEqual(sorted(picked, key=lambda r: order.index(r['patterns'][0])), picked)
        self.assertEqual(_nulls(self.document), 0)
        self.assertEqual(self.document['settings']['tabs'], [
            {'id': 'extract', 'root': '/'}, {'id': 'library', 'root': '/library'},
            {'id': 'planner', 'root': '/planner'}, {'id': 'shopping', 'root': '/shopping'},
            {'id': 'more', 'native_root': True}])

    def test_each_route_matches_exactly_its_own_rule(self):
        parity = app_contract.load_parity_yaml(Path(app_contract.PARITY_YAML).read_text())
        compiled = [re.compile(p) for p in _patterns(self.document)[1:]]
        for index, rule in enumerate(parity['rules']):
            path = re.sub(r':[A-Za-z_]\w*', 'x1', rule['pattern'])
            for sample in (path, path.rstrip('/') + '/', path.rstrip('/') + '//', path + '?a=1&b=/c'):
                with self.subTest(sample):
                    hits = [i for i, rx in enumerate(compiled) if rx.search(sample)]
                    self.assertEqual(hits, [index])


class PatternTests(unittest.TestCase):
    CASES = {
        '/library/:recipeId/cook': (
            ['/library/42/cook', '/LIBRARY/42/Cook', '/library/42/cook/',
             '/library/42/cook?servings=2', '/library/42/cook/?a=1', '/library/42/cook//',
             '/library/42/cook///?a=1'],
            ['/library//cook', '/library/42/cook/extra', '/x/library/42/cook',
             '/library/42/cooking', '/library/4/2/cook', 'library/42/cook', '/library/42/cook/x/']),
        '/library': (
            ['/library', '/Library/', '/library?q=a/b', '/library/?', '/library//'],
            ['/libraryx', '/library/1', '/librar', '/x/library', '', '/library//1']),
        '/': (['/', '/?x=1', '//', '///?x=1'], ['', '/library', '?x=1', '/x', '//x']),
    }

    def test_matching(self):
        for pattern, (good, bad) in self.CASES.items():
            rx = re.compile(app_contract.path_regex(pattern))
            for path in good:
                with self.subTest(pattern=pattern, path=path):
                    self.assertTrue(rx.search(path))
            for path in bad:
                with self.subTest(pattern=pattern, path=path):
                    self.assertFalse(rx.search(path))


class CompilerTests(unittest.TestCase):
    def setUp(self):
        self.parity = app_contract.load_parity_yaml(SYNTHETIC_YAML)
        self.assertEqual(app_contract.validate_parity(self.parity), [])

    def test_since_boundary_and_gated_tab_roots(self):
        docs = {level: app_contract.compile_path_config(self.parity, level) for level in (1, 2, 3)}
        rx = app_contract.path_regex
        self.assertEqual(_patterns(docs[1]), ['.*', rx('/'), rx('/login')])
        self.assertEqual(_patterns(docs[2]), ['.*', rx('/'), rx('/lib/:id'), rx('/lib'), rx('/login')])
        self.assertEqual(len(docs[3]['rules']), 6)
        self.assertEqual(docs[1]['settings'], {'schema': 1, 'bridge': 1, 'tabs': [
            {'id': 'home', 'root': '/'}, {'id': 'more', 'native_root': True}]})
        self.assertEqual(docs[2]['settings']['tabs'], [
            {'id': 'home', 'root': '/'}, {'id': 'lib', 'root': '/lib'},
            {'id': 'more', 'native_root': True}])

    def test_modal_rule(self):
        modal = app_contract.compile_path_config(self.parity, 3)['rules'][4]
        self.assertEqual(modal, {'patterns': [app_contract.path_regex('/lib/:id/edit')], 'properties': {
            'context': 'modal', 'modal_style': 'large', 'uri': 'hotwire://fragment/web/modal/sheet',
            'par_presentation': 'modal', 'presentation': 'default',
            'pull_to_refresh_enabled': False, 'tab': 'lib', 'title_key': 't.edit'}})

    def test_version_and_etags(self):
        version, configs = app_contract.build_path_configs(self.parity, 3)
        self.assertEqual(sorted(configs), [1, 2, 3])
        self.assertEqual(version, _versionless_hash(configs))
        for level, (body, etag) in configs.items():
            self.assertEqual(json.loads(body)['settings']['version'], version)
            self.assertEqual(json.loads(body)['settings']['bridge'], level)
            self.assertEqual(etag, hashlib.sha256(body).hexdigest())
            self.assertTrue(body.endswith(b'}\n'))
        self.assertEqual(len({etag for _, etag in configs.values()}), 3)

        commented = app_contract.load_parity_yaml('# a comment\n' + SYNTHETIC_YAML)
        self.assertEqual(app_contract.build_path_configs(commented, 3)[0], version)
        changed = copy.deepcopy(self.parity)
        changed['rules'][1]['pull_to_refresh'] = False
        self.assertNotEqual(app_contract.build_path_configs(changed, 3)[0], version)
        self.assertNotEqual(app_contract.build_path_configs(self.parity, 4)[0], version)

    def test_version_covers_every_level(self):
        version, configs = app_contract.build_path_configs(self.parity, 2)
        changed = copy.deepcopy(self.parity)
        login = next(r for r in changed['rules'] if r['pattern'] == '/login')
        login['since'] = 2
        changed_version, changed_configs = app_contract.build_path_configs(changed, 2)
        self.assertNotEqual(changed_version, version)
        newest = [json.loads(c[2][0]) for c in (configs, changed_configs)]
        for document in newest:
            del document['settings']['version']
        self.assertEqual(newest[0], newest[1])

    def test_output_is_ascii(self):
        parity = app_contract.load_parity_yaml(SYNTHETIC_YAML.replace('t.home', 't.\u05d1\u05d9\u05ea'))
        body = app_contract.build_path_configs(parity, 3)[1][3][0]
        self.assertTrue(body.isascii())
        self.assertEqual(json.loads(body)['rules'][1]['properties']['title_key'], 't.\u05d1\u05d9\u05ea')

    def test_rule_cannot_reach_a_level_before_its_tab_root(self):
        parity = app_contract.load_parity_yaml(EARLY_LIB_ITEM_YAML)
        self.assertEqual(app_contract.validate_parity(parity), [])
        message = "rule '/lib/:id' has since 1, below since 2 of the replace_root rule for tab 'lib'"
        self.assertEqual(app_contract.tab_root_errors(parity), [message])
        with self.assertRaises(ValueError) as cm:
            app_contract.build_path_configs(parity, 3)
        self.assertIn(message, str(cm.exception))
        self.assertEqual(app_contract.tab_root_errors(self.parity), [])

    def test_load_errors_name_the_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp, 'parity.yaml')
            for text, message, level in (
                (SYNTHETIC_YAML.replace('tabs: [home', 'tabs: [home, home2'), "tab 'home2'", 3),
                (SYNTHETIC_YAML, "'/lib/:id/edit' has since 3", 2),
                ('tabs: [a\n', 'expected', 3),
                (EARLY_LIB_ITEM_YAML, "replace_root rule for tab 'lib'", 3),
            ):
                path.write_text(text)
                with self.subTest(message), self.assertRaises(ValueError) as cm:
                    app_contract.load_path_configs(path, level)
                self.assertIn(str(path), str(cm.exception))
                self.assertIn(message, str(cm.exception))


class ExporterTests(unittest.TestCase):
    def run_main(self, *argv):
        with contextlib.redirect_stdout(io.StringIO()), \
                contextlib.redirect_stderr(io.StringIO()) as err:
            code = export_path_config.main(list(argv))
        return code, err.getvalue()

    def test_check_reports_every_problem_without_writing(self):
        golden = export_path_config.expected_body()
        body = export_path_config.expected_body(1)
        (android_app, android_copy), (ios_app, ios_copy) = export_path_config.APP_COPIES
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            android = root / android_copy
            # Only the app root and its pin exist; the assets directory does not yet.
            (root / android_app).mkdir(parents=True)
            (root / android_app / export_path_config.PIN_FILE).write_text('1\n')
            code, err = self.run_main('--check', '--root', tmp)
            self.assertEqual(code, 1)
            self.assertIn(f'{export_path_config.GOLDEN} is missing', err)
            self.assertIn(f'{android_copy} is missing', err)
            self.assertNotIn(ios_copy, err)
            self.assertFalse((root / export_path_config.GOLDEN).exists())
            self.assertFalse(android.parent.exists())

            self.assertEqual(self.run_main('--root', tmp)[0], 0)
            self.assertEqual((root / export_path_config.GOLDEN).read_bytes(), golden)
            self.assertEqual(android.read_bytes(), body)
            self.assertFalse((root / ios_app).exists())
            self.assertEqual(self.run_main('--check', '--root', tmp), (0, ''))

            android.write_bytes(body + b' ')
            code, err = self.run_main('--check', '--root', tmp)
            self.assertEqual(code, 1)
            self.assertIn(f'{android_copy} is stale', err)
            self.assertEqual(android.read_bytes(), body + b' ')

    def test_a_new_app_root_needs_its_pin_and_copy(self):
        (_, android_copy), (ios_app, ios_copy) = export_path_config.APP_COPIES
        pin = f'{ios_app}/{export_path_config.PIN_FILE}'
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.assertEqual(self.run_main('--root', tmp)[0], 0)
            self.assertFalse((root / android_copy).exists())
            (root / ios_app).mkdir(parents=True)
            for argv in (('--check',), ()):
                code, err = self.run_main(*argv, '--root', tmp)
                self.assertEqual(code, 1)
                self.assertIn(f'{pin} is missing', err)
            self.assertFalse((root / ios_copy).exists())
            for bad in ('0', '01', 'two', '', str(API_LEVEL + 1)):
                (root / pin).write_text(bad)
                code, err = self.run_main('--root', tmp)
                self.assertEqual(code, 1, bad)
                self.assertIn(f'{pin} must hold a bridge level from 1 to api_level {API_LEVEL}', err)
            (root / pin).write_text(f'{API_LEVEL}\n')
            code, err = self.run_main('--check', '--root', tmp)
            self.assertEqual(code, 1)
            self.assertIn(f'{ios_copy} is missing', err)
            self.assertNotIn(android_copy, err)
            self.assertEqual(self.run_main('--root', tmp)[0], 0)
            self.assertEqual((root / ios_copy).read_bytes(), export_path_config.expected_body(API_LEVEL))

    def test_a_copy_follows_its_pin_and_the_golden_does_not(self):
        # /cook-log gated at level 2: an app pinned at 1 must not bundle it.
        parity = Path(app_contract.PARITY_YAML).read_text(encoding='utf-8')
        gated = parity.replace('title_key: nav.cookLog, pull_to_refresh: true, since: 1}',
                               'title_key: nav.cookLog, pull_to_refresh: true, since: 2}')
        self.assertNotEqual(gated, parity)
        self.assertGreaterEqual(API_LEVEL, 2)
        cook_log = app_contract.path_regex('/cook-log')
        android_app, android_copy = export_path_config.APP_COPIES[0]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'parity.yaml').write_text(gated, encoding='utf-8')
            (root / android_app).mkdir(parents=True)
            goldens = []
            with mock.patch.object(app_contract, 'PARITY_YAML', str(root / 'parity.yaml')):
                for level in (1, API_LEVEL):
                    (root / android_app / export_path_config.PIN_FILE).write_text(f'{level}\n')
                    self.assertEqual(self.run_main('--root', tmp)[0], 0)
                    bundled = json.loads((root / android_copy).read_bytes())
                    self.assertEqual(bundled['settings']['bridge'], level)
                    self.assertEqual(cook_log in _patterns(bundled), level >= 2)
                    goldens.append((root / export_path_config.GOLDEN).read_bytes())
            self.assertEqual(goldens[0], goldens[1])
            golden = json.loads(goldens[0])
            self.assertEqual(golden['settings']['bridge'], API_LEVEL)
            self.assertIn(cook_log, _patterns(golden))

    def test_the_bundled_android_copy_is_pinned_at_4(self):
        android_app, android_copy = export_path_config.APP_COPIES[0]
        self.assertEqual(export_path_config.pinned_level(Path(ROOT), android_app, API_LEVEL), 4)
        bundled = Path(ROOT, android_copy).read_bytes()
        self.assertEqual(bundled, export_path_config.expected_body(4))
        self.assertEqual(json.loads(bundled)['settings']['bridge'], 4)
        parity = app_contract.load_parity_yaml(Path(app_contract.PARITY_YAML).read_text(encoding='utf-8'))
        later = {app_contract.path_regex(r['pattern']) for r in parity['rules'] if r['since'] > 3}
        self.assertFalse(later & set(_patterns(json.loads(bundled))))
        self.assertEqual(GOLDEN.read_bytes(), export_path_config.expected_body())


_PREAMBLE = """
    import app_contract
"""

_HTTP_SCRIPT = _PREAMBLE + """
    import json
    from app import app
    client = app.test_client()
    URL = '/api/app/path-config'
    TOP = str(json.load(open(app_contract.BRIDGE_JSON))['api_level'])

    def snap(resp):
        return {'status': resp.status_code, 'body': resp.get_data(as_text=True),
                'mimetype': resp.mimetype, 'etag': resp.headers.get('ETag'),
                'length': resp.headers.get('Content-Length'),
                'cache_control': resp.headers.getlist('Cache-Control'),
                'acao': resp.headers.get('Access-Control-Allow-Origin')}

    def get(bridge=TOP, method='GET', inm=None, **headers):
        query = {} if bridge is None else {'bridge': bridge}
        if inm is not None:
            headers['If-None-Match'] = inm
        return snap(client.open(URL, method=method, query_string=query, headers=headers))

    first = get(Origin='https://evil.example')
    etag = first['etag']
    emit(
        setup_required=client.get('/api/auth/status').get_json()['setup_required'],
        handshake_version=client.get('/api/app/handshake').get_json()['path_config_version'],
        first=first,
        preflight_acao=client.options(URL, headers={'Origin': 'https://evil.example',
            'Access-Control-Request-Method': 'GET'}).headers.get('Access-Control-Allow-Origin'),
        valid={b: get(b) for b in ('1', '01', TOP, '0' + TOP, str(int(TOP) + 1), '9' * 40)},
        invalid={b: get(b) for b in ('', '0', '000', '-1', '+1', '1.0', '1e1', ' 1', '1 ',
                                     '0x1', '1_0', '\\u0661', '\\uff11', 'one')},
        strong=get(inm=etag),
        weak=get(inm='W/' + etag),
        listed=get(inm='"other", ' + etag),
        mismatched=get(inm='"other"'),
        head=get(method='HEAD'),
        head_304=get(method='HEAD', inm=etag),
    )
"""

_LEVELS_SCRIPT = _PREAMBLE + f"""
    import json, os, tempfile
    tmp = tempfile.mkdtemp()
    def put(name, text):
        path = os.path.join(tmp, name)
        with open(path, 'w') as fh:
            fh.write(text)
        return path
    bridge = json.load(open(app_contract.BRIDGE_JSON))
    bridge['api_level'] = 3
    for section in ('components', 'events'):
        bridge[section] = {{k: v for k, v in bridge[section].items() if v.get('since', 1) <= 3}}
    app_contract.BRIDGE_JSON = put('bridge.json', json.dumps(bridge))
    app_contract.APP_COMPAT_JSON = put('compat.json', json.dumps(
        {{'bridge_api_min': 2, 'min_app_build': {{'ios': 0, 'android': 0}}}}))
    app_contract.PARITY_YAML = put('parity.yaml', {SYNTHETIC_YAML!r})
    from app import app
    client = app.test_client()
    out = {{}}
    for bridge in (None, '1', '2', '3', '4', '0003', '9' * 30):
        resp = client.get('/api/app/path-config', query_string={{}} if bridge is None else {{'bridge': bridge}})
        settings = resp.get_json()['settings']
        out[repr(bridge)] = [resp.status_code, settings['bridge'], settings['version'], resp.headers['ETag']]
    emit(levels=out, handshake=client.get('/api/app/handshake').get_json())
"""

BAD_PARITY_YAML = SYNTHETIC_YAML.replace('"/lib", presentation: replace_root', '"/lib", presentation: push')

# Writes `text` as the parity file, or leaves it missing when `text` is None.
_BAD_PARITY_SCRIPT = _PREAMBLE + """
    import os, tempfile
    path = os.path.join(tempfile.mkdtemp(), 'parity.yaml')
    if TEXT is not None:
        with open(path, 'w') as fh:
            fh.write(TEXT)
    app_contract.PARITY_YAML = path
    from app import app
    client = app.test_client()

    def snap(resp):
        return {'status': resp.status_code, 'json': resp.get_json(),
                'cache_control': resp.headers.getlist('Cache-Control')}

    emit(path=path, status=snap(client.get('/api/auth/status')),
         handshake=snap(client.get('/api/app/handshake')),
         path_config={repr(b): snap(client.get('/api/app/path-config',
                                               query_string={} if b is None else {'bridge': b}))
                      for b in (None, '1', 'x')})
"""


class HttpTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.res = _result(_run(_HTTP_SCRIPT))
        _, cls.configs = app_contract.load_path_configs(app_contract.PARITY_YAML, API_LEVEL)

    def assert_full(self, snap, level=API_LEVEL):
        body, etag = self.configs[level]
        self.assertEqual(snap['status'], 200)
        self.assertEqual(snap['body'], body.decode())
        self.assertEqual(snap['mimetype'], 'application/json')
        self.assertEqual(snap['etag'], f'"{etag}"')
        self.assertEqual(snap['cache_control'], ['no-cache'])
        self.assertIsNone(snap['acao'])

    def assert_not_modified(self, snap):
        self.assertEqual(snap['status'], 304)
        self.assertEqual(snap['body'], '')
        self.assertEqual(snap['etag'], f'"{self.configs[API_LEVEL][1]}"')

    def test_open_before_setup_without_cors(self):
        self.assertTrue(self.res['setup_required'])
        self.assert_full(self.res['first'])
        self.assertEqual(self.res['first']['body'], GOLDEN.read_text())
        self.assertIsNone(self.res['preflight_acao'])
        served = json.loads(self.res['first']['body'])['settings']['version']
        self.assertEqual(served, self.res['handshake_version'])

    def test_valid_levels_clamp_to_the_newest(self):
        for bridge, snap in self.res['valid'].items():
            with self.subTest(bridge):
                self.assert_full(snap, min(int(bridge), API_LEVEL))

    def test_invalid_bridge_is_a_json_400(self):
        for bridge, snap in self.res['invalid'].items():
            with self.subTest(bridge):
                self.assertEqual(snap['status'], 400)
                self.assertEqual(snap['mimetype'], 'application/json')
                self.assertEqual(json.loads(snap['body']), {'error': 'bridge must be a positive integer'})

    def test_conditional_requests(self):
        for name in ('strong', 'weak', 'listed', 'head_304'):
            with self.subTest(name):
                self.assert_not_modified(self.res[name])
        self.assert_full(self.res['mismatched'])
        head = self.res['head']
        body, etag = self.configs[API_LEVEL]
        self.assertEqual((head['status'], head['body'], head['etag']), (200, '', f'"{etag}"'))
        self.assertEqual(head['length'], str(len(body)))

    def test_levels_default_to_the_oldest_served(self):
        res = _result(_run(_LEVELS_SCRIPT))
        levels = res['levels']
        version = res['handshake']['path_config_version']
        self.assertEqual(res['handshake']['bridge_api'], {'min': 2, 'max': 3})
        expected = {'None': 2, "'1'": 1, "'2'": 2, "'3'": 3, "'4'": 3, "'0003'": 3, repr('9' * 30): 3}
        self.assertEqual({k: v[1] for k, v in levels.items()}, expected)
        self.assertEqual({v[0] for v in levels.values()}, {200})
        self.assertEqual({v[2] for v in levels.values()}, {version})
        compiled = app_contract.build_path_configs(app_contract.load_parity_yaml(SYNTHETIC_YAML), 3)
        self.assertEqual(version, compiled[0])
        etags = {v[1]: v[3] for v in levels.values()}
        self.assertEqual(etags, {level: f'"{etag}"' for level, (_, etag) in compiled[1].items()})

    def test_bad_parity_keeps_the_site_up_and_the_app_endpoints_unavailable(self):
        for text, message in ((BAD_PARITY_YAML, "tab 'lib' needs exactly one replace_root rule"),
                              (None, 'No such file')):
            with self.subTest(message):
                proc = _run(f'\n    TEXT = {text!r}' + _BAD_PARITY_SCRIPT)
                res = _result(proc)
                self.assertEqual(res['status']['status'], 200)
                self.assertTrue(res['status']['json']['setup_required'])
                unavailable = {'status': 503, 'json': {'error': 'app contract unavailable'},
                               'cache_control': ['no-store']}
                self.assertEqual(res['handshake'], unavailable)
                for bridge, snap in res['path_config'].items():
                    with self.subTest(bridge=bridge):
                        self.assertEqual(snap, unavailable)
                logged = [line for line in proc.stderr.splitlines() if 'failed to load' in line]
                self.assertEqual(len(logged), 1, proc.stderr)
                self.assertIn(res['path'], logged[0])
                self.assertIn(message, logged[0])
                self.assertIn('ERROR', logged[0])

if __name__ == '__main__':
    unittest.main()
