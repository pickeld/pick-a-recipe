"""scripts/mobile_impact.py: the Mobile impact check."""

import ast
import copy
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import mobile_impact as mi  # noqa: E402

LABELS = mi.APPROVED_LABELS
BOTH_NATIVE = ("mobile/ios/App/Bridge.swift", "mobile/android/app/Bridge.kt")

APP = """\
from flask import Flask
app = Flask(__name__)


def login_required(f):
    return f


@app.route('/api/mobile/me', methods=['GET'])
@login_required
def mobile_me():
    return 'me'


@app.route('/api/application', methods=['GET'])
def application():
    return 'web'


@app.route('/api/recipes', methods=['GET'])
def recipes():
    return session.get('user') or requests.get(URL).json()


def _token_response(pair):
    return pair
"""

CONTRACT = {
    "api_level": 1,
    "components": {
        "toast": {"events": {"show": {"type": "object", "properties": {
            "text": {"type": "string"},
            "kind": {"enum": ["info", "error"]},
            "rows": {"type": "array", "items": {"type": "object", "properties": {
                "id": {"type": "string"}, "label": {"type": "string"}}}},
        }, "required": ["text", "kind"]}, "hide": {}}},
        "theme": {},
    },
    "events": {"back": {}, "refresh": {}},
}


def contract(level=1, edit=None, **dump):
    data = copy.deepcopy(CONTRACT)
    data["api_level"] = level
    if edit:
        edit(data)
    return json.dumps(data, **dump).encode()


class GitRepo(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.repo = Path(self._tmp.name)
        self.env = {
            **os.environ,
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_AUTHOR_NAME": "Test",
            "GIT_AUTHOR_EMAIL": "test@example.com",
            "GIT_COMMITTER_NAME": "Test",
            "GIT_COMMITTER_EMAIL": "test@example.com",
        }
        for name in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_CONFIG",
                     "GIT_CONFIG_COUNT", "GIT_CONFIG_PARAMETERS", "GITHUB_STEP_SUMMARY"):
            self.env.pop(name, None)
        self.git("init", "-q", "-b", "main")
        self.base = self.commit({"ui/app.py": APP, mi.CONTRACT: contract().decode(),
                                 "contracts/parity.yaml": "rules: []\n", "README.md": "x\n"})

    def git(self, *args):
        return subprocess.run(["git", *args], cwd=self.repo, env=self.env, check=True,
                              capture_output=True, text=True).stdout.strip()

    def commit(self, files):
        for path, text in files.items():
            target = self.repo / path
            if text is None:
                target.unlink()
            else:
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(text)
        self.git("add", "-A")
        self.git("commit", "-q", "--allow-empty", "-m", "change")
        return self.git("rev-parse", "HEAD")

    def collect(self, head):
        with mock.patch.dict(os.environ, self.env, clear=True):
            return mi.collect(self.repo, self.base, head)

    def check(self, files, labels=()):
        """Commit files on top of self.base and evaluate that one commit."""
        self.git("reset", "-q", "--hard", self.base)
        evidence = self.collect(self.commit(files))
        return evidence, mi.evaluate(evidence, labels)


