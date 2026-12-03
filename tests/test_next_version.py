"""scripts/next-version.sh and release_tags.py: daily versions, vYY.MM.DD[-N]."""

import datetime
import os
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

import yaml

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPT = os.path.join(ROOT, "scripts", "next-version.sh")
RELEASE_TAGS = os.path.join(ROOT, "scripts", "release_tags.py")
VERSION_CODE = os.path.join(ROOT, "scripts", "version_code.py")
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import release_tags  # noqa: E402
import version_code  # noqa: E402

# What the real repo looks like before the switch: SemVer tags, a few
# non-version tags that must be ignored, and the monthly tags.
SEMVER_TAGS = [
    "v1.9.24",
    "v1.9.25",
    "recovered-wip-20260920",
    "backup/pre-consolidation/x",
]
MONTHLY_TAGS = [f"v26.12.{n}" for n in range(6)]


class GitRepoTestCase(unittest.TestCase):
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
        for name in ("RELEASE_DATE", "RELEASE_YM", "GIT_DIR", "GIT_WORK_TREE",
                     "GIT_INDEX_FILE", "GIT_CONFIG", "GIT_CONFIG_COUNT",
                     "GIT_CONFIG_PARAMETERS"):
            self.env.pop(name, None)
        self._git("init", "-q")
        self._commit("initial")

    def _git(self, *args):
        return subprocess.run(
            ["git", *args],
            cwd=self.repo,
            env=self.env,
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()

    def _commit(self, message):
        self._git("commit", "-q", "--allow-empty", "-m", message)
        return self._git("rev-parse", "HEAD")

    def _tag(self, *tags):
        for tag in tags:
            self._git("tag", tag)


class NextVersionTests(GitRepoTestCase):
    def _run(self, release_date=None):
        env = dict(self.env)
        if release_date is not None:
            env["RELEASE_DATE"] = release_date
        return subprocess.run(
            ["bash", SCRIPT],
            cwd=self.repo,
            env=env,
            capture_output=True,
            text=True,
        )

    def _next(self, release_date):
        result = self._run(release_date)
        self.assertEqual(result.returncode, 0, result.stderr)
        tag = result.stdout.strip()
        # release-apk.yml feeds this script's output to version_code.py.
        version_code.version_code(tag)
        return tag

    def _refused(self, release_date):
        result = self._run(release_date)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("next-version:", result.stderr)
        self.assertEqual(result.stdout, "")
        return result.stderr

    def test_first_daily_releases_after_semver_and_monthly_tags(self):
        self._tag(*SEMVER_TAGS, *MONTHLY_TAGS)
        for expected in ("v26.12.02", "v26.12.02-2", "v26.12.02-3"):
            tag = self._next("26.12.02")
            self.assertEqual(tag, expected)
            self._commit(tag)
            self._tag(tag)

    def test_old_tags_never_block(self):
        self._tag("v26.12.5")
        self.assertEqual(self._next("26.12.03"), "v26.12.03")

    def test_deleted_tags_are_not_reused(self):
        self._tag("v26.12.03", "v26.12.03-3")
        self.assertEqual(self._next("26.12.03"), "v26.12.03-4")

    def test_deleted_plain_tag_is_not_reused(self):
        self._tag("v26.12.03-2")
        self.assertEqual(self._next("26.12.03"), "v26.12.03-3")

    def test_suffix_counts_numerically(self):
        # A string sort would pick -9 and hand out -10 twice.
        self._tag("v26.12.03-9", "v26.12.03-10")
        self.assertEqual(self._next("26.12.03"), "v26.12.03-11")

    def test_malformed_tags_are_ignored(self):
        self._tag("v26.12.03-02", "v26.12.03-1", "v26.12.3x", "v26.12.03-rc1")
        self.assertEqual(self._next("26.12.03"), "v26.12.03")

    def test_refuses_a_hundredth_release_in_a_day(self):
        self._tag("v26.12.03-99")
        self.assertIn("99 releases", self._refused("26.12.03"))

    def test_refuses_to_go_backwards(self):
        self._tag("v26.12.04", "v26.12.04-2")
        self.assertIn("v26.12.04-2", self._refused("26.12.03"))

    def test_new_day_month_and_year(self):
        self._tag("v26.12.30", "v26.12.31", "v26.12.31-2")
        self.assertEqual(self._next("27.01.01"), "v27.01.01")

    def test_invalid_release_date(self):
        for value in ("26.12.3", "26.13.01", "26.02.30", "25.12.03", "", " 26.12.03",
                      "2026.12.03"):
            with self.subTest(value=value):
                self.assertIn("next-version:", self._refused(value))

    def test_empty_repo(self):
        self.assertEqual(self._next("26.12.03"), "v26.12.03")

    def test_real_clock(self):
        # The clock is read on both sides of the run, so a run that straddles
        # midnight matches one of the two.
        before = datetime.datetime.now(datetime.timezone.utc)
        result = self._run()
        after = datetime.datetime.now(datetime.timezone.utc)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(result.stdout.strip(), {f"v{t:%y.%m.%d}" for t in (before, after)})

    def test_next_tag_has_a_version_code(self):
        self._tag(*SEMVER_TAGS, *MONTHLY_TAGS, "v26.12.08")
        tag = self._next("26.12.08")
        self.assertEqual(tag, "v26.12.08-2")
        result = subprocess.run(
            [sys.executable, VERSION_CODE, tag], capture_output=True, text=True
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "261208029\n")

    def test_rc_tags_never_take_a_number(self):
        # An rc for today's next release, and one for a number already used,
        # leave the counter alone.
        self._tag("v26.12.03", "v26.12.03-2-rc1", "v26.12.03-rc1")
        self.assertEqual(self._next("26.12.03"), "v26.12.03-2")

    def test_rc_tags_are_not_a_future_day(self):
        self._tag("v26.12.03", "v26.12.04-rc1")
        self.assertEqual(self._next("26.12.03"), "v26.12.03-2")
        self.assertEqual(self._next("26.12.04"), "v26.12.04")

    def test_next_tag_is_never_an_rc(self):
        tags = {"v26.12.03", "v26.12.03-2-rc1", "v26.12.03-2-rc8"}
        tag = release_tags.next_tag(tags, datetime.date(2026, 12, 3))
        self.assertEqual(tag, "v26.12.03-2")
        self.assertIsNone(version_code.split_rc(tag)[1])


class LegacyNameTests(unittest.TestCase):
    # None of the real monthly tags looks like a day (their last part is one
    # digit), so the rule is tested with a made-up one: v26.12.10 as the
    # month's eleventh release.
    def setUp(self):
        patcher = mock.patch.object(
            version_code, "LEGACY_MONTHLY_TAGS", frozenset({"v26.12.10"})
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_legacy_tag_holding_todays_name_starts_the_day_at_2(self):
        today = datetime.date(2026, 12, 10)
        self.assertEqual(release_tags.next_tag({"v26.12.10"}, today), "v26.12.10-2")
        self.assertEqual(
            release_tags.next_tag({"v26.12.10", "v26.12.10-2"}, today), "v26.12.10-3"
        )

    def test_legacy_tag_is_not_a_future_day(self):
        today = datetime.date(2026, 12, 5)
        self.assertEqual(release_tags.next_tag({"v26.12.10"}, today), "v26.12.05")


class OrderTests(GitRepoTestCase):
    def _run(self, *args):
        result = subprocess.run(
            [sys.executable, RELEASE_TAGS, *args],
            cwd=self.repo,
            env=self.env,
            capture_output=True,
            text=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout

    def test_mixed_repo(self):
        self._tag("v1.9.24", "v1.9.25", "recovered-wip-x")
        self._commit("monthly")
        self._tag("v26.12.0", "v26.12.1", "v26.12.2")
        old = self._commit("monthly 3")
        self._tag("v26.12.3", "v26.12.3x")
        self._commit("monthly 4")
        self._tag("v26.12.4", "v26.12.5")
        self._commit("daily")
        self._tag("v26.12.03")
        self._commit("daily 2")
        self._tag("v26.12.03-2")
        unreleased = self._commit("unreleased")
        self.assertEqual(self._run("highest"), "v26.12.03-2\n")
        self.assertEqual(self._run("containing", old), "v26.12.3\n")
        self.assertEqual(self._run("containing", unreleased), "")

    def test_rc_tags_are_never_highest_or_containing(self):
        self._tag("v26.12.03")
        candidate = self._commit("candidate")
        self._tag("v26.12.03-2-rc1", "v26.12.03-2-rc2", "v26.12.04-rc1")
        self.assertEqual(self._run("highest"), "v26.12.03\n")
        self.assertEqual(self._run("containing", candidate), "")
        self._commit("final")
        self._tag("v26.12.03-2")
        self.assertEqual(self._run("highest"), "v26.12.03-2\n")
        self.assertEqual(self._run("containing", candidate), "v26.12.03-2\n")

    def test_rc_order_key_is_none(self):
        self.assertIsNone(release_tags.order_key("v26.12.04-rc1"))
        self.assertIsNotNone(release_tags.order_key("v26.12.04"))

    def test_semver_tags_order_numerically(self):
        self._tag("v1.9.9", "v1.9.10", "v1.10.0-rc1")
        self.assertEqual(self._run("highest"), "v1.9.10\n")

    def test_no_tags(self):
        head = self._git("rev-parse", "HEAD")
        self.assertEqual(self._run("highest"), "")
        self.assertEqual(self._run("containing", head), "")

    def test_git_error_fails(self):
        result = subprocess.run(
            [sys.executable, RELEASE_TAGS, "containing", "not-a-commit"],
            cwd=self.repo,
            env=self.env,
            capture_output=True,
            text=True,
        )
        self.assertEqual(result.returncode, 1)
        self.assertIn("release_tags: git tag failed", result.stderr)


def _workflow(name):
    with open(os.path.join(ROOT, ".github", "workflows", name), encoding="utf-8") as handle:
        return handle.read()


class RcLaneTests(GitRepoTestCase):
    """release.yml, release-apk.yml and deploy.yml treat an rc as a prerelease only."""

    def test_release_describe_skips_rc_tags(self):
        # release.yml's own describe, run on a repo whose newest tag is an rc.
        self.assertIn(
            "git describe --tags --abbrev=0 --match 'v[0-9]*' --exclude '*-rc[0-9]*' \"$SHA\"",
            _workflow("release.yml"),
        )
        self._tag("v26.12.03")
        self._commit("candidate")
        self._tag("v26.12.03-2-rc1")
        head = self._commit("next")
        described = self._git(
            "describe", "--tags", "--abbrev=0", "--match", "v[0-9]*",
            "--exclude", "*-rc[0-9]*", head,
        )
        self.assertEqual(described, "v26.12.03")

    def test_release_ignores_rc_tags_on_the_commit(self):
        text = _workflow("release.yml")
        self.assertIn("grep -E '^v[0-9]' | grep -vE -- '-rc[0-9]+$'", text)
        self.assertNotIn("grep -qE '^v[0-9]'", text)
        self.assertIn("if [[ $TAG == *-rc* ]]; then", text)

    def test_release_apk_checks_rc_prereleases(self):
        text = _workflow("release-apk.yml")
        # PyYAML reads the bare key `on` as True.
        triggers = yaml.safe_load(text)[True]
        self.assertEqual(triggers["release"], {"types": ["published"]})
        self.assertIn("--json isPrerelease", text)
        self.assertIn("an rc must precede its final", text)
        self.assertIn("scripts/next-version.sh", text)
        self.assertNotIn("--latest", text)

    def test_deploy_never_follows_a_release_or_a_tag(self):
        # Production and the :latest image follow CI on main only, and CI
        # never runs for a tag, so an rc prerelease deploys nothing.
        deploy = yaml.safe_load(_workflow("deploy.yml"))[True]
        self.assertEqual(set(deploy), {"workflow_run", "workflow_dispatch"})
        self.assertEqual(deploy["workflow_run"]["workflows"], ["CI"])
        ci = yaml.safe_load(_workflow("ci.yml"))[True]
        self.assertEqual(ci["push"], {"branches": ["main"]})


if __name__ == "__main__":
    unittest.main()
