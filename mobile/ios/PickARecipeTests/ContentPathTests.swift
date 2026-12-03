import XCTest
@testable import PickARecipe

/// The vectors of Android's WebSessionHandoffTest and of tests/test_mobile_web_session.py,
/// which exercise `_safe_next` in ui/app.py.
final class ContentPathTests: XCTestCase {
    func testKeepsSameOriginContentPathsWhole() {
        for path in ["/", "/library/1?x=1#top", "/library?x=1#y", "/a+b", "/library/ספר", "/a%2e%2e", "/apiary/logout",
                     "/library/%E2%9C%93"] {
            XCTAssertEqual(ContentPath.safeNext(path), path, path)
        }
    }

    func testEverythingElseLandsOnTheRoot() {
        let android = ["", "library", "//evil", "https://evil.example/", "/auth/app-session?code=x", "/API/x",
                       "/socket.io/", "/logout", "/%2f%2fevil", "/a%5Cb", "/a/../logout", "/%2e%2e/x", "/x y", "/x\\y",
                       "/x\u{0}", "/x\u{200E}", "/x%00", "/x%zz"]
        let server = ["//evil", "/\\evil", "\\/evil", "https://evil", "javascript:alert(1)", "/%2F%2Fevil", "/%2f%2fevil",
                      "/%5Cevil", "/%09/evil", "/\tevil", "/x\n/evil", "\t/evil", "/logout", "/logout/",
                      "/auth/app-session?x", "/api/me", "/API/me", "/socket.io/", "/./api", "/a/../api", "/%2e%2e/api",
                      "/x?\nq", "", "library"]
        for path in android + server + ["/x\u{2028}", "/x\u{E000}", "/x%E2%80%8B", "/%61pi/x", "/x%C3"] {
            XCTAssertEqual(ContentPath.safeNext(path), "/", path.debugDescription)
        }
    }

    func testContentPathIsRelativeToTheBase() {
        let server = "https://example.com/recipes"
        func content(_ text: String) -> String? { ContentPath.contentPath(server: server, url: URL(string: text)!) }
        XCTAssertEqual(content("https://example.com/recipes/library/1?x=2#n"), "/library/1?x=2")
        XCTAssertEqual(content("https://example.com/recipes"), "/")
        XCTAssertEqual(content("https://EXAMPLE.com:443/recipes/a%20b"), "/a%20b")
        XCTAssertNil(content("https://example.com/recipesx/1"))
        XCTAssertNil(content("http://example.com/recipes/1"))
        XCTAssertNil(content("https://example.com:8443/recipes/1"))
        XCTAssertNil(content("https://user@example.com/recipes/1"))
    }

    /// #147: `/%61uth` and `//auth` reached `/auth` past Android's encoded-path checks.
    func testRoutesDecodeAsFlaskDoes() {
        let server = "https://example.com/recipes"
        func route(_ path: String) -> ContentPath.Route {
            ContentPath.routeOf(server: server, url: URL(string: "https://example.com" + path)!)
        }
        XCTAssertEqual(route("/recipes/%61uth/x"), .path("/auth/x"))
        XCTAssertEqual(route("/recipes//auth"), .path("/auth"))
        XCTAssertEqual(route("/%72ecipes/%6Cogout"), .path("/logout"))
        XCTAssertEqual(route("/recipes"), .path("/"))
        XCTAssertEqual(route("/recipes/a%2Fb"), .unsafe("/a/b"))
        XCTAssertEqual(route("/recipes/library%5C..%5Clogout"), .unsafe("/logout"))
        // Dot segments resolve, encoded or not, as the request would be sent.
        XCTAssertEqual(route("/recipes/x/../logout"), .unsafe("/logout"))
        XCTAssertEqual(route("/recipes/x/%2E%2E/auth"), .unsafe("/auth"))
        XCTAssertEqual(route("/recipes/%2E%2E/auth"), .elsewhere)
        XCTAssertEqual(route("/recipes/./library"), .unsafe("/library"))
        XCTAssertEqual(route("/other"), .elsewhere)
        XCTAssertEqual(route("/recipes%2F..%2Fother"), .elsewhere)
        XCTAssertEqual(ContentPath.routeOf(server: server, url: URL(string: "https://evil.example/recipes/x")!), .elsewhere)
        // The query is apart before decoding; a decoded `?` belongs to the path.
        XCTAssertEqual(route("/recipes/logout?all=1"), .path("/logout"))
        XCTAssertEqual(route("/recipes/logout%3Fnotes"), .path("/logout?notes"))
        XCTAssertFalse(ContentPath.isUnder("/logout?notes", "/logout"))
        XCTAssertTrue(ContentPath.isUnder("/logout", "/logout"))
        XCTAssertTrue(ContentPath.isUnder("/logout/x", "/logout"))
        XCTAssertFalse(ContentPath.isUnder("/logoutx", "/logout"))
    }
}
