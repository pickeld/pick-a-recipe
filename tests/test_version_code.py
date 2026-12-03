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

from version_code import (  # noqa: E402
    LEGACY_MONTHLY_TAGS, MAX_RC, parse_daily, split_rc, version_code,
)

ANDROID_MAX_VERSION_CODE = 2_100_000_000
# The highest code the monthly scheme could produce, v99.12.999.
MONTHLY_MAX = 9_912_999
# The highest code the daily scheme gave before the x10 scale, v99.12.31-99
# under YYMMDD*100 + S. The daily codes shipped so far are all below it.
OLD_DAILY_MAX = 99_123_199


def run_cli(*args):
    return subprocess.run(
        [sys.executable, SCRIPT, *args], capture_output=True, text=True
    )


class MappingTests(unittest.TestCase):
    def test_daily_codes(self):
        cases = {
            "v26.12.03": 261203009,
            "v26.12.03-2": 261203029,
            "v26.12.03-10": 261203109,
            "v26.12.03-99": 261203999,
            "v28.02.29": 280229009,
            "v99.12.31-99": 991231999,
            "v26.12.04-rc1": 261204001,
            "v26.12.04-rc8": 261204008,
            "v26.12.04-2-rc3": 261204023,
            "v99.12.31-99-rc8": 991231998,
        }
        for tag, code in cases.items():
            with self.subTest(tag=tag):
                self.assertEqual(version_code(tag), code)

    def test_parse_daily(self):
        self.assertEqual(parse_daily("v26.12.03"), (datetime.date(2026, 12, 3), 1))
        self.assertEqual(parse_daily("v26.12.03-2"), (datetime.date(2026, 12, 3), 2))
        self.assertEqual(parse_daily("v27.01.01-99"), (datetime.date(2027, 1, 1), 99))

    def test_parse_daily_refuses_rc_tags(self):
        # release_tags.py counts the day's releases with parse_daily, so an rc
        # must never look like one.
        for tag in ("v26.12.03-rc1", "v26.12.03-2-rc1"):
            with self.subTest(tag=tag):
                with self.assertRaises(ValueError):
                    parse_daily(tag)

    def test_split_rc(self):
        self.assertEqual(split_rc("v26.12.04-rc1"), ("v26.12.04", 1))
        self.assertEqual(split_rc("v26.12.04-2-rc8"), ("v26.12.04-2", 8))
        self.assertEqual(split_rc("v26.12.04"), ("v26.12.04", None))
        self.assertEqual(split_rc("v26.12.04-rc9"), ("v26.12.04-rc9", None))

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
            "26.12.03",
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
            # rc: K is 1-8 with no padding, after a daily tag only, once.
            "v26.12.03-rc0", "v26.12.03-rc9", "v26.12.03-rc01", "v26.12.03-rc10",
            "v26.12.03-rc", "v26.12.03rc1", "v26.12.03-RC1", "v26.12.03-rc1 ",
            "v26.12.03-1-rc1", "v26.12.03-rc1-rc2", "v26.12.03-rc1-2",
            "v26.12.5-rc1", "v26.12.0-rc1", "v1.9.25-rc1", "v26.02.30-rc1", "-rc1",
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
            "v26.12.03-99-rc1", "v26.12.03-99", "v26.12.04-rc1", "v26.12.04-rc2",
            "v26.12.04-rc8", "v26.12.04", "v26.12.04-2-rc1", "v26.12.04-2",
            "v26.12.31-2", "v27.01.01-rc1", "v27.01.01",
            "v27.02.28", "v27.03.01", "v99.12.31-99-rc8", "v99.12.31-99",
        ]
        codes = [36] + [version_code(tag) for tag in tags[1:]]
        self.assertEqual(codes, sorted(codes))
        self.assertEqual(len(set(codes)), len(codes))
        shuffled = list(tags[1:])
        random.Random(7).shuffle(shuffled)
        self.assertEqual(sorted(shuffled, key=version_code), tags[1:])

    def test_limits(self):
        self.assertEqual(version_code("v99.12.31-99"), 991_231_999)
        self.assertLess(version_code("v99.12.31-99"), ANDROID_MAX_VERSION_CODE)
        self.assertGreater(version_code("v26.01.01"), MONTHLY_MAX)

    def test_every_new_code_is_above_every_shipped_code(self):
        # The x10 jump: the lowest code the new scale can give is above the
        # highest the old daily scale could, and so above the monthly and
        # v1.x codes too.
        lowest = version_code("v26.01.01-rc1")
        self.assertEqual(lowest, 260_101_001)
        self.assertGreater(lowest, OLD_DAILY_MAX)
        self.assertGreater(OLD_DAILY_MAX, MONTHLY_MAX)

    def test_rc_sits_between_its_final_and_the_previous_release(self):
        # Every (day, S) pair a release can have, at the tightest boundaries:
        # the last slot of a day against the next day's first, month and year
        # ends, and an ordinary step within a day.
        pairs = [
            ("v26.12.03", "v26.12.03-2"),
            ("v26.12.03-98", "v26.12.03-99"),
            ("v26.12.03-99", "v26.12.04"),
            ("v26.12.31-99", "v27.01.01"),
            ("v28.02.28-99", "v28.02.29"),
            ("v99.12.30-99", "v99.12.31"),
        ]
        for previous, final in pairs:
            with self.subTest(final=final):
                codes = [version_code(f"{final}-rc{k}") for k in range(1, MAX_RC + 1)]
                self.assertGreater(codes[0], version_code(previous))
                self.assertEqual(codes, sorted(set(codes)))
                self.assertGreater(version_code(final), codes[-1])


