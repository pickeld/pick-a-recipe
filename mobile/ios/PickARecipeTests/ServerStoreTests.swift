import XCTest
@testable import PickARecipe

/// The Android app (P1-1) runs the same cases, listed in docs/plans/p1-5-ios-skeleton.md.
final class ServerURLTests: XCTestCase {
    private func assertNormalised(_ cases: [(String, String?)], file: StaticString = #filePath, line: UInt = #line) {
        for (input, expected) in cases {
            XCTAssertEqual(ServerURL.normalise(input), expected, "input: \(input.debugDescription)", file: file, line: line)
        }
    }

    // Ported from the former Flutter app's server_store tests (git ba44f46^, mobile/test).
    func testFlutterCases() {
        assertNormalised([
            ("recipes.example.com", "https://recipes.example.com"),
            ("http://192.168.1.10:5006", "http://192.168.1.10:5006"),
            ("  https://recipes.example.com  ", "https://recipes.example.com"),
            ("https://recipes.example.com/", "https://recipes.example.com"),
            ("https://example.com/recipes///", "https://example.com/recipes"),
            ("example.com:8443/recipes", "https://example.com:8443/recipes"),
            ("https://example.com/app?tab=1#top", "https://example.com/app"),
            ("http://[::1]:5006", "http://[::1]:5006"),
            ("https://bob:hunter2@example.com", "https://example.com"),
            ("", nil), ("   ", nil), ("ftp://example.com", nil), ("javascript://example.com", nil),
            ("https://", nil), ("where are my recipes", nil),
        ])
    }

    func testCaseAndDefaultPorts() {
        assertNormalised([
            ("HTTPS://Recipes.Example.COM/Recipes", "https://recipes.example.com/Recipes"),
            ("https://example.com:443", "https://example.com"),
            ("http://example.com:80/recipes", "http://example.com/recipes"),
            ("http://example.com:443", "http://example.com:443"),
            ("https://example.com:80", "https://example.com:80"),
            ("example.com:08443", "https://example.com:8443"),
            ("example.com:", "https://example.com"),
        ])
    }

    func testPortBounds() {
        assertNormalised([
            ("example.com:1", "https://example.com:1"), ("example.com:65535", "https://example.com:65535"),
            ("example.com:0", nil), ("example.com:65536", nil), ("example.com:99999999999999999999", nil),
            ("example.com:80a", nil), ("example.com:-1", nil), ("example.com:8080:1", nil),
        ])
    }

    func testIPv6IsBracketedOnce() {
        assertNormalised([
            ("[::1]", "https://[::1]"),
            ("https://[2001:DB8::1]:8443/r/", "https://[2001:db8::1]:8443/r"),
            ("http://[::ffff:192.168.1.1]", "http://[::ffff:192.168.1.1]"),
            ("http://[1:2:3:4:5:6:7:8]:443", "http://[1:2:3:4:5:6:7:8]:443"),
            ("http://::1", nil), ("http://[::1", nil), ("http://[[::1]]", nil), ("http://[::1]x", nil),
            ("http://[1::2::3]", nil), ("http://[fe80::1%25en0]", nil), ("http://[1:2:3:4:5:6:7::8]", nil),
            ("http://[example.com]", nil), ("http://[::1.2.3.256]", nil),
        ])
    }

    func testHostsAndPaths() {
        assertNormalised([
            ("https://example.com/a%2Fb/", "https://example.com/a%2Fb"),
            ("https://example.com/a/./b/../recipes", nil), ("https://example.com/recipes/..", nil),
            ("https://example.com/recipes/.", nil), ("https://example.com/recipes/%2e%2E", nil),
            ("https://example.com/%2E/recipes", nil), ("https://example.com/recipes/../", nil),
            ("https://example.com/..recipes/.x", "https://example.com/..recipes/.x"),
            ("https://example.com/me@home", "https://example.com/me@home"),
            ("https://-example.com", nil), ("https://example.com.", nil), ("https://exa_mple.com", nil),
            ("rezepte.bäckerei.de", nil), ("https://example.com/{x}", nil), ("https://example.com/%zz", nil),
        ])
    }

    func testUnicodeWhitespace() {
        assertNormalised([
            ("\u{00A0}recipes.example.com\u{3000}", "https://recipes.example.com"),
            ("\u{3000}", nil), ("recipes\u{2003}example.com", nil), ("recipes.\texample.com", nil),
            ("https://example.com/a\nb", nil),
        ])
    }

    func testHandshakeURLKeepsSubpathAndBrackets() {
        XCTAssertEqual(ServerURL.handshakeURL(for: "https://example.com")?.absoluteString,
                       "https://example.com/api/app/handshake")
        XCTAssertEqual(ServerURL.handshakeURL(for: "https://example.com/recipes")?.absoluteString,
                       "https://example.com/recipes/api/app/handshake")
        XCTAssertEqual(ServerURL.handshakeURL(for: "http://[::1]:5006")?.absoluteString,
                       "http://[::1]:5006/api/app/handshake")
    }

    func testEndpoint() {
        let cases: [(String, String?, Int?)] = [
            ("https://example.com/recipes", "example.com", 443), ("http://example.com", "example.com", 80),
            ("http://192.168.1.10:5006", "192.168.1.10", 5006), ("https://[2001:db8::1]:8443/r", "2001:db8::1", 8443),
            ("http://[::1]", "::1", 80),
        ]
        for (base, host, port) in cases {
            let endpoint = ServerURL.endpoint(of: base)
            XCTAssertEqual(endpoint?.host, host, base)
            XCTAssertEqual(endpoint?.port, port, base)
        }
    }

    func testSubPath() {
        XCTAssertFalse(ServerURL.hasSubPath("https://recipes.example.com"))
        XCTAssertFalse(ServerURL.hasSubPath("http://[::1]:5006"))
        XCTAssertTrue(ServerURL.hasSubPath("https://example.com/recipes"))
        XCTAssertTrue(ServerURL.hasSubPath("https://example.com:8443/a/b"))
        XCTAssertTrue(ServerURL.normalise("example.com/recipes/").map(ServerURL.hasSubPath) ?? false)
    }

    func testInsecure() {
        XCTAssertTrue(ServerURL.isInsecure("http://192.168.1.10:5006"))
        XCTAssertFalse(ServerURL.isInsecure("https://recipes.example.com"))
    }
}

final class ServerStoreTests: XCTestCase {
    private final class MemoryStore: KeyValueStore {
        var values: [String: String] = [:]
        func string(forKey key: String) -> String? { values[key] }
        func set(_ value: String, forKey key: String) { values[key] = value }
        func removeValue(forKey key: String) { values[key] = nil }
    }

    func testRoundTripAndClear() {
        let backing = MemoryStore()
        let store = ServerStore(store: backing)
        XCTAssertNil(store.read())
        store.save("https://recipes.example.com")
        XCTAssertEqual(backing.values["server.base_url"], "https://recipes.example.com")
        XCTAssertEqual(store.read(), "https://recipes.example.com")
        store.clear()
        XCTAssertNil(store.read())
    }

    func testEmptyOrInvalidValueReadsAsNone() {
        let backing = MemoryStore()
        for saved in ["", "ftp://example.com", "where are my recipes"] {
            backing.values["server.base_url"] = saved
            XCTAssertNil(ServerStore(store: backing).read(), saved)
        }
        backing.values["server.base_url"] = "HTTPS://Example.com/"
        XCTAssertEqual(ServerStore(store: backing).read(), "https://example.com")
    }
}
