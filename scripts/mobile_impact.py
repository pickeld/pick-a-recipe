#!/usr/bin/env python3
"""Check that a pull request accounts for its effect on the native apps.

Used by .github/workflows/mobile-impact.yml on the PR's merge commit:

    mobile_impact.py --base HEAD^1 --head HEAD --labels-file labels.json

Two independent rules, both read from Git objects, never the working tree:

  - An app-facing change must touch both NATIVE_DIRS or carry one of
    APPROVED_LABELS. App-facing means a TRIGGER_DIRS or TRIGGER_FILES path
    (EXEMPT paths excepted), or a hunk in ui/app.py inside an
    /api/mobile, /api/app or /auth/app-session route or an app-facing helper.
  - contracts/bridge-contract.json follows the api_level policy in AGENTS.md
    ("Compatibility"). A content change at a level that has shipped
    (<= SHIPPED_API_LEVEL) needs exactly +1; the level never decreases or
    jumps by more than one. No label bypasses this rule.

The ui/app.py matcher classifies every top-level statement by the URL rules
registered anywhere inside it (route decorators on any object, .route(...)
and .add_url_rule(...) calls) and by APP_FACING_HELPERS names. A rule that is
not a string literal, or source that does not parse, fails the check.

The workflow runs the base branch's copy of this script, so a PR cannot relax
the gate (or SHIPPED_API_LEVEL) for itself.
"""

import argparse
import ast
import html
import json
import os
import re
import subprocess
import sys
from collections.abc import Collection, Sequence
from dataclasses import dataclass
from pathlib import Path

ANDROID_DIR = "mobile/android"
NATIVE_DIRS = ("mobile/ios", ANDROID_DIR)
# Level 3 shipped with #280: every Release APK and Release Play build since
# 2026-12-03 23:06 UTC speaks it.
SHIPPED_API_LEVEL = 3
APPROVED_LABELS = ("mobile-impact:none", "mobile-impact:server-only")

APP_PY = "ui/app.py"
CONTRACT = "contracts/bridge-contract.json"
EXEMPT = frozenset({"contracts/parity.yaml", "contracts/generated/path-config.json"})
TRIGGER_DIRS = ("contracts", "ui/frontend/src/lib/native")
TRIGGER_FILES = frozenset({
    "ui/app_contract.py",
    "ui/frontend/src/lib/platform.ts",
    "ui/mobile_auth.py",
    "ui/push.py",
    "ui/app_login_codes.py",
})
APP_ROUTE = re.compile(r"/api/(mobile|app)(/|$)|/auth/app-session(/|$)")
# Top-level functions and constants in ui/app.py that only the apps use.
APP_FACING_HELPERS = frozenset({
    "_bearer_identity",
    "_bearer_identity_safe",
    "_is_allowed_deep_link",
    "_mobile_deep_link_schemes",
    "_mobile_idp_error",
    "_mobile_oidc_callback",
    "_token_response",
    "_posted_refresh_token",
    "_OAUTH_ERROR_CODES",
    "_INVALID_REFRESH",
    "_app_redirect",
    "_s256_challenge",
    "_PKCE_CHALLENGE",
    "_PKCE_VERIFIER",
    "_SignInQueryFilter",
})
ROUTE_METHODS = frozenset({"route", "get", "post", "put", "patch", "delete"})
REGISTER_CALLS = frozenset({"route", "add_url_rule"})
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")
_HUNK = re.compile(rb"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@", re.M)


class AnalysisError(ValueError):
    """A change the gate cannot classify; it fails the check."""


@dataclass(frozen=True)
class AppSpan:
    start: int
    end: int
    name: str


@dataclass(frozen=True)
class Evidence:
    paths: tuple[str, ...]
    app_hits: tuple[str, ...]
    bridge_errors: tuple[str, ...]
    errors: tuple[str, ...]


@dataclass(frozen=True)
class ImpactResult:
    files: tuple[str, ...]
    app_hits: tuple[str, ...]
    native_dirs: tuple[str, ...]
    label: str | None
    errors: tuple[str, ...]

    @property
    def passed(self) -> bool:
        return not self.errors


def _git(repo: Path, *args: str) -> bytes:
    result = subprocess.run(["git", "-C", str(repo), *args], capture_output=True)
    if result.returncode:
        message = result.stderr.decode(errors="replace").strip()
        raise AnalysisError(f"git {args[0]} failed: {message}")
    return result.stdout


def _blob(repo: Path, commit: str, path: str) -> bytes | None:
    result = subprocess.run(
        ["git", "-C", str(repo), "cat-file", "blob", f"{commit}:{path}"],
        capture_output=True,
    )
    return None if result.returncode else result.stdout


def _rule(call: ast.Call, side: str) -> str:
    rule = call.args[0] if call.args else next(
        (kw.value for kw in call.keywords if kw.arg == "rule"), None)
    if isinstance(rule, ast.Constant) and isinstance(rule.value, str):
        return rule.value
    raise AnalysisError(
        f"{side} {APP_PY} line {call.lineno}: .{call.func.attr}(...) needs a string "
        "literal rule so the mobile-impact check can classify it")


