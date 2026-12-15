"""The native-app contract: contracts/parity.yaml must cover every App.tsx route.

The scanners below read App.tsx and the locale files as text. They accept the
declaration style those files use today and raise on anything else, so a change
in style fails here instead of slipping past the coverage check.
"""

import json
import os
import re
import sys
import tempfile
import unittest
from pathlib import Path

import yaml

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "ui"))

from app_contract import (  # noqa: E402
    APP_COMPAT_JSON,
    BRIDGE_JSON,
    PARITY_YAML,
    assert_since_within_api_level,
    load_bridge_json,
    load_parity_yaml,
    validate_bridge_contract,
    validate_parity,
)

SRC_DIR = Path(ROOT, "ui", "frontend", "src")
APP_TSX = os.path.join(SRC_DIR, "App.tsx")
LOCALES = {
    "en.ts": os.path.join(SRC_DIR, "locales", "en.ts"),
    "he.ts": os.path.join(SRC_DIR, "locales", "he.ts"),
}

QUOTES = "'\"`"
ATTR_NAME = re.compile(r"[A-Za-z_][\w-]*")
JS_IDENT = re.compile(r"[A-Za-z_$][\w$]*")
PL_SPREAD = re.compile(r"\.\.\.pl\(")

SOURCE_SUFFIXES = {".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx", ".mts", ".cts"}
# Tests mount their own routers (MemoryRouter, Routes, Route) and never ship.
TEST_FILE = re.compile(r"\.(?:test|spec)\.")
ROUTE_TAG = re.compile(r"<Route(?![\w.])")
ROUTE_TOKEN = re.compile(r"<(/)?(Routes?)(?![\w.])")
CLOSE_TAG_END = re.compile(r"\s*>")
ROUTER_PACKAGE = r"""(['"`])react-router(?:-dom)?(?:/[^'"`\n]*)?\1"""
ROUTER_APIS = ("useRoutes", "createBrowserRouter", "createHashRouter", "createMemoryRouter",
               "createRoutesFromElements", "RouterProvider")
# Matched on code with comments and strings blanked.
FORBIDDEN_CODE = (
    (re.compile(r"(?<![\w$])(?:" + "|".join(ROUTER_APIS) + r")(?![\w$])"),
     "declares routes the parity scanner cannot read; use <Route> in App.tsx"),
    (re.compile(r"(?<![\w$])Route\s+as\s+[\w$]"),
     "renames Route, which hides routes from the parity scanner"),
)
# Matched on code with comments blanked; the module name is a string.
FORBIDDEN_IMPORTS = (
    re.compile(r"(?<![\w$])(?:import|export)\s*\*\s*as\s+[\w$]+\s*from\s*" + ROUTER_PACKAGE),
    re.compile(r"(?<![\w$])export\s*\*\s*from\s*" + ROUTER_PACKAGE),
    re.compile(r"(?<![\w$])(?:import|require)\s*\(\s*" + ROUTER_PACKAGE + r"\s*\)"),
)


def _read(path):
    with open(path, encoding="utf-8") as fh:
        return fh.read()


def _line_no(source, offset):
    return source.count("\n", 0, offset) + 1


def _where(source, offset):
    line = _line_no(source, offset)
    text = source.splitlines()[line - 1].strip() if source else ""
    return f"line {line}: {text}"


def _skip_string(source, i):
    """Return the index just past the string literal that starts at i."""
    quote = source[i]
    j = i + 1
    while j < len(source):
        ch = source[j]
        if ch == "\\":
            j += 2
            continue
        if ch == quote:
            return j + 1
        if ch == "\n" and quote != "`":
            raise ValueError(f"Unterminated string at {_where(source, i)}")
        j += 1
    raise ValueError(f"Unterminated string at {_where(source, i)}")


def _reject_text_route(source, start, end, expression, in_app):
    """Refuse a <Route> hidden in a comment that JSX would render as text.

    Inside JSX children only `{/* ... */}` is a comment. `// <Route .../>` and
    `/* <Route .../> */` are text nodes, so React Router still registers the
    route while a naive scanner would skip it.
    """
    if expression or not ROUTE_TAG.search(source, start, end):
        return
    if in_app:
        raise ValueError(
            "A <Route> inside // or /* */ is still live in JSX; delete it or use "
            f"{{/* ... */}} at {_where(source, start)}"
        )
    raise ValueError(
        "A comment mentions <Route, which JSX may render as a live route; "
        f"write Route without < at {_where(source, start)}"
    )


def _mask(source, strings=False, tolerant=False, in_app=True):
    """Blank out comments (and string contents if asked), keeping offsets and newlines.

    tolerant treats an unterminated quote or /* as text, such as an apostrophe
    in JSX text or a quote or /* in a regex literal. Regex literals are not
    parsed otherwise: a /* in one followed later by */ in a real comment blanks
    the code between them, so a router API there goes unseen.
    """
    out = list(source)

    def blank(start, end):
        for k in range(start, end):
            if out[k] != "\n":
                out[k] = " "

    i = 0
    while i < len(source):
        ch = source[i]
        if ch in QUOTES:
            try:
                end = _skip_string(source, i)
            except ValueError:
                if not tolerant:
                    raise
                i += 1
                continue
            if strings:
                blank(i + 1, end - 1)
            i = end
        elif source.startswith("//", i):
            end = source.find("\n", i)
            end = len(source) if end == -1 else end
            _reject_text_route(source, i, end, expression=False, in_app=in_app)
            blank(i, end)
            i = end
        elif source.startswith("/*", i):
            end = source.find("*/", i + 2)
            if end == -1:
                if not tolerant:
                    raise ValueError(f"Unterminated comment at {_where(source, i)}")
                i += 1
                continue
            before = source[:i].rstrip()
            after = source[end + 2:].lstrip()
            _reject_text_route(
                source, i, end + 2,
                expression=before.endswith("{") and after.startswith("}"),
                in_app=in_app,
            )
            blank(i, end + 2)
            i = end + 2
        else:
            i += 1
    return "".join(out)


def _match_close(code, i, open_ch, close_ch):
    """Return the index of the bracket that closes the one at i."""
    depth = 0
    j = i
    while j < len(code):
        ch = code[j]
        if ch in QUOTES:
            j = _skip_string(code, j)
            continue
        if ch == open_ch:
            depth += 1
        elif ch == close_ch:
            depth -= 1
            if depth == 0:
                return j
        j += 1
    raise ValueError(f"Unbalanced {open_ch!r} at {_where(code, i)}")


