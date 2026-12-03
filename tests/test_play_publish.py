"""scripts/play_publish.py: Play Developer API calls, without the network."""

import json
import os
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import play_publish as pp  # noqa: E402


class Resp:
    def __init__(self, status, body):
        self.status_code = status
        self._body = body
        self.content = json.dumps(body).encode() if body is not None else b""
        self.text = self.content.decode()

    def json(self):
        return self._body


class FakePlay:
    """Records calls; answers from a list of (match, status, body) rules."""

    def __init__(self, rules):
        self.rules = list(rules)
        self.calls = []
        self.edits = 0

    def request(self, method, url, timeout=None, **kw):
        self.calls.append((method, url, kw.get("json")))
        if method == "POST" and url.endswith("/edits"):
            self.edits += 1
            return Resp(200, {"id": f"e{self.edits}"})
        for i, (match, status, body) in enumerate(self.rules):
            if match(method, url):
                self.rules.pop(i)
                return Resp(status, body)
        return Resp(200, {})

    def puts(self):
        return [(u, j) for m, u, j in self.calls if m == "PUT"]

    def commits(self):
        return [u for m, u, _ in self.calls if m == "POST" and ":commit" in u]


def is_upload(m, u):
    return m == "POST" and "/bundles" in u


def is_commit(m, u):
    return ":commit" in u


def err(msg):
    return {"error": {"message": msg}}


class UploadTests(unittest.TestCase):
    def setUp(self):
        fd, self.aab = tempfile.mkstemp(suffix=".aab")
        os.write(fd, b"aab")
        os.close(fd)
        self.addCleanup(os.remove, self.aab)
        self.log = []

    def run_upload(self, play, status="completed"):
        return pp.upload(play, self.aab, 26120306, "internal", "26.12.03-6",
                         {"en-US": "x"}, status, log=self.log.append)

    def test_uploads_assigns_and_commits(self):
        play = FakePlay([(is_upload, 200, {"versionCode": 26120306})])
        self.assertEqual(self.run_upload(play), "completed")
        (url, body), = play.puts()
        self.assertTrue(url.endswith("/edits/e1/tracks/internal"))
        rel = body["releases"][0]
        self.assertEqual(rel["versionCodes"], ["26120306"])
        self.assertEqual(rel["status"], "completed")
        self.assertEqual(rel["releaseNotes"], [{"language": "en-US", "text": "x"}])
        self.assertEqual(len(play.commits()), 1)
        self.assertTrue(play.commits()[0].endswith(":commit?changesInReviewBehavior=ERROR_IF_IN_REVIEW"))

    def test_reused_version_code_is_assigned_not_uploaded(self):
        play = FakePlay([(is_upload, 403, err("APK specifies a version code that has already been used."))])
        self.run_upload(play)
        self.assertEqual(len(play.puts()), 1)
        self.assertIn("already on Play", self.log[0])

    def test_wrong_version_code_in_bundle_fails(self):
        play = FakePlay([(is_upload, 200, {"versionCode": 1})])
        with self.assertRaisesRegex(pp.PlayError, "expected 26120306"):
            self.run_upload(play)
        self.assertEqual(play.commits(), [])

    def test_draft_app_retries_once_as_draft(self):
        play = FakePlay([
            (is_upload, 200, {"versionCode": 26120306}),
            (is_commit, 400, err("Only releases with status draft may be created on draft app.")),
            (is_upload, 403, err("Version code 26120306 has already been used.")),
        ])
        self.assertEqual(self.run_upload(play), "draft")
        self.assertEqual(play.edits, 2)
        self.assertEqual(play.puts()[-1][1]["releases"][0]["status"], "draft")

    def test_other_errors_are_raised(self):
        play = FakePlay([(is_upload, 403, err("The caller does not have permission"))])
        with self.assertRaisesRegex(pp.PlayError, "HTTP 403: The caller does not have permission"):
            self.run_upload(play)
        self.assertEqual(play.edits, 1)


class PromoteTests(unittest.TestCase):
    def source(self, codes):
        body = {"releases": [{"name": "26.12.03-6", "versionCodes": codes, "status": "completed",
                              "releaseNotes": [{"language": "en-US", "text": "notes"}]}]}
        return (lambda m, u: m == "GET" and u.endswith("/tracks/internal"), 200, body)

    def test_copies_release_with_notes(self):
        play = FakePlay([self.source(["26120306"])])
        pp.promote(play, 26120306, "internal", "production", "inProgress", 0.2, log=print)
        (url, body), = play.puts()
        self.assertTrue(url.endswith("/tracks/production"))
        rel = body["releases"][0]
        self.assertEqual(rel["status"], "inProgress")
        self.assertEqual(rel["userFraction"], 0.2)
        self.assertEqual(rel["releaseNotes"], [{"language": "en-US", "text": "notes"}])

    def test_staged_rollout_advanced_from_target_track(self):
        target = (lambda m, u: m == "GET" and u.endswith("/tracks/production"), 200,
                  {"releases": [{"name": "26.12.03-6", "versionCodes": ["26120306"], "status": "inProgress",
                                 "userFraction": 0.2}]})
        play = FakePlay([target, self.source(["26120399"])])
        pp.promote(play, 26120306, "internal", "production", "completed", log=print)
        (url, body), = play.puts()
        self.assertEqual(body["releases"][0]["status"], "completed")
        self.assertNotIn("userFraction", body["releases"][0])

    def test_missing_version_code_fails(self):
        play = FakePlay([self.source(["26120305"])])
        with self.assertRaisesRegex(pp.PlayError, "not on the internal track"):
            pp.promote(play, 26120306, "internal", "alpha", log=print)
        self.assertEqual(play.commits(), [])


class NotesTests(unittest.TestCase):
    URL = "https://github.com/o/r/releases/tag/v26.12.03-6"

    def test_bullets_cleaned(self):
        body = ("### New features\n\n- feat(push): send in each language (#150)\n"
                "- Fix the [timer](https://x) by @someone in https://x/pull/1\n\n"
                "**Full changelog**: https://x/compare/a...b\n")
        n = pp.notes(body, self.URL)
        self.assertEqual(n["en-US"], "• feat(push): send in each language\n• Fix the timer"
                         f"\nFull list: {self.URL}")
        self.assertIn(self.URL, n["iw-IL"])

    def test_limit_respected_at_line_boundary(self):
        body = "\n".join(f"- change number {i} with some words" for i in range(60))
        n = pp.notes(body, self.URL)
        self.assertLessEqual(len(n["en-US"]), pp.NOTES_LIMIT)
        self.assertLessEqual(len(n["iw-IL"]), pp.NOTES_LIMIT)
        self.assertTrue(n["en-US"].endswith(self.URL))
        self.assertIn("• change number 0", n["en-US"])

    def test_empty_body(self):
        self.assertTrue(pp.notes("", self.URL)["en-US"].startswith("Fixes and improvements."))


class CliTests(unittest.TestCase):
    def test_promote_rejects_same_track(self):
        with self.assertRaises(SystemExit):
            pp.main(["promote", "--version-code", "1", "--track", "internal"])

    def test_in_progress_needs_fraction(self):
        with self.assertRaises(SystemExit):
            pp.main(["promote", "--version-code", "1", "--track", "production", "--status", "inProgress"])


if __name__ == "__main__":
    unittest.main()
