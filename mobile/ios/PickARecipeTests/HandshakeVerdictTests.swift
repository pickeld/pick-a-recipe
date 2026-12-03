import XCTest
@testable import PickARecipe

final class HandshakeVerdictTests: XCTestCase {
    /// contracts/fixtures/handshake.v1.json, bundled by project.yml.
    private static let fixture: Data = {
        let bundle = Bundle(for: HandshakeVerdictTests.self)
        guard let url = bundle.url(forResource: "handshake.v1", withExtension: "json"),
              let data = try? Data(contentsOf: url) else { fatalError("handshake.v1.json is not bundled") }
        return data
    }()

    private func body(_ edit: (inout [String: Any]) -> Void = { _ in }) -> Data {
        var json = try! JSONSerialization.jsonObject(with: Self.fixture) as! [String: Any]
        edit(&json)
        return try! JSONSerialization.data(withJSONObject: json)
    }

    private func verdict(_ body: Data, status: Int = 200, build: Int = 2612003) -> ServerVerdict {
        HandshakeCheck.verdict(status: status, body: body, baseURL: "https://example.com", appBuild: build)
    }

    func testFixtureIsReady() throws {
        guard case let .ready(connection) = verdict(body()) else { return XCTFail("not ready") }
        XCTAssertEqual(connection.baseURL, "https://example.com")
        XCTAssertEqual(connection.bridgeLevel, 1)
        XCTAssertEqual(connection.handshake.webBuild, "3f9a1c0e7b2d4a68")
        XCTAssertEqual(connection.handshake.pathConfigVersion.count, 64)
        XCTAssertEqual(connection.handshake.features["local_auth"], .bool(true))
    }

