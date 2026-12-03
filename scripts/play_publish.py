#!/usr/bin/env python3
"""Upload an Android App Bundle to Google Play, or promote a release.

Used by .github/workflows/release-play.yml through the Play Developer API
(androidpublisher v3). Each command runs one edit: create it, change it,
commit it.

    upload   --aab FILE --version-code N --track internal --notes-file F
    promote  --version-code N --from-track internal --track alpha

The service account JSON key is read from the file named in
PLAY_SERVICE_ACCOUNT_FILE. Nothing secret is printed.

Two Play behaviors are handled here so a re-run or a new app needs no manual
step:

- A versionCode that Play already has (a re-run after a failed commit, say)
  is not uploaded again. The track gets the existing code.
- An app that has never been published ("draft app") accepts only draft
  releases. The edit is retried once with status "draft", and the run says
  so.

Release notes: `notes` turns a GitHub release body (written by release.yml)
into Play's per-language text, at most 500 characters each.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys

API = "https://androidpublisher.googleapis.com/androidpublisher/v3/applications"
UPLOAD_API = "https://androidpublisher.googleapis.com/upload/androidpublisher/v3/applications"
SCOPE = "https://www.googleapis.com/auth/androidpublisher"
PACKAGE = "com.pickel.pickarecipe"
TRACKS = ("internal", "alpha", "beta", "production")
NOTES_LIMIT = 500
# Play's error texts, matched loosely: Google rewords them now and then.
ALREADY_USED = re.compile(r"version code .*already been used", re.I)
DRAFT_ONLY = re.compile(r"draft app", re.I)


class PlayError(RuntimeError):
    """An API call failed. The message is Play's own error text."""


def session_from_env():
    """An authorized requests session for the service account."""
    # Imported here so the tests and `notes` need neither package.
    from google.oauth2 import service_account
    from google.auth.transport.requests import AuthorizedSession

    path = os.environ.get("PLAY_SERVICE_ACCOUNT_FILE", "")
    if not path or not os.path.isfile(path):
        raise PlayError("PLAY_SERVICE_ACCOUNT_FILE does not name a file")
    creds = service_account.Credentials.from_service_account_file(path, scopes=[SCOPE])
    return AuthorizedSession(creds)


class Edit:
    """One Play edit. Nothing changes on Play until commit()."""

    def __init__(self, session, package=PACKAGE):
        self.s = session
        self.base = f"{API}/{package}/edits"
        self.upload_base = f"{UPLOAD_API}/{package}/edits"
        self.id = self._call("POST", self.base, json={})["id"]

    def _call(self, method, url, **kw):
        r = self.s.request(method, url, timeout=kw.pop("timeout", 120), **kw)
        if r.status_code >= 400:
            try:
                msg = r.json()["error"]["message"]
            except (ValueError, KeyError, TypeError):
                msg = r.text[:500]
            raise PlayError(f"{method} {url.split('/edits')[-1] or '/edits'}: HTTP {r.status_code}: {msg}")
        return r.json() if r.content else {}

    def upload_bundle(self, path):
        with open(path, "rb") as f:
            body = self._call(
                "POST",
                f"{self.upload_base}/{self.id}/bundles?uploadType=media",
                data=f,
                headers={"Content-Type": "application/octet-stream"},
                timeout=900,
            )
        return int(body["versionCode"])

    def get_track(self, track):
        return self._call("GET", f"{self.base}/{self.id}/tracks/{track}")

    def set_track(self, track, release):
        body = {"track": track, "releases": [release]}
        return self._call("PUT", f"{self.base}/{self.id}/tracks/{track}", json=body)

    def commit(self, keep_review=False):
        # keep_review: fail rather than cancel a release Google is reviewing.
        # The default commit cancels that review and resubmits everything.
        query = "?changesInReviewBehavior=ERROR_IF_IN_REVIEW" if keep_review else ""
        return self._call("POST", f"{self.base}/{self.id}:commit{query}")


def make_release(version_code, name, status, notes=None, fraction=None):
    release = {"name": name, "versionCodes": [str(version_code)], "status": status}
    if notes:
        release["releaseNotes"] = [{"language": lang, "text": text} for lang, text in notes.items()]
    if status == "inProgress":
        release["userFraction"] = fraction
    return release


def _with_draft_retry(session, run, status, log):
    """Run run(edit, status) in a fresh edit; retry once as draft on a draft app."""
    try:
        return run(Edit(session), status)
    except PlayError as e:
        if status == "draft" or not DRAFT_ONLY.search(str(e)):
            raise
        log(f"Play says the app is still a draft app ({e}); retrying with status draft. "
            "Roll the release out by hand in Play Console until the app is first published.")
        return run(Edit(session), "draft")


def upload(session, aab, version_code, track, name, notes, status="completed", log=print):
    def run(edit, st):
        try:
            got = edit.upload_bundle(aab)
        except PlayError as e:
            if not ALREADY_USED.search(str(e)):
                raise
            log(f"versionCode {version_code} is already on Play; assigning it to {track} without re-uploading")
            got = version_code
        if got != version_code:
            raise PlayError(f"Play read versionCode {got} from the bundle, expected {version_code}")
        edit.set_track(track, make_release(version_code, name, st, notes))
        # Automatic uploads must never restart a review of another release.
        edit.commit(keep_review=True)
        return st

    return _with_draft_retry(session, run, status, log)


