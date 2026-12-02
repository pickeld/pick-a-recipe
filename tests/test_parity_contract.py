"""The native-app contract: contracts/parity.yaml must cover every App.tsx route.

The scanners below read App.tsx and the locale files as text. They accept the
declaration style those files use today and raise on anything else, so a change
in style fails here instead of slipping past the coverage check.
"""

import json
import os
import re
import unittest

import yaml

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

APP_TSX = os.path.join(ROOT, "ui", "frontend", "src", "App.tsx")
LOCALES = {
    "en.ts": os.path.join(ROOT, "ui", "frontend", "src", "locales", "en.ts"),
    "he.ts": os.path.join(ROOT, "ui", "frontend", "src", "locales", "he.ts"),
}
PARITY_YAML = os.path.join(ROOT, "contracts", "parity.yaml")
BRIDGE_JSON = os.path.join(ROOT, "contracts", "bridge-contract.json")
APP_COMPAT_JSON = os.path.join(ROOT, "contracts", "app-compat.json")

PRESENTATIONS = {"native_auth", "external", "push", "replace_root", "fullscreen", "modal"}
UNTITLED_PRESENTATIONS = {"native_auth", "external"}
WEB_TABS = ("extract", "library", "planner", "shopping")
NATIVE_ROOT_TABS = ("more",)
REQUIRED_RULE_FIELDS = ("pattern", "presentation", "tab", "title_key", "pull_to_refresh", "since")
OPTIONAL_RULE_FIELDS = ("read_only",)
REQUIRED_COMPONENTS = ("clipboard",)
REQUIRED_EVENTS = ("navigate", "overlayState", "visitProposed")

QUOTES = "'\"`"
ATTR_NAME = re.compile(r"[A-Za-z_][\w-]*")
JS_IDENT = re.compile(r"[A-Za-z_$][\w$]*")
PL_SPREAD = re.compile(r"\.\.\.pl\(")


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


def _reject_text_route(source, start, end, expression):
    """Refuse a <Route> hidden in a comment that JSX would render as text.

    Inside JSX children only `{/* ... */}` is a comment. `// <Route .../>` and
    `/* <Route .../> */` are text nodes, so React Router still registers the
    route while a naive scanner would skip it.
    """
    if not expression and re.search(r"<Route(?![\w.])", source[start:end]):
        raise ValueError(
            "A <Route> inside // or /* */ is still live in JSX; delete it or use "
            f"{{/* ... */}} at {_where(source, start)}"
        )