def _read_tag(code, start):
    """Read a JSX opening tag from just after its name. Returns (body, body_end)."""
    depth = 0
    i = start
    while i < len(code):
        ch = code[i]
        if ch in QUOTES:
            i = _skip_string(code, i)
            continue
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth < 0:
                raise ValueError(f"Unbalanced '}}' in tag at {_where(code, i)}")
        elif ch == ">" and depth == 0:
            end = i - 1 if code[i - 1] == "/" else i
            return code[start:end], end
        i += 1
    raise ValueError(f"Unterminated <Route> tag at {_where(code, start)}")


def _parse_attrs(code, start, end):
    """Return {name: (kind, value, offset)} for the attributes in code[start:end]."""
    attrs = {}
    i = start
    while i < end:
        ch = code[i]
        if ch.isspace():
            i += 1
            continue
        if ch == "{":
            close = _match_close(code, i, "{", "}")
            if code[i + 1:close].strip().startswith("..."):
                raise ValueError(f"Spread props on <Route> are not supported at {_where(code, i)}")
            raise ValueError(f"Unexpected expression in <Route> at {_where(code, i)}")
        m = ATTR_NAME.match(code, i, end)
        if not m:
            raise ValueError(f"Cannot parse <Route> attributes at {_where(code, i)}")
        name, offset = m.group(), i
        i = m.end()
        while i < end and code[i].isspace():
            i += 1
        if i < end and code[i] == "=":
            i += 1
            while i < end and code[i].isspace():
                i += 1
            if i < end and code[i] in "'\"":
                close = _skip_string(code, i)
                attrs[name] = ("string", code[i + 1:close - 1], offset)
                i = close
            elif i < end and code[i] == "{":
                close = _match_close(code, i, "{", "}")
                attrs[name] = ("expression", code[i + 1:close], offset)
                i = close + 1
            else:
                raise ValueError(f"Cannot parse <Route> attribute {name!r} at {_where(code, offset)}")
        else:
            attrs[name] = ("flag", None, offset)
    return attrs


def _strip_slash(path):
    """A path without its trailing slashes, which React Router ignores; "/" stays "/"."""
    return path.rstrip("/") or "/"


def _join(parent, path):
    """React Router's full path for a child path under its nearest ancestor path."""
    if path.startswith("/"):
        return _strip_slash(path)
    return _strip_slash(f"{(parent or '').rstrip('/')}/{path}")


def _route_path(source, attrs, parent):
    """The full path one <Route> declares, or None for a layout or catch-all route."""
    if "index" in attrs:
        if "path" in attrs:
            raise ValueError(f"An index route takes no path at {_where(source, attrs['path'][2])}")
        return parent or "/"
    if "path" not in attrs:
        return None
    kind, path, offset = attrs["path"]
    if kind != "string":
        raise ValueError(f"path={{...}} expressions are not supported at {_where(source, offset)}")
    if path == "*":
        # Only the top-level catch-all, which redirects. Under a parent it would
        # render a page for /parent/anything, and no rule pattern can match that.
        if parent not in (None, "/"):
            raise ValueError(f"A nested path=\"*\" under {parent!r} is not supported; "
                             f"no parity rule can cover it at {_where(source, offset)}")
        return None
    path = _strip_slash(path) if path.startswith("/") else path
    if path.startswith("/") and parent and parent != "/" and path != parent and not path.startswith(parent + "/"):
        raise ValueError(f"Absolute route path {path!r} is not under its parent {parent!r} at {_where(source, offset)}")
    return _join(parent, path)


def extract_route_patterns(source: str) -> list[tuple[str, int]]:
    """(full path, 1-based line) for each page route, in source order, first declaration wins.

    Accepted route shapes, all as <Route> elements with string attributes:
      - an absolute path="/a/:id";
      - a relative path="edit" nested in a parent <Route>, joined with the
        nearest ancestor path ("/a/:id/edit"; "/edit" at the top level);
      - an index route, which is its parent's path ("/" at the top level);
      - pathless layout routes (element only), and path="*" at the top level
        (no ancestor path, or "/"), which add no path. A nested path="*" raises:
        it would render a page for any URL under its parent, and no parity
        rule can match that.
    A trailing slash is dropped ("tasks/" under "/x" is "/x/tasks").
    A path may appear in several <Routes> blocks, as the background-location
    modal pattern needs, but only once within a block; an index route may
    repeat its nearest ancestor's path, but only one index route per path in
    a block. The first <Routes> block is the main one: every path in a later
    block (the modal block) must also be in it, so a direct load renders a
    page instead of the catch-all redirect. Routes or <Routes> inside
    an attribute (element={...}) and <Routes> nested in <Routes> raise.
    """
    code = _mask(source)
    search = _mask(source, strings=True)
    patterns = {}
    seen = set()
    indexes = set()  # paths an index route already took in this block
    main = None  # the first <Routes> block's paths, once it has closed
    stack = []  # each open <Route>'s full path, or its nearest ancestor's for a layout
    in_routes = False
    found_tag = False
    i = 0
    while m := ROUTE_TOKEN.search(search, i):
        closing, name = m.groups()
        if closing:
            end = CLOSE_TAG_END.match(search, m.end())
            if not end:
                raise ValueError(f"Cannot parse </{name}> at {_where(source, m.start())}")
            if name == "Routes":
                if not in_routes or stack:
                    raise ValueError(f"Unbalanced </Routes> at {_where(source, m.start())}")
                if main is None:
                    main = seen
                in_routes, seen, indexes = False, set(), set()
            elif not stack:
                raise ValueError(f"Unbalanced </Route> at {_where(source, m.start())}")
            else:
                stack.pop()
            i = end.end()
            continue
        start = m.end()
        _, body_end = _read_tag(code, start)
        if ROUTE_TOKEN.search(search, start, body_end):
            raise ValueError(f"Routes inside an attribute are not supported at {_where(source, m.start())}")
        self_closing = code[body_end] == "/"
        i = body_end + (2 if self_closing else 1)
        if name == "Routes":
            if in_routes or stack:
                raise ValueError(f"Nested <Routes> are not supported at {_where(source, m.start())}")
            in_routes, seen, indexes = not self_closing, set(), set()
            continue
        found_tag = True
        attrs = _parse_attrs(code, start, body_end)
        parent = stack[-1] if stack else None
        path = _route_path(source, attrs, parent)
        if "index" in attrs and not self_closing:
            raise ValueError(f"Index routes cannot have children at {_where(source, m.start())}")
        if path is not None:
            repeats_parent = "index" in attrs and parent is not None
            if path in seen and not repeats_parent:
                raise ValueError(f"Duplicate route path {path!r} in one <Routes> at {_where(source, m.start())}")
            if "index" in attrs:
                if path in indexes:
                    raise ValueError(f"Two index routes for {path!r} in one <Routes> at {_where(source, m.start())}")
                indexes.add(path)
            if in_routes and main is not None and path not in main:
                raise ValueError(f"{path!r} is only in a later <Routes> block; declare it in the first too, "
                                 f"or a direct load redirects at {_where(source, m.start())}")
            seen.add(path)
            patterns.setdefault(path, _line_no(source, m.start()))
        if not self_closing:
            stack.append(path or parent)
    if stack or in_routes:
        raise ValueError("Unclosed <Route> or <Routes> element")
    if not found_tag:
        raise ValueError("No <Route> elements found; update the scanner if routes moved")
    return list(patterns.items())