class CliTests(unittest.TestCase):
    def test_prints_the_code(self):
        result = run_cli("v26.12.03-2")
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stdout, "261203029\n")
        self.assertEqual(result.stderr, "")

    def test_legacy_tag_fails(self):
        result = run_cli("v1.9.25")
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stdout, "")
        self.assertIn(
            "version_code: 'v1.9.25' is not a calendar version vYY.MM.DD[-N][-rcK]",
            result.stderr,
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
        self.assertEqual((result.returncode, result.stdout), (0, "261203009\n"))
        result = run_cli("--", "v26.12.04-rc1")
        self.assertEqual((result.returncode, result.stdout), (0, "261204001\n"))


class WorkflowTests(unittest.TestCase):
    def build_step(self, workflow, step):
        path = os.path.join(ROOT, ".github", "workflows", workflow)
        with open(path, encoding="utf-8") as handle:
            text = handle.read()
        build = text[text.index(f"- name: {step}"):]
        return text, build[: build.index("\n      - name:", 1)]

    def test_release_lanes_build_with_the_tag_code_and_their_own_key(self):
        for workflow, step, task, key in (
            ("release-apk.yml", "Build release APK", ":app:assembleRelease", "apk"),
            ("release-play.yml", "Build release bundle", ":app:bundleRelease", "upload"),
        ):
            with self.subTest(workflow=workflow):
                text, build = self.build_step(workflow, step)
                self.assertIn(task, build)
                self.assertIn(f"-Ppar.signingKey={key}", build)
                self.assertIn('-PversionCode="$VERSION_CODE"', build)
                self.assertIn('-PversionName="$VERSION"', build)
                self.assertNotIn("run_number", build)
                self.assertNotIn("flutter", text.lower())
                self.assertIn('version_code.py -- "$TAG"', text)

    APP_SIGNING = "6B:F7:F4:A5:22:33:A0:8D:5F:DE:B9:ED:79:A1:46:F5:1B:AF:14:BB:C0:90:BC:AB:B0:36:BB:9D:8C:6B:38:06"
    UPLOAD = "F3:80:A3:D1:25:43:01:0F:37:9A:40:16:56:A6:DD:20:92:B4:22:D3:86:38:1F:7C:14:BB:00:6A:1E:41:3A:C3"

    def test_each_lane_fails_unless_signed_with_its_pinned_key(self):
        gradle_path = os.path.join(ROOT, "mobile", "android", "app", "build.gradle.kts")
        with open(gradle_path, encoding="utf-8") as handle:
            gradle = handle.read()
        self.assertIn(f'appSigningCertSha256 = "{self.APP_SIGNING}"', gradle)
        self.assertIn(f'uploadCertSha256 = "{self.UPLOAD}"', gradle)
        self.assertNotEqual(self.APP_SIGNING, self.UPLOAD)
        for workflow, step, want in (
            ("release-apk.yml", "Check the APK is signed with the app signing key",
             self.APP_SIGNING.replace(":", "")),
            ("release-play.yml", "Check the bundle is signed with the upload key", self.UPLOAD),
        ):
            with self.subTest(workflow=workflow):
                _, check = self.build_step(workflow, step)
                self.assertIn(f"want={want}\n", check)
                self.assertIn("exit 1", check)

    def test_the_apk_signer_check_reads_every_apksigner_format(self):
        _, check = self.build_step("release-apk.yml", "Check the APK is signed with the app signing key")
        start = check.index("got=$(")
        got = check[start:check.index("sort -u)", start) + len("sort -u)")]
        script = 'certs=$(cat); ' + got.replace("\\\n", " ") + '; printf "%s" "$got"'
        mine = self.APP_SIGNING.replace(":", "").lower()
        other = "ab" * 32
        for output, want in (
            (f"V2 Signer: certificate DN: CN=x\nV2 Signer: certificate SHA-256 digest: {mine}\n", mine.upper()),
            (f"Signer #1 certificate DN: CN=x\nSigner #1 certificate SHA-256 digest: {mine}\n", mine.upper()),
            (f"V2 Signer: certificate SHA-256 digest: {mine}\nV3 Signer: certificate SHA-256 digest: {mine}\n", mine.upper()),
            (f"V2 Signer: certificate SHA-256 digest: {mine}\nV2 Signer: certificate SHA-256 digest: {other}\n",
             f"{mine.upper()}\n{other.upper()}"),
            ("Verifies\n", ""),
        ):
            with self.subTest(output=output[:30]):
                out = subprocess.run(["bash", "-c", script], input=output,
                                     capture_output=True, text=True, check=True).stdout
                self.assertEqual(out, want)

    def test_key_aliases_are_repository_variables(self):
        # As secrets their value ("upload") was masked in every log line.
        for workflow in ("release-apk.yml", "release-play.yml", "play-signing-export.yml"):
            with self.subTest(workflow=workflow):
                with open(os.path.join(ROOT, ".github", "workflows", workflow), encoding="utf-8") as handle:
                    text = handle.read()
                self.assertNotRegex(text, r"secrets\.\w*KEY_ALIAS")
                self.assertRegex(text, r"vars\.(ANDROID|PLAY_UPLOAD)_KEY_ALIAS")

    def test_key_properties_values_survive_java_properties_load(self):
        for workflow, step in (
            ("release-apk.yml", "Restore signing keystore"),
            ("release-play.yml", "Restore upload keystore"),
        ):
            with self.subTest(workflow=workflow):
                _, restore = self.build_step(workflow, step)
                esc = next(line.strip() for line in restore.splitlines() if line.strip().startswith("esc()"))
                out = subprocess.run(["bash", "-c", esc + '; esc "$1"', "_", "a\\b\\\\c"],
                                     capture_output=True, text=True, check=True).stdout
                # Properties.load reads \\ back as one backslash.
                self.assertEqual(out, "a\\\\b\\\\\\\\c")
                self.assertNotRegex(restore, r"=%s\\n' \"\$(?!\()")

    def test_play_dry_run_uploads_nothing(self):
        for step in ("Upload to the internal track", "Write release notes", "Verify release ref"):
            with self.subTest(step=step):
                _, body = self.build_step("release-play.yml", step)
                self.assertIn("if: ${{ !inputs.dry_run }}", body)

    def test_the_kotlin_app_has_one_home(self):
        self.assertFalse(os.path.exists(os.path.join(ROOT, "mobile", "android-next")))

if __name__ == "__main__":
    unittest.main()
