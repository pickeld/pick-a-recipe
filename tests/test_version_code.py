"""scripts/version_code.py: calendar tags to Android and iOS build versions."""

import datetime
import os
import random
import subprocess
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPT = os.path.join(ROOT, "scripts", "version_code.py")
sys.path.insert(0, os.path.join(ROOT, "scripts"))

from version_code import LEGACY_MONTHLY_TAGS, parse_daily, version_code  # noqa: E402

ANDROID_MAX_VERSION_CODE = 2_100_000_000
# The highest code the monthly scheme could produce, v99.12.999.
MONTHLY_MAX = 9_912_999


def run_cli(*args):
    return subprocess.run(
        [sys.executable, SCRIPT, *args], capture_output=True, text=True
    )


class MappingTests(unittest.TestCase):
    def test_daily_codes(self):
        cases = {
            "v26.12.03": 26120300,
            "v26.12.03-2": 26120302,
            "v26.12.03-10": 26120310,
            "v26.12.03-99": 26120399,
            "v28.02.29": 28022900,
            "v99.12.31-99": 99123199,
        }
        for tag, code in cases.items():
            with self.subTest(tag=tag):
                self.assertEqual(version_code(tag), code)

    def test_parse_daily(self):
        self.assertEqual(parse_daily("v26.12.03"), (datetime.date(2026, 12, 3), 1))
        self.assertEqual(parse_daily("v26.12.03-2"), (datetime.date(2026, 12, 3), 2))
        self.assertEqual(parse_daily("v27.01.01-99"), (datetime.date(2027, 1, 1), 99))

    def test_legacy_monthly_tags_keep_their_codes(self):
        self.assertEqual(version_code("v26.12.0"), 2612000)
        self.assertEqual(version_code("v26.12.5"), 2612005)
        for tag in LEGACY_MONTHLY_TAGS:
            with self.subTest(tag=tag):
                self.assertLess(version_code(tag), version_code("v26.01.01"))

    def test_rejections(self):
        rejected = [
            # SemVer tags from before the switch; v1.9.25 must not become a date.
            "v1.9.24", "v1.9.25", "junk", "",
            "26.12.03", "v26.12.03-rc1",
            " v26.12.03", "v26.12.03 ", "v26.12.03\n",
            "v\u0662\u0666.12.03",  # Arabic-Indic digits for 26
            # Padding: every spelling of a day has one code.
            "v26.11.3", "v26.12.6", "v26.1.03", "v26.12.3x",
            # Not a real date.
            "v26.00.01", "v26.13.01", "v26.12.00", "v26.12.32",
            "v26.02.30", "v27.02.29",
            # There is no -1, and the suffix has no padding or third digit.
            "v26.12.03-1", "v26.12.03-0", "v26.12.03-02", "v26.12.03-100",
            "v25.12.03", "v00.01.01", "v2026.12.03",
        ]
        for tag in rejected:
            with self.subTest(tag=tag):
                with self.assertRaises(ValueError):
                    version_code(tag)

    def test_codes_follow_release_order(self):
        tags = [
            "v1.9.25",  # stands in for every v1.x APK (versionCode up to 36)
            "v26.12.0", "v26.12.5",
            "v26.12.03", "v26.12.03-2", "v26.12.03-9", "v26.12.03-10",
            "v26.12.03-99", "v26.12.04", "v26.12.31-2", "v27.01.01",
            "v27.02.28", "v27.03.01", "v99.12.31-99",
        ]
        codes = [36] + [version_code(tag) for tag in tags[1:]]
        self.assertEqual(codes, sorted(codes))
        self.assertEqual(len(set(codes)), len(codes))
        shuffled = list(tags[1:])
        random.Random(7).shuffle(shuffled)
        self.assertEqual(sorted(shuffled, key=version_code), tags[1:])

    def test_limits(self):
        self.assertLess(version_code("v99.12.31-99"), ANDROID_MAX_VERSION_CODE)
        self.assertGreater(version_code("v26.01.01"), MONTHLY_MAX)


class CliTests(unittest.TestCase):
    def test_prints_the_code(self):
        result = run_cli("v26.12.03-2")
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stdout, "26120302\n")
        self.assertEqual(result.stderr, "")

    def test_legacy_tag_fails(self):
        result = run_cli("v1.9.25")
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stdout, "")
        self.assertIn(
            "version_code: 'v1.9.25' is not a calendar version vYY.MM.DD[-N]", result.stderr
        )

    def test_bad_arguments(self):
        for args in ((), ("v26.12.03", "v26.12.04"), ("--name", "v26.12.03")):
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
        result = run_cli("--", "v26.12.03")
        self.assertEqual((result.returncode, result.stdout), (0, "26120300\n"))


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