class PathTests(GitRepo):
    def assertNeedsCoverage(self, files):
        _, result = self.check(files)
        self.assertFalse(result.passed)
        self.assertTrue(result.files)

    def test_each_watched_path_triggers(self):
        for path in ("contracts/nested/x.json", "ui/frontend/src/lib/native/bridge.ts",
                     "ui/frontend/src/lib/platform.ts", "ui/mobile_auth.py", "ui/push.py",
                     "ui/app_contract.py", "contracts/generated/other.json",
                     "contracts/generated/path-config.json.bak"):
            with self.subTest(path=path):
                self.assertNeedsCoverage({path: f"{path}\n"})

    def test_native_coverage(self):
        trigger = {"ui/push.py": "x\n"}
        _, result = self.check({**trigger, **{p: "x\n" for p in BOTH_NATIVE}})
        self.assertTrue(result.passed)
        self.assertIsNone(result.label)
        for native in BOTH_NATIVE:
            with self.subTest(native=native):
                self.assertNeedsCoverage({**trigger, native: "y\n"})

    def test_the_old_android_next_path_is_not_the_android_app(self):
        _, result = self.check({"ui/push.py": "x\n", BOTH_NATIVE[0]: "x\n",
                                "mobile/android-next/app/Main.kt": "x\n"})
        self.assertEqual(result.native_dirs, ("mobile/ios",))
        self.assertFalse(result.passed)
        self.assertIn("mobile/android/", result.errors[0])

    def test_labels(self):
        evidence, _ = self.check({"ui/push.py": "x\n"})
        for label in LABELS:
            with self.subTest(label=label):
                result = mi.evaluate(evidence, {label, "bug"})
                self.assertTrue(result.passed)
                self.assertEqual(result.label, label)
        self.assertEqual(mi.evaluate(evidence, set(LABELS)).label, LABELS[0])
        self.assertFalse(mi.evaluate(evidence, {"bug"}).passed)

    def test_parity_and_docs_only_pass(self):
        _, result = self.check({"contracts/parity.yaml": "rules: [x]\n", "README.md": "y\n"})
        self.assertTrue(result.passed)
        self.assertEqual(result.files, ())

    def test_parity_does_not_exempt_other_triggers(self):
        _, result = self.check({"contracts/parity.yaml": "rules: [x]\n", "ui/push.py": "x\n"})
        self.assertEqual(result.files, ("ui/push.py",))
        self.assertFalse(result.passed)

    def test_generated_path_config_is_exempt(self):
        golden = {"contracts/generated/path-config.json": "{}\n"}
        _, result = self.check(golden)
        self.assertTrue(result.passed)
        self.assertEqual(result.files, ())
        _, result = self.check({**golden, "ui/app_contract.py": "x\n"})
        self.assertEqual(result.files, ("ui/app_contract.py",))
        self.assertFalse(result.passed)

    def test_rename_away_from_watched_path(self):
        self.base = self.commit({"ui/push.py": "push\n" * 20})
        evidence, result = self.check({"ui/push.py": None, "ui/notify.py": "push\n" * 20})
        self.assertEqual(evidence.paths, ("ui/notify.py", "ui/push.py"))
        self.assertEqual(result.files, ("ui/push.py",))