    func testStatusComesFirst() {
        XCTAssertEqual(verdict(Data(), status: 404), .serverTooOld)
        XCTAssertEqual(verdict(Data(#"{"error":"Not found"}"#.utf8), status: 404), .serverTooOld)
        XCTAssertEqual(verdict(body(), status: 404), .serverTooOld)
        XCTAssertNotEqual(verdict(body(), status: 201), .notPickARecipe)
        for status in [301, 302, 401, 403, 500, 503] {
            XCTAssertEqual(verdict(body(), status: status), .unreachable(.network), "\(status)")
        }
        XCTAssertEqual(verdict(Data(), status: 204), .notPickARecipe)
    }

    func testInvalidPayloads() {
        let invalid: [Data] = [
            Data(), Data("<html>Sign in</html>".utf8), Data("[]".utf8),
            body { $0["schema"] = 0 }, body { $0["schema"] = nil }, body { $0["schema"] = "1" },
            body { $0["web_build"] = "" }, body { $0["web_build"] = 7 }, body { $0["path_config_version"] = nil },
            body { $0["bridge_api"] = ["min": -1, "max": 1] }, body { $0["bridge_api"] = ["min": 2, "max": 1] },
            body { $0["bridge_api"] = ["min": 1] }, body { $0["min_app_build"] = ["ios": -1, "android": 0] },
            body { $0["min_app_build"] = ["ios": 1.5, "android": 0] }, body { $0["features"] = [true] },
        ]
        for data in invalid {
            XCTAssertEqual(verdict(data), .notPickARecipe, String(decoding: data, as: UTF8.self))
        }
    }

    func testNewerSchemaNeedsAppUpdate() {
        XCTAssertEqual(verdict(body { $0["schema"] = 2 }), .appTooOld)
        XCTAssertEqual(verdict(Data(#"{"schema": 3}"#.utf8)), .appTooOld)
        XCTAssertEqual(verdict(body { $0["schema"] = 2 }, status: 404), .serverTooOld)
    }

    func testUnknownKeysAndFeatureValuesAreKept() throws {
        let data = body {
            $0["server_version"] = "26.12.03"
            $0["later"] = ["nested": [1, 2]]
            $0["features"] = ["oidc": false, "limit": 5, "name": "x", "list": [true], "none": NSNull()]
        }
        guard case let .ready(connection) = verdict(data) else { return XCTFail("not ready") }
        XCTAssertEqual(connection.handshake.features, [
            "oidc": .bool(false), "limit": .number(5), "name": .string("x"), "list": .array([.bool(true)]), "none": .null,
        ])
    }

    func testMinimumBuildBeforeBridge() {
        let needs = { (build: Int) in self.body { $0["min_app_build"] = ["ios": build, "android": 99_999_999] } }
        XCTAssertEqual(verdict(needs(2612003), build: 2612003).isReady, true)
        XCTAssertEqual(verdict(needs(2612004), build: 2612003), .appTooOld)
        let both = body {
            $0["min_app_build"] = ["ios": 2612004, "android": 0]
            $0["bridge_api"] = ["min": 2, "max": 3]
        }
        XCTAssertEqual(verdict(both, build: 2612003), .appTooOld)
    }

    func testBridgeOverlap() {
        XCTAssertEqual(HandshakeCheck.bridgeLevel(server: .init(min: 1, max: 5)), 1)
        XCTAssertNil(HandshakeCheck.bridgeLevel(server: .init(min: 2, max: 3)))
        XCTAssertEqual(verdict(body { $0["bridge_api"] = ["min": 2, "max": 3] }), .appTooOld)
    }

    func testServerBelowOurBridgeIsTooOld() {
        // As on Android: a valid reply whose highest level is below ours.
        XCTAssertEqual(verdict(body { $0["bridge_api"] = ["min": 0, "max": 0] }), .serverTooOld)
        guard case let .ready(connection) = verdict(body { $0["bridge_api"] = ["min": 0, "max": 1] }) else {
            return XCTFail("not ready")
        }
        XCTAssertEqual(connection.bridgeLevel, 1)
    }

    func testOversizedBodyIsNotRecognized() {
        var padded = body()
        padded.append(Data(repeating: 0x20, count: HandshakeCheck.maxBodyBytes))
        XCTAssertEqual(verdict(padded), .notPickARecipe)
    }

    func testAppBuild() {
        XCTAssertEqual(HandshakeCheck.appBuild("26120302"), 26120302)
        XCTAssertEqual(HandshakeCheck.appBuild("1"), 1)
        for bad in [nil, "", "0", "-1", "1.0", " 1", "١", "99999999999999999999"] as [String?] {
            XCTAssertNil(HandshakeCheck.appBuild(bad), bad.debugDescription)
        }
    }

    private func run(_ client: StubClient, base: String = "https://example.com", build: String = "1",
                     probe: StubProbe = StubProbe(denied: false)) async -> ServerVerdict? {
        await HandshakeCheck.run(baseURL: base, bundleVersion: build, client: client, probe: probe)
    }

    func testRunReportsTransportAndPackaging() async {
        let unreachable: [(URLError.Code, ServerVerdict)] = [
            (.serverCertificateUntrusted, .unreachable(.tls)), (.secureConnectionFailed, .unreachable(.tls)),
            (.timedOut, .unreachable(.network)), (.cannotFindHost, .unreachable(.network)),
        ]
        for (code, expected) in unreachable {
            let result = await run(StubClient(outcome: .failed(code)))
            XCTAssertEqual(result, expected, "\(code)")
        }
        let notHTTP = await run(StubClient(outcome: .notHTTP))
        XCTAssertEqual(notHTTP, .notPickARecipe)
        let badBuild = StubClient(outcome: .notHTTP)
        let invalid = await run(badBuild, build: "0")
        XCTAssertEqual(invalid, .invalidAppBuild)
        XCTAssertEqual(badBuild.requests.value, [], "no request without a valid build")
        let cancelled = await run(StubClient(outcome: nil))
        XCTAssertNil(cancelled)
    }

    func testOnlyAPositiveDenialSuggestsSettings() async {
        let denied = StubProbe(denied: true)
        let timedOut = await run(StubClient(outcome: .failed(.timedOut)), base: "http://[::1]:5006", probe: denied)
        XCTAssertEqual(timedOut, .localNetworkDenied)
        let noHost = await run(StubClient(outcome: .failed(.cannotFindHost)), base: "https://nas.local", probe: denied)
        XCTAssertEqual(noHost, .localNetworkDenied)
        XCTAssertEqual(denied.calls.value, ["::1:5006", "nas.local:443"])

        let inconclusive = await run(StubClient(outcome: .failed(.timedOut)))
        XCTAssertEqual(inconclusive, .unreachable(.network))
        let tlsProbe = StubProbe(denied: true)
        let tls = await run(StubClient(outcome: .failed(.serverCertificateUntrusted)), probe: tlsProbe)
        XCTAssertEqual(tls, .unreachable(.tls))
        let other = await run(StubClient(outcome: .failed(.unknown)), probe: tlsProbe)
        XCTAssertEqual(other, .unreachable(.network))
        XCTAssertEqual(tlsProbe.calls.value, [], "no probe after a TLS or unrelated failure")
    }

    func testRunAsksTheExactEndpoint() async {
        let client = StubClient(outcome: .response(status: 200, body: body()))
        let result = await run(client, base: "https://example.com/recipes", build: "26120302")
        XCTAssertEqual(result?.isReady, true)
        XCTAssertEqual(client.requests.value, [
            .init(url: "https://example.com/recipes/api/app/handshake",
                  userAgent: "PickARecipeApp/26120302 (ios; bridge 1)"),
        ])
    }
}

private final class StubClient: HandshakeClient {
    struct Request: Equatable { let url: String; let userAgent: String }
    let outcome: HandshakeOutcome?
    let requests = Locked<[Request]>([])

    init(outcome: HandshakeOutcome?) { self.outcome = outcome }

    func fetch(_ url: URL, userAgent: String) async throws -> HandshakeOutcome {
        requests.mutate { $0.append(Request(url: url.absoluteString, userAgent: userAgent)) }
        guard let outcome else { throw CancellationError() }
        return outcome
    }
}

private final class StubProbe: LocalNetworkProbing {
    let denied: Bool
    let calls = Locked<[String]>([])

    init(denied: Bool) { self.denied = denied }

    func isDenied(host: String, port: Int) async -> Bool {
        calls.mutate { $0.append("\(host):\(port)") }
        return denied
    }
}

private final class Locked<Value: Sendable>: @unchecked Sendable {
    private let lock = NSLock()
    private var stored: Value
    init(_ value: Value) { stored = value }
    var value: Value { lock.withLock { stored } }
    func mutate(_ body: (inout Value) -> Void) { lock.withLock { body(&stored) } }
}

private extension ServerVerdict {
    var isReady: Bool { if case .ready = self { true } else { false } }
}
