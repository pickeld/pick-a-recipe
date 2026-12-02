"""scripts/yt_dlp_latest.py: reading, comparing and bumping the yt-dlp pin."""

import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import yt_dlp_latest  # noqa: E402
from yt_dlp_latest import PinError, newer_version, read_pin, rewrite_pin  # noqa: E402

REQUIREMENTS = """\
# Pinned; bumped by the daily workflow.
yt-dlp[curl-cffi]==2026.11.23
faster_whisper
pydantic>=2
"""


def _file(version, yanked=False):
    return {"filename": f"yt_dlp-{version}-py3-none-any.whl", "yanked": yanked}


def pypi(latest, releases=None, yanked=False):
    """A trimmed https://pypi.org/pypi/yt-dlp/json body."""
    if releases is None:
        releases = {latest: [_file(latest, yanked)]}
    return {
        "info": {"version": latest, "yanked": False},
        "releases": releases,
        "urls": releases.get(latest, []),
    }


class _TempDir(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)

    def _write(self, text, name="requirements.txt"):
        path = os.path.join(self._tmp.name, name)
        with open(path, "w", encoding="utf-8", newline="") as handle:
            handle.write(text)
        return path

    def _read(self, path):
        with open(path, encoding="utf-8", newline="") as handle:
            return handle.read()


class ReadPinTests(_TempDir):
    def test_reads_the_pin_with_extras(self):
        self.assertEqual(read_pin(self._write(REQUIREMENTS)), "2026.11.23")

    def test_repo_requirements_are_pinned(self):
        # The workflow and the image check both depend on this.
        read_pin(os.path.join(ROOT, "requirements.txt"))

    def test_missing(self):
        with self.assertRaisesRegex(PinError, "no yt-dlp"):
            read_pin(self._write("faster_whisper\n# yt-dlp==2026.1.1\n"))

    def test_similarly_named_package_is_not_the_pin(self):
        path = self._write("yt-dlp-ejs==0.3.1\nyt-dlp==2026.11.23\n")
        self.assertEqual(read_pin(path), "2026.11.23")

    def test_duplicate(self):
        with self.assertRaisesRegex(PinError, "more than once"):
            read_pin(self._write("yt-dlp[curl-cffi]==2026.11.23\nyt_dlp==2026.11.23\n"))

    def test_unpinned(self):
        with self.assertRaisesRegex(PinError, "not pinned"):
            read_pin(self._write("yt-dlp[curl-cffi]\n"))

    def test_range_is_not_a_pin(self):
        with self.assertRaisesRegex(PinError, "not pinned"):
            read_pin(self._write("yt-dlp[curl-cffi]>=2026.11.23\n"))

    def test_wildcard_is_not_a_pin(self):
        with self.assertRaisesRegex(PinError, "invalid version"):
            read_pin(self._write("yt-dlp==2026.11.*\n"))


class NewerVersionTests(unittest.TestCase):
    def test_newer_release(self):
        self.assertEqual(newer_version("2026.11.23", pypi("2026.12.1")), "2026.12.1")

    def test_same_release(self):
        self.assertIsNone(newer_version("2026.11.23", pypi("2026.11.23")))

    def test_zero_padded_pin_equals_pypi_form(self):
        # yt_dlp.version.__version__ pads the month and day; PyPI does not.
        self.assertIsNone(newer_version("2026.08.19", pypi("2026.8.19")))

    def test_ordering_is_numeric(self):
        # As strings, "2026.10.21" < "2026.9.30" would make this a downgrade.
        self.assertEqual(newer_version("2026.9.30", pypi("2026.10.21")), "2026.10.21")
        self.assertIsNone(newer_version("2026.11.23", pypi("2026.10.21")))
        self.assertEqual(newer_version("2026.11.23", pypi("2026.11.23.1")), "2026.11.23.1")

    def test_four_part_hotfix_is_older_than_the_next_release(self):
        self.assertIsNone(newer_version("2026.11.24", pypi("2026.11.23.1")))

    def test_never_downgrades(self):
        self.assertIsNone(newer_version("2026.11.23", pypi("2026.11.1")))

    def test_nightly_is_ignored(self):
        self.assertIsNone(newer_version("2026.11.23", pypi("2026.12.2.20153.dev0")))

    def test_prerelease_is_ignored(self):
        self.assertIsNone(newer_version("2026.11.23", pypi("2026.12.1rc1")))

    def test_nightlies_in_releases_do_not_matter(self):
        releases = {
            "2026.11.23": [_file("2026.11.23")],
            "2026.11.24.232653.dev0": [_file("2026.11.24.232653.dev0")],
        }
        self.assertIsNone(newer_version("2026.11.23", pypi("2026.11.23", releases)))

    def test_yanked_release_is_skipped(self):
        self.assertIsNone(newer_version("2026.11.23", pypi("2026.12.1", yanked=True)))

    def test_partly_yanked_release_is_used(self):
        releases = {"2026.12.1": [_file("2026.12.1", yanked=True), _file("2026.12.1")]}
        self.assertEqual(newer_version("2026.11.23", pypi("2026.12.1", releases)), "2026.12.1")

    def test_release_marked_yanked_in_info(self):
        data = pypi("2026.12.1")
        data["info"]["yanked"] = True
        self.assertIsNone(newer_version("2026.11.23", data))

    def test_release_without_files_is_skipped(self):
        self.assertIsNone(newer_version("2026.11.23", pypi("2026.12.1", {"2026.12.1": []})))

    def test_falls_back_to_urls_without_releases(self):
        data = pypi("2026.12.1")
        del data["releases"]
        self.assertEqual(newer_version("2026.11.23", data), "2026.12.1")

    def test_missing_version(self):
        with self.assertRaises(ValueError):
            newer_version("2026.11.23", {"info": {}})
        with self.assertRaises(ValueError):
            newer_version("2026.11.23", [])

    def test_invalid_version(self):
        with self.assertRaisesRegex(ValueError, "not a valid version"):
            newer_version("2026.11.23", pypi("latest"))