class FlaskTests(GitRepo):
    def hits(self, source, labels=()):
        evidence, result = self.check({"ui/app.py": source}, labels)
        self.assertEqual(evidence.errors, ())
        return evidence.app_hits, result

    def test_added_routes(self):
        added = APP + """

@app.route('/api/app/config')
def app_config():
    return '{}'


@app.route('/auth/app-session', methods=['POST'])
async def app_session():
    return 'ok'
"""
        hits, result = self.hits(added)
        self.assertEqual(hits, ("/api/app/config", "/auth/app-session"))
        self.assertFalse(result.passed)

    def test_removed_route(self):
        removed = APP.replace(
            "@app.route('/api/mobile/me', methods=['GET'])\n@login_required\n"
            "def mobile_me():\n    return 'me'\n\n\n", "")
        self.assertEqual(self.hits(removed)[0], ("/api/mobile/me",))

    def test_edited_body_and_pure_insertion(self):
        for source in (APP.replace("'me'", "'me2'"),
                       APP.replace("def mobile_me():\n", "def mobile_me():\n    x = 1\n")):
            with self.subTest(source=source):
                self.assertEqual(self.hits(source)[0], ("/api/mobile/me",))

    def test_decorator_only_edit(self):
        source = APP.replace("'/api/mobile/me', methods=['GET']",
                             "'/api/mobile/me', methods=['GET', 'POST']")
        self.assertEqual(self.hits(source)[0], ("/api/mobile/me",))

    def test_web_routes_do_not_trigger(self):
        source = APP.replace("return 'web'", "return 'web2'").replace(
            "def _token_response", "@app.route('/api/web')\ndef web():\n    pass\n\n\n"
            "def _token_response")
        hits, result = self.hits(source)
        self.assertEqual(hits, ())
        self.assertTrue(result.passed)

    def test_helpers(self):
        self.assertEqual(self.hits(APP.replace("return pair", "return dict(pair)"))[0],
                         ("_token_response",))
        source = APP + "\n\ndef _mobile_scheme():\n    return 'par'\n"
        self.assertEqual(self.hits(source)[0], ("_mobile_scheme",))

    def test_helpers_exist_in_real_source(self):
        source = Path(ROOT, "ui", "app.py").read_bytes()
        names = {name for node in ast.parse(source).body for name in mi._names(node)}
        self.assertLessEqual(mi.APP_FACING_HELPERS, names)
        self.assertTrue(mi.app_spans(source, "head"))

    def test_constants(self):
        source = APP + "\n_INVALID_REFRESH = 'x'\n_MOBILE_TTL: int = 60\n"
        self.assertEqual(self.hits(source)[0], ("_INVALID_REFRESH", "_MOBILE_TTL"))

    def test_other_registrations(self):
        cases = {
            "@app.get('/api/mobile/a')\ndef a():\n    pass\n": "/api/mobile/a",
            "@app.post(rule='/api/app/b')\ndef b():\n    pass\n": "/api/app/b",
            "app.add_url_rule('/api/mobile/c', view_func=recipes)\n": "/api/mobile/c",
            "app.route('/api/mobile/d')(recipes)\n": "/api/mobile/d",
            "if True:\n    @app.route('/api/mobile/e')\n    def e():\n        pass\n": "/api/mobile/e",
            "@bp.route('/api/mobile/f')\ndef f():\n    pass\n": "/api/mobile/f",
            "class V:\n    @app.delete('/api/app/g')\n    def g(self):\n        pass\n": "/api/app/g",
        }
        for code, rule in cases.items():
            with self.subTest(rule=rule):
                self.assertEqual(self.hits(APP + "\n\n" + code)[0], (rule,))

    def test_mode_only_change(self):
        (self.repo / "ui/app.py").chmod(0o755)
        evidence = self.collect(self.commit({}))
        self.assertEqual(evidence.paths, ("ui/app.py",))
        self.assertTrue(mi.evaluate(evidence, ()).passed)

    def test_unclassifiable_source_fails_closed(self):
        for source in (APP + "\ndef broken(:\n",
                       APP + "\n\n@app.route(PREFIX + '/x')\ndef dynamic():\n    pass\n",
                       APP + "\n\n@app.get(rule=PREFIX)\ndef dynamic():\n    pass\n",
                       APP + "\n\napp.add_url_rule(PREFIX, view_func=recipes)\n"):
            with self.subTest(source=source[-30:]):
                evidence, result = self.check({"ui/app.py": source}, LABELS)
                self.assertEqual(len(evidence.errors), 1)
                self.assertFalse(result.passed)