def _router_problems(source, is_app):
    """Each (offset, message) for a routing form the App.tsx scanner would miss."""
    code = _mask(source, tolerant=True, in_app=is_app)
    search = _mask(source, strings=True, tolerant=True, in_app=is_app)
    problems = []
    if not is_app:
        problems += [(m.start(), "<Route> outside App.tsx; declare routes in App.tsx")
                     for m in ROUTE_TAG.finditer(search)]
    for pattern, message in FORBIDDEN_CODE:
        problems += [(m.start(), f"{m.group()!r} {message}") for m in pattern.finditer(search)]
    for pattern in FORBIDDEN_IMPORTS:
        problems += [(m.start(), "namespace or dynamic React Router imports hide routes "
                      "from the parity scanner; import names instead")
                     for m in pattern.finditer(code) if search[m.start()] != " "]
    return sorted(problems)


def assert_routes_only_in_app(src_dir: Path) -> None:
    """Fail on routes declared anywhere the App.tsx scanner cannot see."""
    app = src_dir / "App.tsx"
    problems = []
    for path in sorted(src_dir.rglob("*")):
        if path.suffix not in SOURCE_SUFFIXES or TEST_FILE.search(path.name) or not path.is_file():
            continue
        name = f"{src_dir.name}/{path.relative_to(src_dir).as_posix()}"
        try:
            source = path.read_text(encoding="utf-8")
        except UnicodeDecodeError as exc:
            problems.append(f"{name}: not UTF-8 ({exc.reason} at byte {exc.start})")
            continue
        try:
            found = _router_problems(source, path == app)
        except ValueError as exc:
            problems.append(f"{name}: {exc}")
            continue
        problems += [f"{name}:{_line_no(source, offset)}: {message}" for offset, message in found]
    if problems:
        raise AssertionError("Routes the parity check cannot see:\n- " + "\n- ".join(problems))


def extract_locale_keys(source):
    """Dotted keys with string values in the exported locale object; pl() spreads skipped."""
    code = _mask(source)
    export = re.search(r"^\s*export default (\w+)\s*$", code, re.M)
    if not export:
        raise ValueError("No `export default <name>` found in the locale file")
    decl = re.search(rf"^\s*const {export.group(1)}\s*=\s*\{{", code, re.M)
    if not decl:
        raise ValueError(f"No `const {export.group(1)} = {{` found in the locale file")

    keys = set()
    path = []
    i = decl.end()
    while True:
        while i < len(code) and (code[i].isspace() or code[i] == ","):
            i += 1
        if i >= len(code):
            raise ValueError("Locale object is not closed")
        ch = code[i]
        if ch == "}":
            if not path:
                return keys
            path.pop()
            i += 1
            continue
        if code.startswith("...", i):
            spread = PL_SPREAD.match(code, i)
            if not spread:
                raise ValueError(f"Unsupported spread in locale file at {_where(source, i)}")
            i = _match_close(code, spread.end() - 1, "(", ")") + 1
            continue
        if ch in "'\"":
            close = _skip_string(code, i)
            key = code[i + 1:close - 1]
            i = close
        else:
            ident = JS_IDENT.match(code, i)
            if not ident:
                raise ValueError(f"Cannot parse locale key at {_where(source, i)}")
            key = ident.group()
            i = ident.end()
        while i < len(code) and code[i].isspace():
            i += 1
        if i >= len(code) or code[i] != ":":
            raise ValueError(f"Expected ':' after locale key {key!r} at {_where(source, i)}")
        i += 1
        while i < len(code) and code[i].isspace():
            i += 1
        if i < len(code) and code[i] == "{":
            path.append(key)
            i += 1
        elif i < len(code) and code[i] in QUOTES:
            keys.add(".".join(path + [key]))
            i = _skip_string(code, i)
        else:
            raise ValueError(f"Unsupported value for locale key {key!r} at {_where(source, i)}")


def assert_route_coverage(source, rules):
    routes = dict(extract_route_patterns(source))
    patterns = {rule["pattern"] for rule in rules}
    problems = []
    missing = sorted(set(routes) - patterns)
    stale = sorted(patterns - set(routes))
    if missing:
        problems.append("Missing parity rules for App.tsx routes: "
                        + ", ".join(f"{p} (App.tsx:{routes[p]})" for p in missing)
                        + "; edit contracts/parity.yaml")
    if stale:
        problems.append("Stale parity rules not in App.tsx: " + ", ".join(stale))
    if problems:
        raise AssertionError("\n".join(problems))


def assert_title_keys(rules, locale_keys):
    problems = []
    for name, keys in sorted(locale_keys.items()):
        absent = sorted(
            {rule["title_key"] for rule in rules if rule.get("title_key")} - keys
        )
        if absent:
            problems.append(f"title_key missing from {name}: " + ", ".join(absent))
    if problems:
        raise AssertionError("\n".join(problems))


def _live_locale_keys():
    return {name: extract_locale_keys(_read(path)) for name, path in LOCALES.items()}


def _is_int(value):
    return type(value) is int


