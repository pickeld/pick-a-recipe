import XCTest
@testable import PickARecipe

private func resource(_ name: String, _ ext: String) throws -> Data {
    let url = try XCTUnwrap(Bundle(for: PathConfigTests.self).url(forResource: name, withExtension: ext), "\(name).\(ext)")
    return try Data(contentsOf: url)
}

private func document(rules: String, settings: String = #""schema": 1, "bridge": 1, "tabs": [{"id": "library", "root": "/library"}]"#)
    -> Data {
    Data(#"{"rules": [\#(rules)], "settings": {\#(settings)}}"#.utf8)
}

final class PathConfigTests: XCTestCase {
    private var golden: PathConfig!

    override func setUpWithError() throws {
        golden = try PathConfig(data: resource("path-config", "json"))
    }

    func testTheGoldenDocumentHasTheTabsInOrderAndMoreIsNative() throws {
        XCTAssertEqual(golden.tabs.map(\.id), ["library", "extract", "planner", "shopping", "more"])
        XCTAssertEqual(golden.tabs.map(\.root), ["/library", "/", "/planner", "/shopping", nil])
        XCTAssertEqual(golden.root(of: "library"), "/library")
        XCTAssertNil(golden.root(of: "more"))
        // The golden document is compiled at the contract's current level, which rises over time.
        let contract = try JSONSerialization.jsonObject(with: resource("bridge-contract", "json")) as? [String: Any]
        XCTAssertEqual(golden.bridge, try XCTUnwrap(contract?["api_level"] as? Int))
        XCTAssertNotNil(golden.version)
    }

    /// Every rule in contracts/parity.yaml, with a sample for each `:param`, maps to its
    /// presentation and tab in the compiled document.
    func testEveryParityRouteMapsToItsPresentation() throws {
        let yaml = String(decoding: try resource("parity", "yaml"), as: UTF8.self)
        let rule = /pattern: "([^"]+)", presentation: (\w+), tab: (\w+),\s*title_key: ([\w.]+), pull_to_refresh: (\w+)/
        let matches = yaml.matches(of: rule)
        XCTAssertGreaterThan(matches.count, 10, "parity.yaml's rule lines changed shape")
        for match in matches {
            let route = String(match.1).replacing(/:\w+/, with: "x7")
            let compiled = golden.rule(for: route)
            XCTAssertEqual(compiled.presentation.rawValue, String(match.2), route)
            XCTAssertEqual(compiled.tab, match.3 == "null" ? nil : String(match.3), route)
            XCTAssertEqual(compiled.titleKey, match.4 == "null" ? nil : String(match.4), route)
            XCTAssertEqual(compiled.pullToRefresh, match.5 == "true", route)
        }
    }

    func testMatchesTheQueryButNotTheFragment() {
        XCTAssertEqual(golden.rule(for: "/library/1/cook?servings=2").presentation, .fullscreen)
        XCTAssertEqual(golden.rule(for: "/LIBRARY/?q=soup#top").presentation, .replaceRoot)
        XCTAssertEqual(golden.rule(for: "/?par_locale=he").tab, "extract")
        XCTAssertEqual(golden.rule(for: "/library/1#/cook").presentation, .push)
        XCTAssertTrue(golden.rule(for: "/s/abc").readOnly)
    }

    func testAnUnlistedRouteTakesTheDefaultRule() {
        XCTAssertEqual(golden.rule(for: "/nowhere/at/all"), RouteRule())
    }

    func testLaterRulesWinAndHotwireAndUnknownKeysAreIgnored() throws {
        let config = try PathConfig(data: document(rules: """
            {"patterns": [".*"], "properties": {"par_presentation": "push", "tab": "library", "title_key": "a"}},
            {"patterns": ["^/x"], "properties": {"par_presentation": "modal", "presentation": "replace_root",
             "context": "default", "future_key": {"nested": true}}},
            {"patterns": ["^/y"], "properties": {"presentation": "replace_root", "context": "modal"}},
            {"patterns": ["^/z"], "properties": {"par_presentation": "teleport", "tab": "elsewhere"}}
            """))
        XCTAssertEqual(config.rule(for: "/x"), RouteRule(presentation: .modal, tab: "library", titleKey: "a"))
        XCTAssertEqual(config.rule(for: "/y").presentation, .push)
        XCTAssertEqual(config.rule(for: "/z"), RouteRule(presentation: .push, tab: nil, titleKey: "a"))
    }

    func testOnlyKnownTabsAreKept() throws {
        let config = try PathConfig(data: document(rules: "", settings: """
            "schema": 1, "bridge": 1, "tabs": [{"id": "pantry", "root": "/pantry"}, {"id": "more", "native_root": true}]
            """))
        XCTAssertEqual(config.tabs, [TabSpec(id: "more", root: nil)])
    }

    func testBridgeAndSchemaAreReadAsNumbers() throws {
        let tabs = #""tabs": [{"id": "library", "root": "/library"}]"#
        XCTAssertEqual(try PathConfig(data: document(rules: "", settings: #""schema": 1.0, "bridge": 3, \#(tabs)"#)).bridge, 3)
        for settings in [#""schema": 2, "bridge": 1"#, #""schema": "1", "bridge": 1"#, #""schema": true, "bridge": 1"#,
                         #""bridge": 1"#] {
            XCTAssertThrowsError(try PathConfig(data: document(rules: "", settings: "\(settings), \(tabs)")), settings) {
                XCTAssertEqual($0 as? PathConfig.ParseError, .unknownSchema)
            }
        }
        for settings in [#""schema": 1, "bridge": "2""#, #""schema": 1, "bridge": 1.5"#, #""schema": 1, "bridge": 0"#,
                         #""schema": 1, "bridge": true"#] {
            XCTAssertThrowsError(try PathConfig(data: document(rules: "", settings: "\(settings), \(tabs)")), settings)
        }
    }

    func testRefusesMalformedDocuments() {
        for text in ["", "[]", "<html>", #"{"rules": []}"#, #"{"settings": {"schema": 1, "bridge": 1, "tabs": []}}"#] {
            XCTAssertThrowsError(try PathConfig(data: Data(text.utf8)), text)
        }
        XCTAssertThrowsError(try PathConfig(data: document(rules: #"{"patterns": ["("], "properties": {}}"#)))
        XCTAssertThrowsError(try PathConfig(data: document(rules: "", settings: #""schema": 1, "bridge": 1, "tabs": []"#)))
    }

    func testTheAppBundlesAValidCopy() throws {
        let bundled = try PathConfigLoader.bundledConfig(in: Bundle(for: AppCoordinator.self))
        XCTAssertEqual(bundled.tabs, golden.tabs)
        XCTAssertLessThanOrEqual(bundled.bridge, HandshakeCheck.bridgeLevels.upperBound)
    }
}