def _rules(stmt: ast.stmt, side: str) -> list[str]:
    """Every URL rule registered anywhere inside one top-level statement."""
    rules, decorators = [], set()
    for node in ast.walk(stmt):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            for d in node.decorator_list:
                if (isinstance(d, ast.Call) and isinstance(d.func, ast.Attribute)
                        and d.func.attr in ROUTE_METHODS):
                    decorators.add(id(d))
                    rules.append(_rule(d, side))
    for node in ast.walk(stmt):
        if (isinstance(node, ast.Call) and id(node) not in decorators
                and isinstance(node.func, ast.Attribute) and node.func.attr in REGISTER_CALLS):
            rules.append(_rule(node, side))
    return rules


def _names(stmt: ast.stmt) -> list[str]:
    if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
        return [stmt.name]
    targets = stmt.targets if isinstance(stmt, ast.Assign) else (
        [stmt.target] if isinstance(stmt, ast.AnnAssign) else [])
    return [t.id for t in targets if isinstance(t, ast.Name)]


def app_spans(source: bytes, side: str) -> tuple[AppSpan, ...]:
    """Return the app-facing top-level statements in ui/app.py source."""
    try:
        tree = ast.parse(source, filename=APP_PY)
    except (SyntaxError, ValueError) as exc:
        line = getattr(exc, "lineno", None)
        raise AnalysisError(
            f"{side} {APP_PY} is not valid Python (line {line}): {exc}; "
            "fix it so the mobile-impact check can classify the change") from exc
    spans = []
    for node in tree.body:
        start = min([node.lineno, *(d.lineno for d in getattr(node, "decorator_list", ()))])
        names = [rule for rule in _rules(node, side) if APP_ROUTE.match(rule)]
        names += [name for name in _names(node)
                  if name.lower().startswith("_mobile") or name in APP_FACING_HELPERS]
        spans += [AppSpan(start, node.end_lineno, name) for name in names]
    return tuple(spans)


def app_hits(before: bytes | None, after: bytes | None, patch: bytes) -> tuple[str, ...]:
    """Return the app-facing routes and helpers a ui/app.py diff touches."""
    if before == after:
        return ()
    hunks = _HUNK.findall(patch)
    if not hunks:
        raise AnalysisError(f"{APP_PY} changed but its diff has no text hunks to classify")
    sides = (
        app_spans(before, "base") if before is not None else (),
        app_spans(after, "head") if after is not None else (),
    )
    hits = []
    for old_start, old_count, new_start, new_count in hunks:
        for spans, start, count in ((sides[0], old_start, old_count),
                                    (sides[1], new_start, new_count)):
            first, length = int(start), int(count or 1)
            last = first + length - 1
            hits += [s.name for s in spans if length and s.start <= last and first <= s.end]
    return tuple(dict.fromkeys(hits))


def parse_contract(raw: bytes, side: str) -> tuple[int, str]:
    """Return the api_level and the canonical contract without it."""
    try:
        data = json.loads(raw)
    except ValueError as exc:
        raise AnalysisError(f"{side} {CONTRACT} is not valid JSON: {exc}") from exc
    if not isinstance(data, dict):
        raise AnalysisError(f"{side} {CONTRACT} must be a JSON object")
    level = data.get("api_level")
    if type(level) is not int or level < 1:
        raise AnalysisError(f"{side} {CONTRACT}: api_level must be a positive integer, got {level!r}")
    for key in ("components", "events"):
        if not isinstance(data.get(key), dict):
            raise AnalysisError(f"{side} {CONTRACT}: {key} must be an object")
    rest = {key: value for key, value in data.items() if key != "api_level"}
    return level, json.dumps(rest, sort_keys=True, separators=(",", ":"))


def bridge_errors(before: bytes | None, after: bytes | None, *,
                  shipped_api_level: int) -> tuple[str, ...]:
    """Return violations of the bridge api_level policy."""
    if after is None:
        return (f"{CONTRACT} is missing; the bridge contract cannot be deleted",)
    try:
        new_level, new_body = parse_contract(after, "head")
        if before is None or before == after:
            return ()
        old_level, old_body = parse_contract(before, "base")
    except AnalysisError as exc:
        return (str(exc),)
    if new_level < old_level:
        return (f"{CONTRACT}: api_level went down from {old_level} to {new_level}",)
    if new_level > old_level + 1:
        return (f"{CONTRACT}: api_level jumped from {old_level} to {new_level}; "
                "advance it by one per PR",)
    if new_level == old_level and new_body != old_body and old_level <= shipped_api_level:
        return (f"{CONTRACT} changed, but api_level {old_level} has shipped "
                f"(SHIPPED_API_LEVEL = {shipped_api_level}); set api_level to {old_level + 1}",)
    return ()