class LiveContractTests(unittest.TestCase):
    def setUp(self):
        self.app_source = _read(APP_TSX)
        self.parity = load_parity_yaml(_read(PARITY_YAML))

    def test_parity_yaml_is_valid(self):
        self.assertEqual(validate_parity(self.parity), [])

    def test_every_route_has_a_rule_and_every_rule_a_route(self):
        assert_route_coverage(self.app_source, self.parity["rules"])

    def test_routes_are_declared_only_in_app_tsx(self):
        assert_routes_only_in_app(SRC_DIR)

    def test_title_keys_exist_in_english_and_hebrew(self):
        assert_title_keys(self.parity["rules"], _live_locale_keys())

    def test_bridge_contract_is_valid(self):
        validate_bridge_contract(load_bridge_json(_read(BRIDGE_JSON)))

    def test_no_rule_needs_a_bridge_level_that_does_not_exist(self):
        bridge = load_bridge_json(_read(BRIDGE_JSON))
        assert_since_within_api_level(self.parity["rules"], bridge["api_level"])

    def test_app_compat_fits_the_bridge(self):
        """The handshake's oldest bridge level and build floors, as /api/app/handshake serves them."""
        compat = load_bridge_json(_read(APP_COMPAT_JSON))
        level = load_bridge_json(_read(BRIDGE_JSON))["api_level"]
        self.assertEqual(sorted(compat), ["bridge_api_min", "min_app_build"])
        self.assertTrue(_is_int(compat["bridge_api_min"]) and _is_int(level))
        self.assertTrue(1 <= compat["bridge_api_min"] <= level)
        builds = compat["min_app_build"]
        self.assertEqual(sorted(builds), ["android", "ios"])
        for platform, build in builds.items():
            self.assertTrue(_is_int(build) and build >= 0, f"{platform}: {build!r}")

    def test_special_policies(self):
        rules = {rule["pattern"]: rule for rule in self.parity["rules"]}
        self.assertEqual(rules["/login"]["presentation"], "native_auth")
        self.assertEqual(rules["/setup"]["presentation"], "external")
        self.assertEqual(rules["/s/:token"]["presentation"], "push")
        self.assertIs(rules["/s/:token"].get("read_only"), True)

    def test_scanner_sees_the_routes_app_tsx_declares(self):
        patterns = [path for path, _ in extract_route_patterns(self.app_source)]
        self.assertIn("/library/:recipeId/cook", patterns)
        self.assertNotIn("*", patterns)
        # A floor, not an exact count, so adding a route with its rule stays green.
        self.assertGreaterEqual(len(patterns), 14)


class RouteCoverageTests(unittest.TestCase):
    def setUp(self):
        self.app_source = _read(APP_TSX)
        self.rules = load_parity_yaml(_read(PARITY_YAML))["rules"]

    def test_new_route_without_a_rule_fails(self):
        # The first (main) block: a path only in the modal block is rejected on its own.
        opening = re.search(r"<Routes(?:\s[^>]*)?>", self.app_source)
        self.assertIsNotNone(opening, "App.tsx has no <Routes> element")
        source = (
            self.app_source[: opening.end()]
            + '\n<Route path="/foo" element={<X />} />'
            + self.app_source[opening.end():]
        )
        line = _line_no(source, opening.end()) + 1
        with self.assertRaisesRegex(
            AssertionError,
            rf"Missing parity rules for App\.tsx routes: /foo \(App\.tsx:{line}\); edit contracts/parity\.yaml$",
        ):
            assert_route_coverage(source, self.rules)

    def test_rule_without_a_route_fails(self):
        rules = self.rules + [{"pattern": "/gone"}]
        with self.assertRaisesRegex(AssertionError, r"Stale parity rules not in App\.tsx: /gone$"):
            assert_route_coverage(self.app_source, rules)

    def test_missing_and_stale_are_reported_separately_and_sorted(self):
        source = '<Routes>\n<Route path="/b" element={<B />} />\n\n<Route path="/a" element={<A />} />\n</Routes>'
        rules = [{"pattern": "/z"}, {"pattern": "/y"}]
        with self.assertRaises(AssertionError) as ctx:
            assert_route_coverage(source, rules)
        self.assertEqual(
            str(ctx.exception),
            "Missing parity rules for App.tsx routes: /a (App.tsx:4), /b (App.tsx:2); "
            "edit contracts/parity.yaml\n"
            "Stale parity rules not in App.tsx: /y, /z",
        )