def _mask(source, strings=False):
    """Blank out comments (and string contents if asked), keeping offsets and newlines."""
    out = list(source)

    def blank(start, end):
        for k in range(start, end):
            if out[k] != "\n":
                out[k] = " "

    i = 0
    while i < len(source):
        ch = source[i]
        if ch in QUOTES:
            end = _skip_string(source, i)
            if strings:
                blank(i + 1, end - 1)
            i = end
        elif source.startswith("//", i):
            end = source.find("\n", i)
            end = len(source) if end == -1 else end
            _reject_text_route(source, i, end, expression=False)
            blank(i, end)
            i = end
        elif source.startswith("/*", i):
            end = source.find("*/", i + 2)
            if end == -1:
                raise ValueError(f"Unterminated comment at {_where(source, i)}")
            before = source[:i].rstrip()
            after = source[end + 2:].lstrip()
            _reject_text_route(
                source, i, end + 2,
                expression=before.endswith("{") and after.startswith("}"),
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


def extract_route_patterns(source):
    """Absolute path patterns declared by <Route> elements, in source order."""
    code = _mask(source)
    search = _mask(source, strings=True)
    patterns = []
    seen = set()
    found_tag = False
    for m in re.finditer(r"<Route(?![\w.])", search):
        found_tag = True
        start = m.end()
        _, body_end = _read_tag(code, start)
        attrs = _parse_attrs(code, start, body_end)
        if "index" in attrs:
            raise ValueError(f"Index routes are not supported at {_where(source, attrs['index'][2])}")
        if "path" not in attrs:
            continue
        kind, path, offset = attrs["path"]
        if kind != "string":
            raise ValueError(f"path={{...}} expressions are not supported at {_where(source, offset)}")
        if path == "*":
            continue
        if not path.startswith("/"):
            raise ValueError(f"Relative route path {path!r} is not supported at {_where(source, offset)}")
        if path in seen:
            raise ValueError(f"Duplicate route path {path!r} at {_where(source, offset)}")
        seen.add(path)
        patterns.append(path)
    if not found_tag:
        raise ValueError("No <Route> elements found; update the scanner if routes moved")
    return patterns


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


class _UniqueKeyLoader(yaml.SafeLoader):
    def construct_mapping(self, node, deep=False):
        seen = set()
        for key_node, _ in node.value:
            key = self.construct_object(key_node, deep=deep)
            if key in seen:
                raise yaml.constructor.ConstructorError(
                    None, None, f"duplicate key {key!r}", key_node.start_mark
                )
            seen.add(key)
        return super().construct_mapping(node, deep=deep)


def load_parity_yaml(text):
    return yaml.load(text, Loader=_UniqueKeyLoader)


def _reject_duplicate_pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate key {key!r}")
        result[key] = value
    return result


def load_bridge_json(text):
    return json.loads(text, object_pairs_hook=_reject_duplicate_pairs)


def _is_bool(value):
    return type(value) is bool


def _is_int(value):
    return type(value) is int


def validate_parity(data):
    errors = []
    if not isinstance(data, dict):
        raise ValueError("parity.yaml must be a mapping")
    unknown = sorted(set(data) - {"tabs", "rules"})
    if unknown:
        errors.append(f"unknown top-level keys: {unknown}")

    tabs = data.get("tabs")
    if not isinstance(tabs, list) or not tabs or not all(isinstance(t, str) and t for t in tabs):
        errors.append("tabs must be a non-empty list of strings")
        tabs = []
    elif len(set(tabs)) != len(tabs):
        errors.append(f"tab ids must be unique: {tabs}")

    rules = data.get("rules")
    if not isinstance(rules, list) or not rules:
        errors.append("rules must be a non-empty list")
        rules = []

    patterns = set()
    roots = {}
    for index, rule in enumerate(rules):
        if not isinstance(rule, dict):
            errors.append(f"rules[{index}] must be a mapping")
            continue
        label = f"rule {rule.get('pattern', index)!r}"
        missing = [f for f in REQUIRED_RULE_FIELDS if f not in rule]
        if missing:
            errors.append(f"{label}: missing fields {missing}")
        unknown = sorted(set(rule) - set(REQUIRED_RULE_FIELDS) - set(OPTIONAL_RULE_FIELDS))
        if unknown:
            errors.append(f"{label}: unknown fields {unknown}")

        pattern = rule.get("pattern")
        if not isinstance(pattern, str) or not pattern.startswith("/"):
            errors.append(f"{label}: pattern must be a string starting with '/'")
        elif pattern in patterns:
            errors.append(f"{label}: duplicate pattern")
        else:
            patterns.add(pattern)

        presentation = rule.get("presentation")
        if presentation not in PRESENTATIONS:
            errors.append(f"{label}: presentation must be one of {sorted(PRESENTATIONS)}")

        tab = rule.get("tab")
        if tab is not None and tab not in tabs:
            errors.append(f"{label}: tab {tab!r} is not in tabs")

        title_key = rule.get("title_key")
        if title_key is None:
            if presentation not in UNTITLED_PRESENTATIONS:
                errors.append(f"{label}: title_key may be null only for {sorted(UNTITLED_PRESENTATIONS)}")
        elif not isinstance(title_key, str) or not title_key:
            errors.append(f"{label}: title_key must be a non-empty string or null")

        if "pull_to_refresh" in rule and not _is_bool(rule["pull_to_refresh"]):
            errors.append(f"{label}: pull_to_refresh must be true or false")
        since = rule.get("since")
        if "since" in rule and not (_is_int(since) and since >= 1):
            errors.append(f"{label}: since must be a positive integer")
        if "read_only" in rule and not _is_bool(rule["read_only"]):
            errors.append(f"{label}: read_only must be true or false")

        if presentation == "replace_root":
            if tab is None:
                errors.append(f"{label}: replace_root needs a tab")
            elif tab in tabs:
                roots.setdefault(tab, []).append(pattern)

    for tab in WEB_TABS:
        count = len(roots.get(tab, []))
        if count != 1:
            errors.append(f"tab {tab!r} needs exactly one replace_root rule, found {count}")
    for tab in NATIVE_ROOT_TABS:
        if roots.get(tab):
            errors.append(f"tab {tab!r} has a native root, so it takes no replace_root rule")

    if errors:
        raise ValueError("Invalid parity.yaml:\n- " + "\n- ".join(errors))


def validate_bridge_contract(data):
    errors = []
    if not isinstance(data, dict):
        raise ValueError("bridge-contract.json must be an object")
    level = data.get("api_level")
    if not (_is_int(level) and level >= 1):
        errors.append("api_level must be an integer of at least 1")
    for section, required in (("components", REQUIRED_COMPONENTS), ("events", REQUIRED_EVENTS)):
        entries = data.get(section)
        if not isinstance(entries, dict):
            errors.append(f"{section} must be an object")
            continue
        for name in required:
            if name not in entries:
                errors.append(f"{section} must include {name!r}")
    if errors:
        raise ValueError("Invalid bridge-contract.json:\n- " + "\n- ".join(errors))


def assert_route_coverage(source, rules):
    routes = set(extract_route_patterns(source))
    patterns = {rule["pattern"] for rule in rules}
    problems = []
    missing = sorted(routes - patterns)
    stale = sorted(patterns - routes)
    if missing:
        problems.append("Missing parity rules for App.tsx routes: " + ", ".join(missing))
    if stale:
        problems.append("Stale parity rules not in App.tsx: " + ", ".join(stale))
    if problems:
        raise AssertionError("\n".join(problems))


def assert_since_within_api_level(rules, api_level):
    """A rule gated above the current bridge level would never reach any app."""
    too_new = [
        f"{rule['pattern']!r} has since {rule['since']}"
        for rule in rules
        if _is_int(rule.get("since")) and rule["since"] > api_level
    ]
    if too_new:
        raise AssertionError(
            f"Rules above bridge api_level {api_level} (bump api_level in "
            "contracts/bridge-contract.json with the capability): " + ", ".join(too_new)
        )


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


class LiveContractTests(unittest.TestCase):
    def setUp(self):
        self.app_source = _read(APP_TSX)
        self.parity = load_parity_yaml(_read(PARITY_YAML))

    def test_parity_yaml_is_valid(self):
        validate_parity(self.parity)

    def test_every_route_has_a_rule_and_every_rule_a_route(self):
        assert_route_coverage(self.app_source, self.parity["rules"])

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
        patterns = extract_route_patterns(self.app_source)
        self.assertIn("/library/:recipeId/cook", patterns)
        self.assertNotIn("*", patterns)
        # A floor, not an exact count, so adding a route with its rule stays green.
        self.assertGreaterEqual(len(patterns), 14)


class RouteCoverageTests(unittest.TestCase):
    def setUp(self):
        self.app_source = _read(APP_TSX)
        self.rules = load_parity_yaml(_read(PARITY_YAML))["rules"]

    def test_new_route_without_a_rule_fails(self):
        opening = re.search(r"<Routes\s*>", self.app_source)
        self.assertIsNotNone(opening, "App.tsx has no <Routes> element")
        source = (
            self.app_source[: opening.end()]
            + '\n<Route path="/foo" element={<X />} />'
            + self.app_source[opening.end():]
        )
        with self.assertRaisesRegex(AssertionError, r"Missing parity rules for App\.tsx routes: /foo$"):
            assert_route_coverage(source, self.rules)

    def test_rule_without_a_route_fails(self):
        rules = self.rules + [{"pattern": "/gone"}]
        with self.assertRaisesRegex(AssertionError, r"Stale parity rules not in App\.tsx: /gone$"):
            assert_route_coverage(self.app_source, rules)

    def test_missing_and_stale_are_reported_separately_and_sorted(self):
        source = '<Routes><Route path="/b" element={<B />} /><Route path="/a" element={<A />} /></Routes>'
        rules = [{"pattern": "/z"}, {"pattern": "/y"}]
        with self.assertRaises(AssertionError) as ctx:
            assert_route_coverage(source, rules)
        self.assertEqual(
            str(ctx.exception),
            "Missing parity rules for App.tsx routes: /a, /b\n"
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
        self.assertEqual(extract_route_patterns(source), ["/live"])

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
        self.assertEqual(extract_route_patterns(source), ["/nested/:id"])

    def test_layout_and_catch_all_routes_are_skipped(self):
        source = """
          <Route element={<Shell />}>
            <Route path="/inside" element={<Inside />} />
          </Route>
          <Route path="*" element={<Navigate to="/" replace />} />
        """
        self.assertEqual(extract_route_patterns(source), ["/inside"])

    def test_unsupported_declarations_raise_with_the_line(self):
        cases = {
            "expression path": ('<Route path={PATHS.home} element={<H />} />', r"path=\{\.\.\.\} expressions"),
            "relative path": ('<Route path="jobs/:id" element={<J />} />', r"Relative route path 'jobs/:id'"),
            "index route": ("<Route index element={<H />} />", r"Index routes"),
            "spread props": ("<Route {...props} />", r"Spread props"),
            "duplicate": ('<Route path="/a" element={<A />} />\n<Route path="/a" element={<B />} />', r"Duplicate route path '/a' at line 3"),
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


class ContractShapeTests(unittest.TestCase):
    def setUp(self):
        self.parity = load_parity_yaml(_read(PARITY_YAML))

    def _mutated(self, pattern, **changes):
        data = json.loads(json.dumps(self.parity))
        for rule in data["rules"]:
            if rule["pattern"] == pattern:
                rule.update(changes)
        return data

    def test_duplicate_pattern_is_rejected(self):
        data = json.loads(json.dumps(self.parity))
        data["rules"].append(dict(data["rules"][0]))
        with self.assertRaisesRegex(ValueError, r"duplicate pattern"):
            validate_parity(data)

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
            "tab": (self._mutated("/tasks", tab="kitchen"), "tab 'kitchen' is not in tabs"),
            "title_key": (self._mutated("/tasks", title_key=None), "title_key may be null only"),
            "bool": (self._mutated("/tasks", pull_to_refresh="yes"), "pull_to_refresh must be true or false"),
            "since": (self._mutated("/tasks", since=0), "since must be a positive integer"),
            "since bool": (self._mutated("/tasks", since=True), "since must be a positive integer"),
            "read_only": (self._mutated("/s/:token", read_only=1), "read_only must be true or false"),
            "unknown field": (self._mutated("/tasks", readonly=True), r"unknown fields \['readonly'\]"),
            "second root": (self._mutated("/library/:recipeId", presentation="replace_root"), "'library' needs exactly one replace_root rule, found 2"),
            "no root": (self._mutated("/planner", presentation="push"), "'planner' needs exactly one replace_root rule, found 0"),
            "more root": (self._mutated("/tasks", presentation="replace_root"), "'more' has a native root"),
        }
        for name, (data, message) in cases.items():
            with self.subTest(name):
                with self.assertRaisesRegex(ValueError, message):
                    validate_parity(data)

    def test_duplicate_tab_is_rejected(self):
        data = json.loads(json.dumps(self.parity))
        data["tabs"].append("more")
        with self.assertRaisesRegex(ValueError, "tab ids must be unique"):
            validate_parity(data)

    def test_duplicate_yaml_keys_are_rejected(self):
        with self.assertRaisesRegex(yaml.constructor.ConstructorError, "duplicate key 'since'"):
            load_parity_yaml("rules:\n  - {pattern: /a, since: 1, since: 2}\n")
        with self.assertRaisesRegex(yaml.constructor.ConstructorError, "duplicate key 'tabs'"):
            load_parity_yaml("tabs: [a]\ntabs: [b]\n")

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
        }
        for name, (data, message) in cases.items():
            with self.subTest(name):
                with self.assertRaisesRegex(ValueError, message):
                    validate_bridge_contract(data)


if __name__ == "__main__":
    unittest.main()