def collect(repo: Path, base: str, head: str) -> Evidence:
    """Read the changed paths, ui/app.py hits and bridge errors between two commits."""
    base, head = (_git(repo, "rev-parse", "--verify", "--end-of-options", f"{rev}^{{commit}}")
                  .decode().strip() for rev in (base, head))
    fields = _git(repo, "diff", "--name-status", "-z", "--no-renames", base, head).split(b"\0")
    if fields and fields[-1] == b"":
        fields.pop()
    statuses = fields[0::2]
    if len(fields) % 2 or any(status not in (b"A", b"D", b"M", b"T") for status in statuses):
        raise AnalysisError("git diff --name-status returned entries the check cannot classify")
    paths = tuple(sorted({path.decode(errors="surrogateescape") for path in fields[1::2]}))
    hits, errors = (), ()
    if APP_PY in paths:
        patch = _git(repo, "diff", "-U0", "--inter-hunk-context=0", "--no-renames",
                     "--no-color", "--no-ext-diff", "--no-textconv", base, head, "--", APP_PY)
        try:
            hits = app_hits(_blob(repo, base, APP_PY), _blob(repo, head, APP_PY), patch)
        except AnalysisError as exc:
            errors = (str(exc),)
    bridge = bridge_errors(_blob(repo, base, CONTRACT), _blob(repo, head, CONTRACT),
                           shipped_api_level=SHIPPED_API_LEVEL)
    return Evidence(paths, hits, bridge, errors)


def _is_trigger(path: str) -> bool:
    return path not in EXEMPT and (
        path in TRIGGER_FILES or any(path.startswith(d + "/") for d in TRIGGER_DIRS))


def evaluate(evidence: Evidence, labels: Collection[str]) -> ImpactResult:
    """Apply the native-coverage rule and collect every error."""
    files = tuple(p for p in evidence.paths if _is_trigger(p))
    native = tuple(d for d in NATIVE_DIRS if any(p.startswith(d + "/") for p in evidence.paths))
    errors = [*evidence.bridge_errors, *evidence.errors]
    label = None
    if (files or evidence.app_hits) and len(native) < len(NATIVE_DIRS):
        label = next((name for name in APPROVED_LABELS if name in labels), None)
        if label is None:
            missing = ", ".join(f"{d}/" for d in NATIVE_DIRS if d not in native)
            errors.append(f"app-facing change without changes in {missing}; update both apps "
                          f"or add the label {' or '.join(APPROVED_LABELS)} and explain the "
                          "impact on both apps in the PR")
    return ImpactResult(files, evidence.app_hits, native, label, tuple(errors))


def read_labels(path: Path | None) -> frozenset[str]:
    """Read label names from `gh api --paginate --slurp` output."""
    if path is None:
        return frozenset()
    pages = json.loads(path.read_text(encoding="utf-8"))
    if not (isinstance(pages, list) and all(isinstance(page, list) for page in pages)
            and all(isinstance(label, dict) and isinstance(label.get("name"), str)
                    for page in pages for label in page)):
        raise AnalysisError(f"{path}: expected label pages from gh api --paginate --slurp")
    return frozenset(label["name"] for page in pages for label in page)


def _plain(text: str) -> str:
    """Escape control characters, so a path cannot start a workflow command line."""
    return _CONTROL.sub(lambda m: f"\\x{ord(m.group()):02x}", text)


def _md(text: str) -> str:
    return re.sub(r"([\\`*_\[\]|~#])", r"\\\1", html.escape(_plain(text), quote=False))


def render_summary(result: ImpactResult) -> str:
    """Render the result as Markdown for $GITHUB_STEP_SUMMARY."""
    lines = [f"## Mobile impact: {'passed' if result.passed else 'failed'}", ""]
    if result.label:
        lines += [f"Label used: {_md(result.label)}", ""]
    native = ", ".join(_md(f"{d}/") for d in result.native_dirs) or "none"
    lines += [f"Native directories touched: {native}", ""]
    for title, items in (("App-facing files", result.files),
                         (f"App-facing routes and helpers in {APP_PY}", result.app_hits),
                         ("Errors", result.errors)):
        if items:
            lines += [f"### {_md(title)}", "", *(f"- {_md(item)}" for item in items), ""]
    if not (result.files or result.app_hits):
        lines += ["No app-facing changes.", ""]
    return "\n".join(lines)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--base", required=True, help="base commit, e.g. HEAD^1")
    parser.add_argument("--head", required=True, help="head commit, e.g. HEAD")
    parser.add_argument("--labels-file", type=Path,
                        help="PR labels from gh api --paginate --slurp; omit for none")
    args = parser.parse_args(argv)
    try:
        labels = read_labels(args.labels_file)
        evidence = collect(Path.cwd(), args.base, args.head)
    except (AnalysisError, OSError, ValueError) as exc:
        print(f"mobile_impact: {_plain(str(exc))}", file=sys.stderr)
        return 1
    result = evaluate(evidence, labels)
    summary = render_summary(result)
    print(summary)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as out:
            out.write(summary + "\n")
    for error in result.errors:
        print(f"mobile_impact: {_plain(error)}", file=sys.stderr)
    return 0 if result.passed else 1


if __name__ == "__main__":
    sys.exit(main())