class RouteScannerTests(unittest.TestCase):
    def test_expression_comments_hide_routes(self):
        source = """
          <Routes>
            {/* <Route path="/old" element={<Old />} /> */}
            { /* <Route path="/older" element={<Older />} /> */ }
            <Route path="/live" element={<Away to="https://example.com/x" />} />
          </Routes>
        """
        self.assertEqual(extract_route_patterns(source), [("/live", 5)])

    def test_text_comments_around_routes_raise(self):
        # In JSX children these are text, so the route below them is still live.
        for hidden in (
            '// <Route path="/older" element={<Older />} />',
            '/* <Route path="/oldest" element={<Oldest />} /> */',
        ):
            with self.subTest(hidden):
                source = f'<Routes>\n  {hidden}\n  <Route path="/live" element={{<L />}} />\n</Routes>'
                with self.assertRaisesRegex(ValueError, r"still live in JSX.*line 2"):
                    extract_route_patterns(source)

    def test_reordered_multiline_route_with_nested_jsx(self):
        source = """
          <Routes>
            <Route
              element={
                <Suspense fallback={<div className="x">{'>'}</div>}>
                  <Page onDone={() => go('/elsewhere')} />
                </Suspense>
              }
              path='/nested/:id'
            />
          </Routes>
        """
        self.assertEqual(extract_route_patterns(source), [("/nested/:id", 3)])

    def test_layout_and_catch_all_routes_are_skipped(self):
        source = """
          <Route element={<Shell />}>
            <Route path="/inside" element={<Inside />} />
          </Route>
          <Route path="*" element={<Navigate to="/" replace />} />
        """
        self.assertEqual(extract_route_patterns(source), [("/inside", 3)])

    def test_nested_relative_and_index_routes_join_their_parent(self):
        source = """
          <Routes>
            <Route index element={<Home />} />
            <Route path="jobs/:id" element={<Job />} />
            <Route path="/library/:recipeId" element={<Layout />}>
              <Route index element={<Recipe />} />
              <Route element={<Shell />}>
                <Route path="edit" element={<Edit />} />
                <Route path="/library/:recipeId/plan" element={<Plan />} />
              </Route>
            </Route>
            <Route path="/" element={<Root />}>
              <Route path="tasks/" element={<Tasks />} />
            </Route>
          </Routes>
        """
        self.assertEqual(extract_route_patterns(source.replace('<Route path="/" element={<Root />}>', '<Route path="/x" element={<Root />}>')), [
            ("/", 3), ("/jobs/:id", 4), ("/library/:recipeId", 5), ("/library/:recipeId/edit", 8),
            ("/library/:recipeId/plan", 9), ("/x", 12), ("/x/tasks", 13),
        ])
        with self.assertRaisesRegex(ValueError, r"Duplicate route path '/' in one <Routes> at line 12"):
            extract_route_patterns(source)

    def test_a_path_may_repeat_across_routes_blocks_but_not_within_one(self):
        source = """
          <Routes location={background ?? location}>
            <Route path="/a" element={<A />} />
            <Route path="/a/edit" element={<EditPage />} />
          </Routes>
          {background && (
            <Routes>
              <Route path="/a/edit" element={<EditDialog />} />
            </Routes>
          )}
        """
        self.assertEqual(extract_route_patterns(source), [("/a", 3), ("/a/edit", 4)])
        doubled = source.replace('<Route path="/a" element={<A />} />', '<Route path="/a/edit" element={<A />} />')
        with self.assertRaisesRegex(ValueError, r"Duplicate route path '/a/edit' in one <Routes> at line 4"):
            extract_route_patterns(doubled)

    def test_trailing_slashes_are_dropped(self):
        source = """
          <Routes>
            <Route path="/" element={<Root />}>
              <Route path="tasks/" element={<Tasks />} />
            </Route>
            <Route path="/library/" element={<Library />}>
              <Route path=":id//" element={<Recipe />} />
            </Route>
          </Routes>
        """
        self.assertEqual(extract_route_patterns(source), [
            ("/", 3), ("/tasks", 4), ("/library", 6), ("/library/:id", 7),
        ])
        with self.assertRaisesRegex(ValueError, r"Duplicate route path '/a' in one <Routes> at line 3"):
            extract_route_patterns('<Routes>\n<Route path="/a" />\n<Route path="/a/" />\n</Routes>')

    def test_a_nested_catch_all_raises(self):
        for parent in ('<Route element={<Shell />}>', '<Route path="/" element={<Root />}>'):
            with self.subTest(parent):
                source = f'<Routes>\n{parent}\n<Route path="/a" />\n<Route path="*" />\n</Route>\n</Routes>'
                self.assertEqual([p for p, _ in extract_route_patterns(source)], ["/a"] if "Shell" in parent else ["/", "/a"])
        source = '<Routes>\n<Route path="/library/:id">\n<Route path="*" element={<Missing />} />\n</Route>\n</Routes>'
        with self.assertRaisesRegex(ValueError, r"nested path=\"\*\" under '/library/:id'.*line 3"):
            extract_route_patterns(source)

    def test_two_index_routes_for_one_path_raise(self):
        cases = (
            '<Route path="/a">\n<Route index />\n<Route index />\n</Route>',
            '<Route path="/a">\n<Route index />\n<Route element={<Shell />}>\n<Route index />\n</Route>\n</Route>',
        )
        for routes in cases:
            with self.subTest(routes):
                with self.assertRaisesRegex(ValueError, r"Two index routes for '/a' in one <Routes>"):
                    extract_route_patterns(f"<Routes>\n{routes}\n</Routes>")
        across = '<Routes>\n<Route path="/a"><Route index /></Route>\n</Routes>\n<Routes>\n<Route path="/a"><Route index /></Route>\n</Routes>'
        self.assertEqual(extract_route_patterns(across), [("/a", 2)])

    def test_a_modal_block_path_must_be_in_the_main_block(self):
        source = """
          <Routes location={background ?? location}>
            <Route path="/a" element={<A />} />
          </Routes>
          <Routes>
            <Route path="/a/edit" element={<EditDialog />} />
          </Routes>
        """
        with self.assertRaisesRegex(ValueError, r"'/a/edit' is only in a later <Routes> block.*line 6"):
            extract_route_patterns(source)

    def test_unsupported_declarations_raise_with_the_line(self):
        cases = {
            "expression path": ('<Route path={PATHS.home} element={<H />} />', r"path=\{\.\.\.\} expressions"),
            "index with path": ('<Route index path="/h" element={<H />} />', r"An index route takes no path"),
            "route in an attribute": ('<Route path="/a" element={<X><Route path="/b" /></X>} />', r"Routes inside an attribute"),
            "stray close": ("</Route>", r"Unbalanced </Route>"),
            "spread props": ("<Route {...props} />", r"Spread props"),
            "duplicate": ('<Route path="/a" element={<A />} />\n<Route path="/a" element={<B />} />', r"Duplicate route path '/a' in one <Routes> at line 3"),
        }
        for name, (line, message) in cases.items():
            with self.subTest(name):
                with self.assertRaises(ValueError) as ctx:
                    extract_route_patterns("<Routes>\n" + line + "\n</Routes>")
                self.assertRegex(str(ctx.exception), message)
                self.assertIn(line.splitlines()[-1].strip(), str(ctx.exception))

    def test_no_routes_found_raises(self):
        with self.assertRaisesRegex(ValueError, "No <Route> elements found"):
            extract_route_patterns("<Routes></Routes>")

    def test_nesting_errors_name_the_line(self):
        cases = {
            "index with children": ("<Routes>\n<Route index element={<H />}>\n</Route>\n</Routes>",
                                    r"Index routes cannot have children at line 2: <Route index"),
            "absolute child elsewhere": ('<Route path="/a">\n<Route path="/b" element={<B />} />\n</Route>',
                                         r"'/b' is not under its parent '/a' at line 2"),
            "nested routes": ("<Routes>\n<Routes>\n</Routes>\n</Routes>", r"Nested <Routes> are not supported at line 2"),
        }
        for name, (source, message) in cases.items():
            with self.subTest(name):
                with self.assertRaisesRegex(ValueError, message):
                    extract_route_patterns(source)

    def test_unclosed_elements_raise(self):
        for source in ('<Routes>\n<Route path="/a" element={<A />} />', '<Route path="/a">\n<Route path="b" />'):
            with self.subTest(source):
                with self.assertRaisesRegex(ValueError, r"Unclosed <Route> or <Routes>"):
                    extract_route_patterns(source)


class LocaleKeyTests(unittest.TestCase):
    def test_nested_keys_and_plural_spreads(self):
        source = """
        function pl(key: string, one: string, other: string) {
          return { [`${key}_one`]: one, [`${key}_other`]: other }
        }

        const en = {
          // a comment with 'quotes' and {braces}
          nav: {
            app: 'Pick a {Recipe}',
            ...pl('count', '{{count}} item', '{{count}} items'),
            'quoted-key': "say \\"hi\\" }",
          },
          cook: { title: 'Cook mode' },
        }

        export default en
        """
        self.assertEqual(
            extract_locale_keys(source), {"nav.app", "nav.quoted-key", "cook.title"}
        )

    def test_title_key_missing_from_hebrew_fails(self):
        rules = [{"pattern": "/a", "title_key": "cook.title"}, {"pattern": "/login", "title_key": None}]
        en = extract_locale_keys("const en = {\n  cook: { title: 'Cook mode' },\n}\n\nexport default en\n")
        he = extract_locale_keys("const he = {\n  cook: { exit: 'יציאה' },\n}\n\nexport default he\n")
        with self.assertRaisesRegex(AssertionError, r"^title_key missing from he\.ts: cook\.title$"):
            assert_title_keys(rules, {"en.ts": en, "he.ts": he})


APP_STUB = """import { BrowserRouter, Route, Routes } from 'react-router-dom'
export default function App() {
  return <BrowserRouter><Routes><Route path="/" element={<Home />} /></Routes></BrowserRouter>
}
"""


