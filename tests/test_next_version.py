"""scripts/next-version.sh: calendar versions, vYY.M.N."""

import os
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPT = os.path.join(ROOT, "scripts", "next-version.sh")
VERSION_CODE = os.path.join(ROOT, "scripts", "version_code.py")

# What a real repo looks like before the switch: SemVer tags and a few
# non-version tags that must be ignored.
LEGACY_TAGS = [
    "v1.9.24",
    "v1.9.25",
    "recovered-wip-20260920",
    "backup/pre-consolidation/x",
]


class NextVersionTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.repo = self._tmp.name
        self.env = {
            **os.environ,
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_AUTHOR_NAME": "Test",
            "GIT_AUTHOR_EMAIL": "test@example.com",
            "GIT_COMMITTER_NAME": "Test",
            "GIT_COMMITTER_EMAIL": "test@example.com",
        }
        # Variables a git hook or the caller may set would point the git calls
        # below at the real repository instead of the temporary one.
        for name in ("RELEASE_YM", "GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE",
                     "GIT_CONFIG", "GIT_CONFIG_COUNT", "GIT_CONFIG_PARAMETERS"):
            self.env.pop(name, None)
        self._git("init", "-q")
        self._git("commit", "-q", "--allow-empty", "-m", "initial")

    def _git(self, *args):
        subprocess.run(
            ["git", *args],
            cwd=self.repo,
            env=self.env,
            check=True,
            capture_output=True,
            text=True,
        )

    def _tag(self, *tags):
        for tag in tags:
            self._git("tag", tag)

    def _run(self, release_ym=None):
        env = dict(self.env)
        if release_ym is not None:
            env["RELEASE_YM"] = release_ym
        return subprocess.run(
            ["bash", SCRIPT],
            cwd=self.repo,
            env=env,
            capture_output=True,
            text=True,
        )

    def _next(self, release_ym):
        result = self._run(release_ym)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout.strip()

    def test_first_release_after_semver_tags(self):
        self._tag(*LEGACY_TAGS)
        self.assertEqual(self._next("26.12"), "v26.12.0")

    def test_second_release_in_the_same_month(self):
        self._tag(*LEGACY_TAGS, "v26.12.0")
        self.assertEqual(self._next("26.12"), "v26.12.1")

    def test_counter_resets_in_a_new_month(self):
        self._tag(*LEGACY_TAGS, "v26.12.0", "v26.12.1")
        self.assertEqual(self._next("27.1"), "v27.1.0")

    def test_gap_in_counter_uses_max_plus_one(self):
        self._tag("v26.12.0", "v26.12.3")
        self.assertEqual(self._next("26.12"), "v26.12.4")

    def test_counter_sorts_numerically_past_nine(self):
        # A lexical sort would pick v26.12.9 and hand out v26.12.10 twice.
        self._tag("v26.12.0", "v26.12.9", "v26.12.10")
        self.assertEqual(self._next("26.12"), "v26.12.11")

    def test_zero_padded_counter_is_not_octal(self):
        # A hand-made tag; 08 is not a valid octal number in bash.
        self._tag("v26.12.0", "v26.12.08")
        self.assertEqual(self._next("26.12"), "v26.12.9")

    def test_prerelease_and_junk_tags_are_ignored(self):
        self._tag("v26.12.0", "v26.12.3", "v26.12.9-rc1", "v26.12.x")
        self.assertEqual(self._next("26.12"), "v26.12.4")

    def test_month_1_and_month_10_do_not_collide(self):
        self._tag("v26.1.0", "v26.1.1")
        self.assertEqual(self._next("26.10"), "v26.10.0")

    def test_refuses_to_go_backwards(self):
        self._tag("v26.10.0")
        result = self._run("26.1")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("next-version", result.stderr)
        self.assertEqual(result.stdout.strip(), "")

    def test_zero_padded_month_is_not_octal(self):
        self.assertEqual(self._next("26.08"), "v26.8.0")

    def test_empty_repo(self):
        self.assertEqual(self._next("26.12"), "v26.12.0")

    def test_real_clock(self):
        # The clock is read on both sides of the run, so a run that straddles
        # midnight at the end of a month matches one of the two.
        before = datetime.now(timezone.utc)
        result = self._run()
        after = datetime.now(timezone.utc)
        self.assertEqual(result.returncode, 0, result.stderr)
        tag = result.stdout.strip()
        self.assertRegex(tag, r"^v\d{2}\.\d{1,2}\.\d+$")
        self.assertIn(tag, {f"v{t:%y}.{t.month}.0" for t in (before, after)})

    def test_next_tag_has_a_version_code(self):
        # release-apk.yml feeds this script's output to version_code.py.
        self._tag(*LEGACY_TAGS, "v26.8.9")
        tag = self._next("26.08")
        self.assertEqual(tag, "v26.8.10")
        result = subprocess.run(
            [sys.executable, VERSION_CODE, tag], capture_output=True, text=True
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "2608010\n")


if __name__ == "__main__":
    unittest.main()