class RewritePinTests(_TempDir):
    def test_exact_rewrite(self):
        path = self._write(REQUIREMENTS)
        self.assertEqual(rewrite_pin(path, "2026.12.1"), "2026.12.1")
        self.assertEqual(self._read(path), REQUIREMENTS.replace("2026.11.23", "2026.12.1"))

    def test_keeps_comment_marker_and_line_endings(self):
        text = "flask\r\nyt-dlp[curl-cffi] == 2026.11.23 ; python_version >= '3.10'  # pin\r\nopenai"
        path = self._write(text)
        rewrite_pin(path, "2026.12.1")
        self.assertEqual(
            self._read(path),
            "flask\r\nyt-dlp[curl-cffi] ==2026.12.1 ; python_version >= '3.10'  # pin\r\nopenai",
        )

    def test_writes_the_normalised_form(self):
        path = self._write(REQUIREMENTS)
        self.assertEqual(rewrite_pin(path, "2026.12.01"), "2026.12.1")
        self.assertEqual(read_pin(path), "2026.12.1")

    def test_refuses_downgrade(self):
        path = self._write(REQUIREMENTS)
        with self.assertRaisesRegex(PinError, "downgrade"):
            rewrite_pin(path, "2026.11.1")
        self.assertEqual(self._read(path), REQUIREMENTS)

    def test_refuses_prerelease(self):
        path = self._write(REQUIREMENTS)
        with self.assertRaisesRegex(PinError, "pre-release"):
            rewrite_pin(path, "2026.12.2.20153.dev0")
        self.assertEqual(self._read(path), REQUIREMENTS)

    def test_refuses_unpinned_file(self):
        path = self._write("yt-dlp[curl-cffi]\n")
        with self.assertRaises(PinError):
            rewrite_pin(path, "2026.12.1")
        self.assertEqual(self._read(path), "yt-dlp[curl-cffi]\n")


class CommandLineTests(_TempDir):
    def _run(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = yt_dlp_latest.main(list(args))
        return code, out.getvalue(), err.getvalue()

    def test_current(self):
        req = self._write(REQUIREMENTS)
        self.assertEqual(self._run("--requirements", req, "current"), (0, "2026.11.23\n", ""))

    def test_check_prints_newer(self):
        req = self._write(REQUIREMENTS)
        data = self._write(json.dumps(pypi("2026.12.1")), "pypi.json")
        self.assertEqual(
            self._run("--requirements", req, "check", "--pypi-json", data),
            (0, "2026.12.1\n", ""),
        )

    def test_check_prints_nothing_when_current(self):
        req = self._write(REQUIREMENTS)
        data = self._write(json.dumps(pypi("2026.11.23")), "pypi.json")
        self.assertEqual(self._run("--requirements", req, "check", "--pypi-json", data), (0, "", ""))

    def test_check_fails_on_malformed_json(self):
        req = self._write(REQUIREMENTS)
        data = self._write("<html>502 Bad Gateway</html>", "pypi.json")
        code, out, err = self._run("--requirements", req, "check", "--pypi-json", data)
        self.assertEqual((code, out), (1, ""))
        self.assertIn("yt_dlp_latest:", err)

    def test_check_fails_on_unpinned_requirements(self):
        req = self._write("yt-dlp\n")
        data = self._write(json.dumps(pypi("2026.12.1")), "pypi.json")
        code, out, err = self._run("--requirements", req, "check", "--pypi-json", data)
        self.assertEqual((code, out), (1, ""))
        self.assertIn("not pinned", err)

    def test_pin(self):
        req = self._write(REQUIREMENTS)
        self.assertEqual(self._run("--requirements", req, "pin", "2026.12.1"), (0, "2026.12.1\n", ""))
        self.assertEqual(read_pin(req), "2026.12.1")


if __name__ == "__main__":
    unittest.main()
