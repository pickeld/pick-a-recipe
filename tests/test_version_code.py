"""scripts/version_code.py: calendar tags to Android and iOS build versions."""

import os
import random
import re
import subprocess
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPT = os.path.join(ROOT, "scripts", "version_code.py")
sys.path.insert(0, os.path.join(ROOT, "scripts"))

from version_code import version_code  # noqa: E402


def run_cli(*args):
    return subprocess.run(
        [sys.executable, SCRIPT, *args], capture_output=True, text=True
    )


def version_sort_key(tag):
    """Order tags the way `sort -V` does for vYY.M.N: digit runs as numbers."""
    return [int(part) if part.isdigit() else part for part in re.split(r"(\d+)", tag)]


class MappingTests(unittest.TestCase):
    def test_known_codes(self):
        cases = {
            "v26.1.0": 2601000,
            "v26.12.3": 2612003,
            "v26.12.999": 2612999,
            "v99.12.999": 9912999,
        }
        for tag, code in cases.items():
            with self.subTest(tag=tag):
                self.assertEqual(version_code(tag), code)

    def test_rejections(self):
        rejected = [
            # SemVer tags from before the switch; v1.9.25 must not become 109025.
            "v1.9.24", "v1.9.25", "junk", "",
            "26.12.0", "v26.12.0-rc1",
            " v26.12.0", "v26.12.0 ", "v26.12.0\n",
            "v\u0662\u0666.12.0",  # Arabic-Indic digits for 26
            # Zero padding: v26.12.08 and v26.12.8 would share a code.
            "v26.01.0", "v26.12.08", "v26.12.00",
            "v26.0.0", "v26.13.0", "v26.12.1000",
            "v25.12.0", "v00.1.0", "v2100.1.0",
        ]
        for tag in rejected:
            with self.subTest(tag=tag):
                with self.assertRaises(ValueError):
                    version_code(tag)

    def test_codes_follow_version_order(self):
        tags = [
            "v26.1.0", "v26.1.9", "v26.1.10",
            "v26.9.998", "v26.9.999", "v26.10.0", "v26.10.1",
            "v26.12.0", "v26.12.999", "v27.1.0", "v27.1.1",
        ]
        shuffled = list(tags)
        random.Random(7).shuffle(shuffled)
        by_version = sorted(shuffled, key=version_sort_key)
        self.assertEqual(by_version, tags)
        by_code = sorted(shuffled, key=version_code)
        self.assertEqual(by_code, by_version)
        self.assertEqual(len({version_code(t) for t in tags}), len(tags))


class CliTests(unittest.TestCase):
    def test_prints_the_code(self):
        result = run_cli("v26.12.3")
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stdout, "2612003\n")
        self.assertEqual(result.stderr, "")

    def test_legacy_tag_fails(self):
        result = run_cli("v1.9.25")
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stdout, "")
        self.assertIn("version_code: 'v1.9.25' is not a calendar version vYY.M.N", result.stderr)

    def test_bad_arguments(self):
        for args in ((), ("v26.12.0", "v26.12.1"), ("--name", "v26.12.0")):
            with self.subTest(args=args):
                result = run_cli(*args)
                self.assertEqual(result.returncode, 2)
                self.assertEqual(result.stdout, "")

    def test_option_like_tags_after_double_dash_are_rejected(self):
        # The workflows call the script with `--`, so -h is a bad tag, not help.
        for tag in ("-h", "--help", "--he"):
            with self.subTest(tag=tag):
                result = run_cli("--", tag)
                self.assertEqual(result.returncode, 1)
                self.assertEqual(result.stdout, "")
        result = run_cli("--", "v26.12.3")
        self.assertEqual((result.returncode, result.stdout), (0, "2612003\n"))


class WorkflowTests(unittest.TestCase):
    def test_release_apk_builds_with_the_tag_code(self):
        path = os.path.join(ROOT, ".github", "workflows", "release-apk.yml")
        with open(path, encoding="utf-8") as handle:
            text = handle.read()
        build = text[text.index("- name: Build release APK"):]
        build = build[: build.index("\n      - name:", 1)]
        self.assertIn('--build-number="$VERSION_CODE"', build)
        self.assertNotIn("run_number", build)
        self.assertIn('version_code.py -- "$TAG"', text)


if __name__ == "__main__":
    unittest.main()