class RouteGuardTests(unittest.TestCase):
    def problems(self, files):
        """Run the guard over an App.tsx stub plus files; return its message or ''."""
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp, "src")
            for name, text in {"App.tsx": APP_STUB, **files}.items():
                path = src / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(text if isinstance(text, bytes) else text.encode("utf-8"))
            try:
                assert_routes_only_in_app(src)
            except AssertionError as exc:
                return str(exc)
        return ""

    def test_each_forbidden_form_is_reported_with_file_and_line(self):
        cases = {
            "route elsewhere": ('<Route path="/x" element={<X />} />', "<Route> outside App.tsx"),
            "useRoutes": ("const el = useRoutes([{ path: '/x' }])", "'useRoutes' declares routes"),
            "createBrowserRouter": ("const r = createBrowserRouter([])", "'createBrowserRouter'"),
            "createHashRouter": ("const r = createHashRouter([])", "'createHashRouter'"),
            "createMemoryRouter": ("const r = createMemoryRouter([])", "'createMemoryRouter'"),
            "createRoutesFromElements": ("const r = createRoutesFromElements(<X />)", "'createRoutesFromElements'"),
            "RouterProvider": ("const el = <RouterProvider router={r} />", "'RouterProvider'"),
            "Route alias": ("import { Route as R } from 'react-router-dom'", "'Route as R' renames Route"),
            "namespace dom": ("import * as RR from 'react-router-dom'", "namespace or dynamic"),
            "namespace core": ('import * as RR from "react-router"', "namespace or dynamic"),
            "namespace subpath": ("import * as RR from 'react-router/dom'", "namespace or dynamic"),
            "re-export all": ("export * from 'react-router-dom'", "namespace or dynamic"),
            "re-export namespace": ("export * as RR from 'react-router'", "namespace or dynamic"),
            "dynamic import": ("const RR = await import('react-router-dom')", "namespace or dynamic"),
            "require": ("const RR = require('react-router')", "namespace or dynamic"),
            "dynamic import template": ("const RR = await import(`react-router-dom`)", "namespace or dynamic"),
            "require template": ("const RR = require(`react-router`)", "namespace or dynamic"),
            "after a regex with /*": ("const t = s.replace(/\\/*$/, ''), el = useRoutes([])", "'useRoutes' declares routes"),
        }
        for name, (line, message) in cases.items():
            with self.subTest(name):
                text = self.problems({"pages/x.tsx": "const a = 1\n" + line + "\n"})
                self.assertIn(f"src/pages/x.tsx:2: {message}", text)

    def test_router_apis_are_rejected_in_app_tsx_too(self):
        for line in ("const el = useRoutes(routes)", "import * as RR from 'react-router-dom'",
                     "import { Route as R } from 'react-router-dom'"):
            with self.subTest(line):
                with tempfile.TemporaryDirectory() as tmp:
                    src = Path(tmp, "src")
                    src.mkdir()
                    (src / "App.tsx").write_text(APP_STUB + line + "\n", encoding="utf-8")
                    with self.assertRaisesRegex(AssertionError, r"src/App\.tsx:5: "):
                        assert_routes_only_in_app(src)

    def test_comment_mentioning_route_elsewhere_is_reported(self):
        for name, text in {
            "jsx text": 'const a = <>\n  // <Route path="/x" element={<X />} />\n</>\n',
            "jsdoc": "const a = 1\n/** Titles for each <Route> in App.tsx. */\nexport const titles = {}\n",
        }.items():
            with self.subTest(name):
                self.assertEqual(
                    self.problems({"pages/x.tsx": text}),
                    "Routes the parity check cannot see:\n- src/pages/x.tsx: A comment mentions <Route, "
                    "which JSX may render as a live route; write Route without < at line 2: "
                    + text.splitlines()[1].strip(),
                )

    def test_slash_star_in_a_regex_is_not_a_comment(self):
        self.assertEqual(self.problems({"lib/trim.ts": "export const trim = (s: string) => s.replace(/\\/*$/, '')\n"}), "")

    def test_test_files_are_not_scanned(self):
        router_test = ("import { MemoryRouter, Route, Routes } from 'react-router-dom'\n"
                       'const el = <MemoryRouter><Routes><Route path="/x" element={<X />} /></Routes></MemoryRouter>\n'
                       "const r = createMemoryRouter([])\n")
        self.assertEqual(self.problems({"pages/x.test.tsx": router_test, "lib/y.spec.ts": router_test}), "")
        self.assertIn("src/pages/x.tsx:2: <Route> outside App.tsx", self.problems({"pages/x.tsx": router_test}))

    def test_non_utf8_file_is_reported(self):
        self.assertEqual(
            self.problems({"pages/x.ts": b"const a = '\xff'\n"}),
            "Routes the parity check cannot see:\n- src/pages/x.ts: not UTF-8 (invalid start byte at byte 11)",
        )

    def test_harmless_text_and_comments_pass(self):
        harmless = """import * as React from 'react'
import * as Extra from 'react-router-extra'
import { Link, useNavigate } from 'react-router-dom'
// createBrowserRouter and useRoutes( are only named here
/* import * as RR from 'react-router-dom' */
const s = 'useRoutes( <Route path="/x" /> import * as RR from "react-router-dom"'
const t = `RouterProvider ${'Route as X'}`
const myuseRoutes = 1, RoutesList = [], useRoutesX = 2
const re = /it's/
export function Card() {
  return <><RouteCard />{/* <Route path="/old" /> */}<p>Don't worry, it's fine</p></>
}
"""
        self.assertEqual(self.problems({"pages/card.tsx": harmless, "notes.md": '<Route path="/x" />'}), "")