class BridgeTests(unittest.TestCase):
    def errors(self, before, after, shipped=1):
        return mi.bridge_errors(before, after, shipped_api_level=shipped)

    def test_shipped_level_changes_need_one_bump(self):
        toast = lambda d: d["components"]["toast"]["events"]  # noqa: E731
        show = lambda d: toast(d)["show"]  # noqa: E731
        edits = {
            "add component": lambda d: d["components"].update(clipboard={}),
            "remove component": lambda d: d["components"].pop("theme"),
            "rename component": lambda d: d["components"].update(look=d["components"].pop("theme")),
            "add event": lambda d: d["events"].update(language={}),
            "remove event": lambda d: d["events"].pop("back"),
            "rename event": lambda d: d["events"].update(goBack=d["events"].pop("back")),
            "remove component event": lambda d: toast(d).pop("hide"),
            "remove property": lambda d: show(d)["properties"].pop("text"),
            "remove item property": lambda d: show(d)["properties"]["rows"]["items"]["properties"].pop("label"),
            "change type": lambda d: show(d)["properties"]["text"].update(type="number"),
            "remove enum value": lambda d: show(d)["properties"]["kind"]["enum"].pop(),
            "change requiredness": lambda d: show(d)["required"].pop(),
            "reorder array": lambda d: show(d)["required"].reverse(),
        }
        for name, edit in edits.items():
            with self.subTest(name):
                self.assertEqual(len(self.errors(contract(1), contract(1, edit))), 1)
                self.assertEqual(self.errors(contract(1), contract(2, edit)), ())
                self.assertEqual(self.errors(contract(1), contract(1, edit), shipped=0), ())

    def test_no_content_change(self):
        reordered = json.dumps(dict(reversed(CONTRACT.items())), indent=4).encode()
        for after in (contract(1), contract(1, indent=2, sort_keys=True), reordered):
            self.assertEqual(self.errors(contract(1), after), ())
        self.assertEqual(self.errors(contract(1), contract(2)), ())

    def test_level_moves_by_at_most_one(self):
        self.assertIn("went down", self.errors(contract(2), contract(1), shipped=0)[0])
        self.assertIn("jumped", self.errors(contract(1), contract(3), shipped=0)[0])

    def test_invalid_contracts(self):
        self.assertIn("deleted", self.errors(contract(), None)[0])
        self.assertIn("JSON", self.errors(contract(), b"{")[0])
        for level in (0, -1, True, "2", 1.5, None):
            with self.subTest(level=level):
                self.assertIn("api_level", self.errors(contract(), contract(level))[0])
        bad = contract(edit=lambda d: d.update(events=[]))
        self.assertIn("events", self.errors(contract(), bad)[0])

    def test_new_contract_validates_head_only(self):
        self.assertEqual(self.errors(None, contract(3)), ())
        self.assertIn("JSON", self.errors(None, b"{")[0])

    def test_nothing_bypasses_bridge_errors(self):
        evidence = mi.Evidence((mi.CONTRACT, *BOTH_NATIVE), (), ("bridge broke",), ())
        result = mi.evaluate(evidence, set(LABELS))
        self.assertEqual(result.errors, ("bridge broke",))


class CliTests(GitRepo):
    def run_cli(self, *extra):
        return subprocess.run(
            [sys.executable, os.path.join(ROOT, "scripts", "mobile_impact.py"),
             "--base", "HEAD^1", "--head", "HEAD", *extra],
            cwd=self.repo, env=self.env, capture_output=True, text=True)

    def test_merge_commit_reports_only_pr_side(self):
        self.git("checkout", "-q", "-b", "pr")
        self.commit({"ui/app.py": APP.replace("'me'", "'me2'")})
        self.git("checkout", "-q", "main")
        self.commit({"ui/push.py": "push\n"})
        self.git("merge", "-q", "--no-ff", "-m", "merge", "pr")

        failed = self.run_cli()
        self.assertEqual(failed.returncode, 1, failed.stderr)
        self.assertIn("/api/mobile/me", failed.stdout)
        self.assertNotIn("push", failed.stdout)
        self.assertNotIn("Label used", failed.stdout)
        self.assertIn("mobile_impact: app-facing change", failed.stderr)

        labels = self.repo / "labels.json"
        labels.write_text(json.dumps([[{"name": "bug"}], [{"name": LABELS[1]}]]))
        summary = self.repo / "summary.md"
        self.env["GITHUB_STEP_SUMMARY"] = str(summary)
        passed = self.run_cli("--labels-file", str(labels))
        self.assertEqual(passed.returncode, 0, passed.stderr)
        self.assertIn("Mobile impact: passed", summary.read_text())
        self.assertIn("Label used: mobile-impact:server-only", summary.read_text())
        self.assertIn("/api/mobile/me", summary.read_text())


class OutputTests(unittest.TestCase):
    def test_labels_need_pages(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp, "labels.json")
            path.write_text(json.dumps([{"name": LABELS[0]}]))
            with self.assertRaises(mi.AnalysisError):
                mi.read_labels(path)

    def test_summary_escapes_control_characters_and_markdown(self):
        result = mi.ImpactResult(("contracts/a\n::warning::fake",), (), (), None,
                                 ("can't parse <x>",))
        summary = mi.render_summary(result)
        self.assertNotIn("\n::warning", summary)
        self.assertIn(r"contracts/a\\x0a::warning::fake", summary)  # renders as \x0a
        self.assertIn("can't parse &lt;x&gt;", summary)


if __name__ == "__main__":
    unittest.main()