def _find(track_body, version_code):
    return [r for r in track_body.get("releases", []) if str(version_code) in r.get("versionCodes", [])]


def promote(session, version_code, from_track, track, status="completed", fraction=None, log=print):
    def run(edit, st):
        # Already on the target track (a staged rollout being raised or
        # completed): take it from there, since a newer build may have
        # replaced it on the source track meanwhile.
        match = _find(edit.get_track(track), version_code) or _find(edit.get_track(from_track), version_code)
        if not match:
            raise PlayError(f"versionCode {version_code} is not on the {from_track} track")
        rel = match[0]
        notes = {n["language"]: n["text"] for n in rel.get("releaseNotes", [])}
        edit.set_track(track, make_release(version_code, rel.get("name", str(version_code)), st, notes, fraction))
        edit.commit()
        return st

    return _with_draft_retry(session, run, status, log)


def _truncate(lines, limit, tail=""):
    out = ""
    for line in lines:
        candidate = f"{out}\n{line}" if out else line
        if len(candidate) + len(tail) > limit:
            break
        out = candidate
    return (out + tail) if out else tail.strip()


def notes(body, release_url, limit=NOTES_LIMIT):
    """Play release notes per language from a release.yml release body.

    English lists the bullet lines, dropping links and PR numbers, as many as
    fit. Hebrew gets a fixed line and the release link: commit subjects are
    English, and Play shows the Hebrew text to Hebrew users.
    """
    bullets = []
    for line in body.splitlines():
        m = re.match(r"\s*[-*]\s+(.*)", line)
        if not m:
            continue
        text = re.sub(r"\s*\(\[?#\d+\]?(\([^)]*\))?\)", "", m.group(1))  # (#123) or ([#123](url))
        text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", text)  # [label](url) -> label
        text = re.sub(r"\s+by @\S+.*$", "", text).strip()
        if text:
            bullets.append(f"• {text}")
    en_tail = f"\nFull list: {release_url}"
    en = _truncate(bullets, limit, en_tail) if bullets else f"Fixes and improvements.{en_tail}"
    he = f"שיפורים ותיקונים. הפירוט המלא (באנגלית): {release_url}"
    return {"en-US": en[:limit], "iw-IL": he[:limit]}


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = p.add_subparsers(dest="cmd", required=True)

    n = sub.add_parser("notes", help="write Play release notes JSON from a release body")
    n.add_argument("--body-file", required=True)
    n.add_argument("--release-url", required=True)
    n.add_argument("--out", required=True)

    u = sub.add_parser("upload", help="upload a bundle and put it on a track")
    u.add_argument("--aab", required=True)
    u.add_argument("--version-code", type=int, required=True)
    u.add_argument("--name", required=True, help="release name shown in Play Console")
    u.add_argument("--track", choices=TRACKS, default="internal")
    u.add_argument("--notes-file", help="JSON {language: text} from the notes command")
    u.add_argument("--status", choices=("completed", "draft"), default="completed")

    pr = sub.add_parser("promote", help="copy a release from one track to another")
    pr.add_argument("--version-code", type=int, required=True)
    pr.add_argument("--from-track", choices=TRACKS, default="internal")
    pr.add_argument("--track", choices=TRACKS, required=True)
    pr.add_argument("--status", choices=("completed", "draft", "inProgress"), default="completed")
    pr.add_argument("--fraction", type=float, help="share of users for status inProgress, 0 < f < 1")

    a = p.parse_args(argv)
    try:
        if a.cmd == "notes":
            with open(a.body_file, encoding="utf-8") as f:
                result = notes(f.read(), a.release_url)
            with open(a.out, "w", encoding="utf-8") as f:
                json.dump(result, f, ensure_ascii=False, indent=2)
            print(result["en-US"])
            return 0
        if a.cmd == "upload":
            rel_notes = None
            if a.notes_file:
                with open(a.notes_file, encoding="utf-8") as f:
                    rel_notes = json.load(f)
            st = upload(session_from_env(), a.aab, a.version_code, a.track, a.name, rel_notes, a.status)
            print(f"versionCode {a.version_code} is on {a.track} ({st})")
            return 0
        if a.track == a.from_track:
            p.error("--track must differ from --from-track")
        if a.status == "inProgress" and not (a.fraction and 0 < a.fraction < 1):
            p.error("status inProgress needs --fraction between 0 and 1")
        if a.status != "inProgress" and a.fraction is not None:
            p.error("--fraction applies only to status inProgress")
        st = promote(session_from_env(), a.version_code, a.from_track, a.track, a.status, a.fraction)
        print(f"versionCode {a.version_code} promoted {a.from_track} -> {a.track} ({st})")
        return 0
    except PlayError as e:
        print(f"::error::{e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