class ContractShapeTests(unittest.TestCase):
    def setUp(self):
        self.parity = load_parity_yaml(_read(PARITY_YAML))

    def _copy(self):
        return json.loads(json.dumps(self.parity))

    def _mutated(self, target, drop=(), **changes):
        data = self._copy()
        for rule in data["rules"]:
            if rule["pattern"] == target:
                rule.update(changes)
                for field in drop:
                    rule.pop(field)
        return data

    def _with_rule(self, pattern, extra=None):
        data = self._copy()
        data["rules"].append({"pattern": pattern, "presentation": "push", "tab": None,
                              "title_key": "nav.tasks", "pull_to_refresh": False, "since": 1,
                              **(extra or {})})
        return data

    def assertDiagnostic(self, data, message):
        errors = validate_parity(data)
        self.assertTrue(any(re.search(message, e) for e in errors), f"{message!r} not in {errors}")

    def _with_top(self, **changes):
        return {**self._copy(), **changes}

    def test_duplicate_pattern_is_rejected(self):
        data = self._copy()
        data["rules"].append(dict(data["rules"][0]))
        self.assertDiagnostic(data, r"duplicate pattern")

    def test_since_cannot_exceed_the_bridge_api_level(self):
        bridge = load_bridge_json(_read(BRIDGE_JSON))
        level = bridge["api_level"]
        assert_since_within_api_level(self.parity["rules"], level)
        data = self._mutated("/tasks", since=level + 1)
        with self.assertRaisesRegex(AssertionError, rf"'/tasks' has since {level + 1}"):
            assert_since_within_api_level(data["rules"], level)

    def test_invalid_rules_are_rejected(self):
        cases = {
            "presentation": (self._mutated("/tasks", presentation="sheet"), "presentation must be one of"),
            "presentation list": (self._mutated("/tasks", presentation=["push"]), "presentation must be one of"),
            "presentation map": (self._mutated("/tasks", presentation={"push": 1}), "presentation must be one of"),
            "tab": (self._mutated("/tasks", tab="kitchen"), "tab 'kitchen' is not in tabs"),
            "tab list": (self._mutated("/tasks", tab=["more"]), "tab must be a tab id or null"),
            "tab map": (self._mutated("/tasks", tab={"more": 1}), "tab must be a tab id or null"),
            "title_key": (self._mutated("/tasks", title_key=None), "title_key may be null only"),
            "title list": (self._mutated("/tasks", title_key=["nav.tasks"]), "title_key must be a non-empty string"),
            "title map": (self._mutated("/tasks", title_key={"a": 1}), "title_key must be a non-empty string"),
            "empty title": (self._mutated("/tasks", title_key=""), "title_key must be a non-empty string"),
            "bool": (self._mutated("/tasks", pull_to_refresh="yes"), "pull_to_refresh must be true or false"),
            "since": (self._mutated("/tasks", since=0), "since must be a positive integer"),
            "since bool": (self._mutated("/tasks", since=True), "since must be a positive integer"),
            "read_only": (self._mutated("/s/:token", read_only=1), "read_only must be true or false"),
            "unknown field": (self._mutated("/tasks", readonly=True), r"unknown fields \['readonly'\]"),
            "mixed unknown fields": (self._with_rule("/x", {"zz": 1, 1: 2}), r"unknown fields \['zz', 1\]"),
            "missing fields": (self._mutated("/tasks", drop=("since", "tab")), r"missing fields \['tab', 'since'\]"),
            "pattern without slash": (self._mutated("/tasks", pattern="tasks"), "pattern must be a string starting with '/'"),
            "pattern list": (self._mutated("/tasks", pattern=["/tasks"]), "pattern must be a string starting with '/'"),
            "second root": (self._mutated("/library/:recipeId", presentation="replace_root"), "'library' needs exactly one replace_root rule, found 2"),
            "no root": (self._mutated("/planner", presentation="push"), "'planner' needs exactly one replace_root rule, found 0"),
            "more root": (self._mutated("/tasks", presentation="replace_root"), "'more' has a native root"),
            "root without tab": (self._mutated("/planner", tab=None), "replace_root needs a tab"),
            "parameterized root": (self._mutated("/planner", pattern="/planner/:week"), "replace_root pattern cannot contain :params"),
        }
        for name, (data, message) in cases.items():
            with self.subTest(name):
                self.assertDiagnostic(data, message)

    def test_invalid_segments_are_rejected(self):
        for pattern in ("/tasks/", "//tasks", "/tasks.json", "/jobs/x:jobId", "/jobs/:1d",
                        "/jobs/:", "/jobs/*", "/jobs/:jobId?", "/caf\u00e9"):
            with self.subTest(pattern):
                self.assertDiagnostic(self._with_rule(pattern), r"segments \[.*\] must be letters")

    def test_overlapping_patterns_are_reported_with_both(self):
        cases = {
            "case": ("/Tasks", r"patterns '/tasks' and '/Tasks' overlap"),
            "parameter name": ("/jobs/:id", r"patterns '/jobs/:jobId' and '/jobs/:id' overlap"),
            "literal vs param": ("/library/new", r"patterns '/library/:recipeId' and '/library/new' overlap"),
            "param vs literal": ("/:page", r"patterns '/login' and '/:page' overlap"),
        }
        for name, (pattern, message) in cases.items():
            with self.subTest(name):
                self.assertDiagnostic(self._with_rule(pattern), message)

    def test_disjoint_patterns_pass(self):
        root = {"pattern": "/", "presentation": "replace_root", "tab": "home",
                "title_key": "nav.extract", "pull_to_refresh": False, "since": 1}
        rules = [root] + [dict(root, pattern=p, presentation="push")
                          for p in ("/a", "/a/:x", "/b/:x", "/a/:x/y", "/a/b/c", "/a-b/c_d/E9")]
        self.assertEqual(validate_parity({"tabs": ["home"], "native_root_tabs": [], "rules": rules}), [])

    def test_document_shape(self):
        for data in (None, [], "tabs", 1):
            with self.subTest(data=data):
                self.assertEqual(validate_parity(data), ["parity.yaml must be a mapping"])
        cases = {
            "unknown keys": ({"extra": 1, 2: 3}, r"unknown top-level keys: \['extra', 2\]"),
            "tabs string": ({"tabs": "more"}, "tabs must be a non-empty list of strings"),
            "tabs empty": ({"tabs": []}, "tabs must be a non-empty list of strings"),
            "tabs numbers": ({"tabs": [1]}, "tabs must be a non-empty list of strings"),
            "rules empty": ({"rules": []}, "rules must be a non-empty list"),
            "rules map": ({"rules": {"/": {}}}, "rules must be a non-empty list"),
            "rule not a mapping": ({"rules": self.parity["rules"] + ["/x"]}, r"rules\[\d+\] must be a mapping"),
        }
        for name, (changes, message) in cases.items():
            with self.subTest(name):
                self.assertDiagnostic({**self._copy(), **changes}, message)
        missing = self._copy()
        del missing["rules"]
        self.assertDiagnostic(missing, "rules must be a non-empty list")

    def test_duplicate_tab_is_reported_once(self):
        data = self._copy()
        data["tabs"] += ["more", "kitchen", "kitchen"]
        self.assertEqual(validate_parity(data), [
            f"tab ids in tabs must be unique: {data['tabs']}",
            "tab 'kitchen' needs exactly one replace_root rule, found 0",
        ])

    def test_root_with_a_malformed_tab_is_reported_once(self):
        for tab in (["planner"], {"planner": 1}):
            with self.subTest(tab=tab):
                self.assertEqual(validate_parity(self._mutated("/planner", tab=tab)), [
                    "rule '/planner': tab must be a tab id or null",
                    "tab 'planner' needs exactly one replace_root rule, found 0",
                ])

    def test_native_root_tabs(self):
        missing = self._copy()
        del missing["native_root_tabs"]
        malformed = ["native_root_tabs must be a list of strings"]
        no_screen = ("native_root_tabs ['planner'] have no native screen in the apps; "
                     "add one and list it in NATIVE_ROOT_SCREENS in ui/app_contract.py")
        planner_push = self._mutated("/planner", presentation="push")
        planner_push["native_root_tabs"] = ["more", "planner"]
        cases = {
            "missing": (missing, malformed),
            "string": (self._with_top(native_root_tabs="more"), malformed),
            "number": (self._with_top(native_root_tabs=[1]), malformed),
            "empty id": (self._with_top(native_root_tabs=[""]), malformed),
            "duplicate": (self._with_top(native_root_tabs=["more", "more"]),
                          ["tab ids in native_root_tabs must be unique: ['more', 'more']"]),
            "unknown": (self._with_top(native_root_tabs=["more", "kitchen", "kitchen"]),
                        ["tab ids in native_root_tabs must be unique: ['more', 'kitchen', 'kitchen']",
                         "native_root_tabs ['kitchen'] are not in tabs"]),
            "no native screen": (self._with_top(native_root_tabs=["more", "planner"]), [no_screen]),
            "no native screen, root dropped": (planner_push, [no_screen]),
            "empty needs a root": (self._with_top(native_root_tabs=[]),
                                   ["tab 'more' needs exactly one replace_root rule, found 0"]),
        }
        for name, (data, errors) in cases.items():
            with self.subTest(name):
                self.assertEqual(validate_parity(data), errors)
        data = self._mutated("/tasks", presentation="replace_root")
        data["native_root_tabs"] = []
        self.assertEqual(validate_parity(data), [])

    def test_huge_yaml_ints_are_reported_not_raised(self):
        # Use numbers the loader accepts but Python cannot print. New PyYAML
        # versions reject oversized base-60 numbers before validation.
        texts = ("0x" + "F" * 5000, "0b" + "1" * 20000)
        for text in texts:
            with self.subTest(text[:4]):
                try:
                    value = load_parity_yaml(f"v: {text}\n")["v"]
                except yaml.constructor.ConstructorError as exc:
                    # PyYAML 6.0.5+ caps base-60 places itself: a reported YAML
                    # error (load_parity_file turns it into ValueError), not a crash.
                    self.assertIn("exceeded maximum", str(exc))
                    self.assertTrue(text.startswith("1:"))
                    continue
                with self.assertRaises(ValueError):
                    repr(value)
                shown = f"<int of {value.bit_length()} bits>"
                rule = self._with_rule("/x", {value: 1})
                rule["rules"][-1]["pattern"] = value
                rule[value] = 1
                self.assertEqual(validate_parity(rule), [
                    f"unknown top-level keys: [{shown}]",
                    f"rule {shown}: unknown fields [{shown}]",
                    f"rule {shown}: pattern must be a string starting with '/'",
                ])
                with self.assertRaisesRegex(AssertionError, re.escape(f"'/tasks' has since {shown}")):
                    assert_since_within_api_level([{"pattern": "/tasks", "since": value}], 1)
                with self.assertRaisesRegex(yaml.constructor.ConstructorError, re.escape(f"duplicate key {shown}")):
                    load_parity_yaml(f"? {text}\n: 1\n? {text}\n: 2\n")

    def test_duplicate_yaml_keys_are_rejected(self):
        with self.assertRaisesRegex(yaml.constructor.ConstructorError, "duplicate key 'since'"):
            load_parity_yaml("rules:\n  - {pattern: /a, since: 1, since: 2}\n")
        with self.assertRaisesRegex(yaml.constructor.ConstructorError, "duplicate key 'tabs'"):
            load_parity_yaml("tabs: [a]\ntabs: [b]\n")

    def test_merge_keys_are_rejected(self):
        for text in ("base: &b {since: 1}\nrules:\n  - {<<: *b, pattern: /a}\n",
                     "rules:\n  - pattern: /a\n    !!merge <<: {since: 1}\n"):
            with self.subTest(text):
                with self.assertRaisesRegex(yaml.constructor.ConstructorError, r"merge keys \(<<\)") as ctx:
                    load_parity_yaml(text)
                self.assertIsNotNone(ctx.exception.problem_mark)
        self.assertEqual(load_parity_yaml('{"<<": 1}'), {"<<": 1})

    def test_unhashable_yaml_keys_are_rejected(self):
        for text in ("? [a, b]\n: 1\n", "rules:\n  - {[a]: 1}\n", "{{a: 1}: 2}\n"):
            with self.subTest(text):
                with self.assertRaisesRegex(yaml.constructor.ConstructorError, "found unhashable key") as ctx:
                    load_parity_yaml(text)
                self.assertIsNotNone(ctx.exception.problem_mark)

    def test_bridge_contract_since_may_be_absent_or_a_level(self):
        events = {name: {} for name in ("navigate", "overlayState", "visitProposed")}
        validate_bridge_contract({
            "api_level": 2,
            "components": {"clipboard": {}, "menu": {"since": 2}, "toast": {"since": 1}},
            "events": {**events, "lang": {"since": 2}},
        })

    def test_duplicate_json_keys_are_rejected(self):
        with self.assertRaisesRegex(ValueError, "duplicate key 'clipboard'"):
            load_bridge_json('{"api_level": 1, "components": {"clipboard": {}, "clipboard": {}}, "events": {}}')

    def test_bridge_contract_requirements(self):
        cases = {
            "api_level zero": ({"api_level": 0, "components": {"clipboard": {}}, "events": {"overlayState": {}}}, "api_level"),
            "api_level string": ({"api_level": "1", "components": {"clipboard": {}}, "events": {"overlayState": {}}}, "api_level"),
            "no clipboard": ({"api_level": 1, "components": {}, "events": {"overlayState": {}}}, "'clipboard'"),
            "no overlayState": ({"api_level": 1, "components": {"clipboard": {}}, "events": {}}, "'overlayState'"),
            "events list": ({"api_level": 1, "components": {"clipboard": {}}, "events": []}, "events must be an object"),
            "components list": ({"api_level": 1, "components": [], "events": {"overlayState": {}}}, "components must be an object"),
            "not an object": ([], "bridge-contract.json must be an object"),
        }
        ok = {"clipboard": {}}
        for since in (None, 0, 3, 1.5, "2", True):
            cases[f"component since {since!r}"] = (
                {"api_level": 2, "components": {**ok, "menu": {"since": since}}, "events": {"overlayState": {}}},
                r"components\.menu\.since must be an integer from 1 to api_level",
            )
            cases[f"root event since {since!r}"] = (
                {"api_level": 2, "components": ok, "events": {"overlayState": {}, "lang": {"since": since}}},
                r"events\.lang\.since must be an integer from 1 to api_level",
            )
        for name, (data, message) in cases.items():
            with self.subTest(name):
                with self.assertRaisesRegex(ValueError, message):
                    validate_bridge_contract(data)


if __name__ == "__main__":
    unittest.main()


