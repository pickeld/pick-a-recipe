import XCTest
@testable import PickARecipe

/// Ported from Android's web/ServerMountTest.kt, plus the cases the plan adds.
final class ServerMountTests: XCTestCase {
    private let mounted = ServerMount(server: "https://host:8443/recipes")!
    private let root = ServerMount(server: "https://r.example")!

    func testTakesTheOriginAndPrefixFromTheServer() {
        XCTAssertEqual(mounted.origin, "https://host:8443")
        XCTAssertEqual(mounted.prefix, "/recipes")
        XCTAssertEqual(root.prefix, "")
        XCTAssertEqual(ServerMount(server: "https://host:8443/recipes/")?.prefix, "/recipes")
        XCTAssertNil(ServerMount(server: "ftp://host"))
        XCTAssertNil(ServerMount(server: "https://"))
    }

    func testStripsThePrefixOfABridgePathExactlyOnce() {
        XCTAssertEqual(mounted.route(bridgePath: "/recipes/library/3?x=1#y"), "/library/3?x=1#y")
        XCTAssertEqual(mounted.route(bridgePath: "/recipes"), "/")
        XCTAssertEqual(mounted.route(bridgePath: "/recipes/"), "/")
        XCTAssertEqual(mounted.route(bridgePath: "/recipes?q"), "/?q")
        XCTAssertEqual(mounted.route(bridgePath: "/recipes/recipes/library"), "/recipes/library")
        XCTAssertEqual(root.route(bridgePath: "/recipes/1"), "/recipes/1")
    }

    func testAPathOutsideTheMountHasNoRoute() {
        for path in ["/help", "/library", "/recipesX/1", "/recipes/../help", "/recipes/%2E%2e/help",
                     "//evil.example/recipes", "/recipes\\x"] {
            XCTAssertNil(mounted.route(bridgePath: path), path)
        }
        XCTAssertNil(root.route(bridgePath: "relative"))
    }

    func testRefusesBackslashesControlCharactersAndProtocolRelativePaths() {
        for path in ["/a\\b", "/a\u{0}b", "/a\nb", "/a\tb", "/a b", "/a\u{7F}", "//evil.example", "/..//evil.example",
                     "/%2e%2e//evil.example"] {
            XCTAssertNil(root.route(bridgePath: path), path.debugDescription)
        }
    }

    func testResolvesDotSegmentsInsideTheMount() {
        XCTAssertEqual(mounted.route(bridgePath: "/recipes/x/../library"), "/library")
        XCTAssertEqual(mounted.route(bridgePath: "/recipes/x/%2e%2E/library"), "/library")
        XCTAssertEqual(mounted.route(bridgePath: "/recipes/library/."), "/library/")
        XCTAssertEqual(mounted.route(bridgePath: "/recipes/./library/%2e"), "/library/")
        XCTAssertEqual(root.route(bridgePath: "/a//b"), "/a//b")
        XCTAssertEqual(root.route(bridgePath: "/../library"), "/library")
    }

    func testRoutesAnAbsoluteURLOnlyOnTheOriginAndUnderTheMount() {
        func route(_ text: String) -> String? { mounted.route(of: URL(string: text)!) }
        XCTAssertEqual(route("https://host:8443/recipes/library/1?x=2#notes"), "/library/1?x=2")
        XCTAssertEqual(route("https://host:8443/recipes"), "/")
        XCTAssertEqual(route("HTTPS://HOST:8443/recipes/library"), "/library")
        XCTAssertNil(route("https://host:8443/help"))
        XCTAssertNil(route("https://host/recipes/library"))
        XCTAssertNil(route("http://host:8443/recipes/library"))
        XCTAssertNil(route("https://evil.example/recipes/library"))
        XCTAssertNil(route("https://user@host:8443/recipes/library"))
        XCTAssertEqual(root.route(of: URL(string: "https://r.example")!), "/")
        XCTAssertEqual(root.route(of: URL(string: "https://r.example:443/x")!), "/x")
        XCTAssertTrue(mounted.contains(URL(string: "https://host:8443/recipes/x")!))
        XCTAssertFalse(mounted.contains(URL(string: "https://host:8443/x")!))
        let ipv6 = ServerMount(server: "http://[::1]:5006")!
        XCTAssertEqual(ipv6.route(of: URL(string: "http://[::1]:5006/library")!), "/library")
        XCTAssertNil(ipv6.route(of: URL(string: "http://[::1]/library")!))
    }

    func testBuildsBridgePathsAndURLsFromRoutes() {
        XCTAssertEqual(mounted.bridgePath(route: "/library"), "/recipes/library")
        XCTAssertEqual(mounted.url(route: "/library?x=1")?.absoluteString, "https://host:8443/recipes/library?x=1")
        XCTAssertEqual(root.url(route: "/library")?.absoluteString, "https://r.example/library")
        XCTAssertEqual(mounted.route(bridgePath: mounted.bridgePath(route: "/library")), "/library")
    }

    func testAURLThatWouldLeaveTheMountIsNil() {
        XCTAssertNil(mounted.url(route: "/../help"))
        XCTAssertNil(mounted.url(route: "/%2e%2e/help"))
        XCTAssertNil(mounted.url(route: "/x/../../help"))
        XCTAssertNil(mounted.url(route: "/a\\b"))
        XCTAssertEqual(mounted.url(route: "/x/../library")?.absoluteString, "https://host:8443/recipes/library")
        XCTAssertEqual(root.url(route: "/../help")?.absoluteString, "https://r.example/help")
    }

    func testAVisitIsTheSameWhateverItsEncodingOrFragment() {
        XCTAssertTrue(ServerMount.sameVisit("/recipes/a b", "/recipes/a%20b"))
        XCTAssertTrue(ServerMount.sameVisit("/library?q=1#top", "/library?q=1"))
        XCTAssertTrue(ServerMount.sameVisit("/%6Cibrary", "/library"))
        XCTAssertFalse(ServerMount.sameVisit("/library?q=1", "/library?q=2"))
        XCTAssertFalse(ServerMount.sameVisit("/library", "/"))
        XCTAssertFalse(ServerMount.sameVisit("/library?", "/library"))
        // Encoded separators are data, not separators.
        XCTAssertFalse(ServerMount.sameVisit("/l?x=a%26b=c", "/l?x=a&b=c"))
        XCTAssertFalse(ServerMount.sameVisit("/l?x%3Dy", "/l?x=y"))
        XCTAssertFalse(ServerMount.sameVisit("/a%2Fb", "/a/b"))
        XCTAssertFalse(ServerMount.sameVisit("/l%3Fq=1", "/l?q=1"))
        XCTAssertTrue(ServerMount.sameVisit("/l?q=a%20b&r=%E2%9C%93", "/l?q=a b&r=✓"))
    }
}
