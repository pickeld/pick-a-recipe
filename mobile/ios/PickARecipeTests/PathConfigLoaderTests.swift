import XCTest
@testable import PickARecipe

/// Answers from a queue (nil: nothing answered); records each request.
private actor FakeFetcher: PathConfigFetching {
    private(set) var requests: [URLRequest] = []
    private var replies: [PathConfigReply?] = []

    func enqueue(_ reply: PathConfigReply?) { replies.append(reply) }

    func fetch(_ request: URLRequest, limit: Int) async throws -> PathConfigReply? {
        requests.append(request)
        return replies.isEmpty ? nil : replies.removeFirst()
    }
}

private func config(version: String, bridge: Int = 1) -> Data {
    Data(#"""
    {"rules": [], "settings": {"schema": 1, "bridge": \#(bridge), "version": "\#(version)",
     "tabs": [{"id": "library", "root": "/library"}]}}
    """#.utf8)
}

final class PathConfigLoaderTests: XCTestCase {
    private let server = "https://example.com/recipes"
    private let fetcher = FakeFetcher()
    private var directory: URL!
    private var loader: PathConfigLoader!

    override func setUpWithError() throws {
        directory = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        loader = PathConfigLoader(directory: directory, bundled: try PathConfig(data: config(version: "bundled")),
                                  userAgent: "ua", client: fetcher)
    }

    override func tearDownWithError() throws {
        try? FileManager.default.removeItem(at: directory)
    }

    private func load(bridge: Int = 1, server: String? = nil) async -> String? {
        guard case let .ready(config) = await loader.load(server: server ?? self.server, bridge: bridge) else {
            return "incompatible"
        }
        return config.version
    }

    private func ok(_ version: String, etag: String? = nil, bridge: Int = 1) -> PathConfigReply {
        PathConfigReply(status: 200, etag: etag, body: config(version: version, bridge: bridge))
    }

    func testAlwaysSendsTheBridgeLevelUnderTheBase() async throws {
        await fetcher.enqueue(ok("v1"))
        _ = await load(bridge: 2)
        let first = await fetcher.requests.first
        let request = try XCTUnwrap(first)
        XCTAssertEqual(request.url?.absoluteString, "https://example.com/recipes/api/app/path-config?bridge=2")
        XCTAssertEqual(request.value(forHTTPHeaderField: "User-Agent"), "ua")
        XCTAssertNil(request.value(forHTTPHeaderField: "If-None-Match"))
    }

    func testCachesWithTheETagThenUsesTheCacheOnA304() async {
        await fetcher.enqueue(ok("v1", etag: "\"e1\""))
        let first = await load()
        XCTAssertEqual(first, "v1")
        await fetcher.enqueue(PathConfigReply(status: 304, etag: "\"e1\"", body: Data()))
        let second = await load()
        XCTAssertEqual(second, "v1")
        let sent = await fetcher.requests.last?.value(forHTTPHeaderField: "If-None-Match")
        XCTAssertEqual(sent, "\"e1\"")
    }

    func testFailuresFallBackToTheCacheThenTheBundledCopy() async {
        let failures: [PathConfigReply?] = [
            PathConfigReply(status: 503, etag: nil, body: Data(#"{"error": "app contract unavailable"}"#.utf8)),
            nil,  // offline
            PathConfigReply(status: 200, etag: "\"bad\"", body: Data("<html>".utf8)),
            PathConfigReply(status: 302, etag: nil, body: Data()),  // a refused redirect
            PathConfigReply(status: 304, etag: nil, body: Data()),  // nothing cached to revalidate
        ]
        for failure in failures {
            await fetcher.enqueue(failure)
            let version = await load()
            XCTAssertEqual(version, "bundled", "\(String(describing: failure?.status))")
        }
        await fetcher.enqueue(ok("v1", etag: "\"e1\""))
        _ = await load()
        for failure in failures.dropLast() {
            await fetcher.enqueue(failure)
            let version = await load()
            XCTAssertEqual(version, "v1", "\(String(describing: failure?.status))")
        }
    }

    func testTheCacheIsPerServer() async {
        await fetcher.enqueue(ok("v1"))
        _ = await load()
        let other = await load(server: "https://other.example")
        XCTAssertEqual(other, "bundled")
        let again = await load()
        XCTAssertEqual(again, "v1")
    }

    func testAcceptsALowerServedLevelButNotAHigherOne() async {
        await fetcher.enqueue(ok("old-server", bridge: 1))
        let lower = await load(bridge: 2)
        XCTAssertEqual(lower, "old-server")
        await fetcher.enqueue(ok("too-new", bridge: 3))
        let higher = await load(bridge: 2)
        XCTAssertEqual(higher, "old-server")
        // A copy cached at a level this build no longer speaks is not used either.
        await fetcher.enqueue(nil)
        let downgraded = await load(bridge: 0)
        XCTAssertEqual(downgraded, "bundled")
    }

    /// A newer schema is a breaking change: never hidden behind the cached rules.
    func testAnUnknownSchemaIsIncompatibleEvenWithACache() async {
        await fetcher.enqueue(ok("v1"))
        _ = await load()
        let newer = Data(#"{"rules": [], "settings": {"schema": 2, "bridge": 1, "tabs": []}}"#.utf8)
        await fetcher.enqueue(PathConfigReply(status: 200, etag: "\"e2\"", body: newer))
        let version = await load()
        XCTAssertEqual(version, "incompatible")
        // Nothing was cached from it: offline, the last good copy is still used.
        await fetcher.enqueue(nil)
        let offline = await load()
        XCTAssertEqual(offline, "v1")
    }

    func testAnOversizedBodyFallsBack() async {
        var body = config(version: "huge")
        body.append(Data(repeating: 0x20, count: PathConfigLoader.maxBodyBytes))
        await fetcher.enqueue(PathConfigReply(status: 200, etag: nil, body: body))
        let version = await load()
        XCTAssertEqual(version, "bundled")
    }
}
