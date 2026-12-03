import XCTest
@testable import PickARecipe

final class BridgeCodecTests: XCTestCase {
    private func envelope(id: Any = "a-1", component: Any = "toast", event: Any = "show", v: Any = 1,
                          url: Any = "https://r.example/") -> [String: Any] {
        ["id": id, "component": component, "event": event,
         "data": ["message": "Hi", "kind": "info", "key": "k", "metadata": ["url": url, "v": v]] as [String: Any]]
    }

    func testDecodesTheEnvelope() throws {
        let decoded = try XCTUnwrap(BridgeCodec.decode(envelope()))
        XCTAssertEqual(decoded.id, "a-1")
        XCTAssertEqual(decoded.component, "toast")
        XCTAssertEqual(decoded.event, "show")
        XCTAssertEqual(decoded.url, "https://r.example/")
        XCTAssertEqual(decoded.v, 1)
        XCTAssertEqual(decoded.string("message"), "Hi")
        XCTAssertNil(decoded.string("absent"))
        XCTAssertNotNil(BridgeCodec.decode(envelope(url: "")))
    }

    /// #155: an iframe's ArrayBuffer crashed Android. Here any non-dictionary is nil.
    func testRefusesMalformedEnvelopes() {
        let bodies: [Any] = [
            "{}", 7, [1, 2], Data([0, 1]), NSNull(),
            envelope(id: ""), envelope(id: 1), envelope(component: ""), envelope(component: true),
            envelope(event: ""), envelope(event: NSNull()),
            envelope(v: true), envelope(v: false), envelope(v: "1"), envelope(v: 0), envelope(v: -1), envelope(v: 1.5),
            envelope(v: Double.nan), envelope(url: 3),
            ["id": "a", "component": "toast", "event": "show", "data": "x"],
            ["id": "a", "component": "toast", "event": "show", "data": [:] as [String: Any]] as [String: Any],
            ["id": "a", "component": "toast", "event": "show", "data": ["metadata": ["v": 1]]] as [String: Any],
        ]
        for (index, body) in bodies.enumerated() {
            XCTAssertNil(BridgeCodec.decode(body), "case \(index)")
        }
    }

    func testAcceptsALevelAboveTheApps() {
        XCTAssertEqual(BridgeCodec.decode(envelope(v: AppBridge.levels.upperBound + 5))?.v, AppBridge.levels.upperBound + 5)
        XCTAssertEqual(BridgeCodec.decode(envelope(v: 2.0))?.v, 2)
    }

    func testRepliesEchoIdComponentAndEvent() throws {
        let request = try XCTUnwrap(BridgeCodec.decode(envelope()))
        let reply = BridgeCodec.reply(to: request, data: ["ok": true], url: "https://r.example/x", v: 1)
        XCTAssertEqual(reply["id"] as? String, "a-1")
        XCTAssertEqual(reply["component"] as? String, "toast")
        XCTAssertEqual(reply["event"] as? String, "show")
        let data = try XCTUnwrap(reply["data"] as? [String: Any])
        XCTAssertEqual(data["ok"] as? Bool, true)
        let metadata = try XCTUnwrap(data["metadata"] as? [String: Any])
        XCTAssertEqual(metadata["url"] as? String, "https://r.example/x")
        XCTAssertEqual(metadata["v"] as? Int, 1)
        XCTAssertTrue(JSONSerialization.isValidJSONObject(reply))
    }

    func testRootRepliesSayWhetherTheEventIsHandled() throws {
        let request = try XCTUnwrap(BridgeCodec.decode(envelope(component: "app", event: "visitProposed")))
        let handled = try XCTUnwrap(BridgeCodec.rootReply(request, handled: true, v: 1)["data"] as? [String: Any])
        XCTAssertEqual(Set(handled.keys), ["metadata"])
        let unknown = try XCTUnwrap(BridgeCodec.rootReply(request, handled: false, v: 1)["data"] as? [String: Any])
        XCTAssertEqual(unknown["error"] as? String, "unsupported")
        XCTAssertEqual((unknown["metadata"] as? [String: Any])?["url"] as? String, "https://r.example/")
    }

    func testScriptsPassValuesAsArgumentsNeverInTheSource() throws {
        let hostile = "\"); alert(1); (\"\u{2028}"
        let emit = BridgeCodec.emit("navigate", data: ["path": hostile], url: "https://r.example/", v: 1)
        XCTAssertEqual(emit.source, "window.__par&&window.__par.emit(n,d)")
        XCTAssertEqual(emit.arguments["n"] as? String, "navigate")
        XCTAssertEqual((emit.arguments["d"] as? [String: Any])?["path"] as? String, hostile)
        let receive = BridgeCodec.receive(["id": hostile])
        XCTAssertEqual(receive.source, "window.__par&&window.__par.receive(m)")
        XCTAssertFalse(receive.source.contains("alert"))
        XCTAssertEqual((receive.arguments["m"] as? [String: Any])?["id"] as? String, hostile)
    }

    func testOnlyTheMainFrameOfTheExactOriginIsAccepted() throws {
        let server = try XCTUnwrap(Origin(string: "https://r.example/recipes"))
        XCTAssertTrue(BridgeCodec.accepts(isMainFrame: true, origin: Origin(scheme: "https", host: "R.example", port: 0),
                                          server: server))
        XCTAssertFalse(BridgeCodec.accepts(isMainFrame: false, origin: server, server: server))
        XCTAssertFalse(BridgeCodec.accepts(isMainFrame: true, origin: nil, server: server))
        XCTAssertFalse(BridgeCodec.accepts(isMainFrame: true, origin: Origin(string: "http://r.example"), server: server))
        XCTAssertFalse(BridgeCodec.accepts(isMainFrame: true, origin: Origin(string: "https://r.example:8443"),
                                           server: server))
        XCTAssertFalse(BridgeCodec.accepts(isMainFrame: true, origin: Origin(string: "https://evil.r.example"),
                                           server: server))
    }

    func testOriginsUseDefaultPortsAndLowercase() {
        XCTAssertEqual(Origin(string: "https://R.example:443/path?q"), Origin(scheme: "https", host: "r.example", port: nil))
        XCTAssertEqual(Origin(string: "http://r.example")?.port, 80)
        XCTAssertEqual(Origin(scheme: "HTTPS", host: "r.example", port: 0)?.port, 443)
        XCTAssertEqual(Origin(string: "http://10.0.2.2:5006/")?.port, 5006)
        XCTAssertEqual(Origin(string: "http://[::1]:5006"), Origin(scheme: "http", host: "::1", port: 5006))
        XCTAssertNotEqual(Origin(string: "http://r.example:443"), Origin(string: "https://r.example"))
        XCTAssertNil(Origin(string: "https://r.example:0"))
        XCTAssertNil(Origin(string: "http://r.example:0/x"))
        XCTAssertNil(Origin(string: "https://user@r.example"))
        XCTAssertNil(Origin(string: "https://user:pw@r.example"))
        XCTAssertNil(Origin(string: "file:///etc/hosts"))
        XCTAssertNil(Origin(string: "null"))
        XCTAssertNil(Origin(scheme: "https", host: "", port: nil))
    }

    func testUserAgentKeepsWebKitsDefaultAndMatchesTheWebPattern() throws {
        // APP_UA_PATTERN in ui/frontend/src/lib/native/app-mode.ts.
        let pattern = /\bPickARecipeApp\/(\d+(?:\.\d+)*) \((ios|android); bridge (\d+)\)/
        let name = AppUserAgent.applicationName(default: "Mobile/15E148", build: 42, bridge: 1)
        XCTAssertEqual(name, "Mobile/15E148 PickARecipeApp/42 (ios; bridge 1)")
        let stock = "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) "
        let match = try XCTUnwrap((stock + name).firstMatch(of: pattern))
        XCTAssertEqual([String(match.1), String(match.2), String(match.3)], ["42", "ios", "1"])
        XCTAssertEqual(AppUserAgent.applicationName(default: nil, build: 7, bridge: 1),
                       "Mobile/15E148 PickARecipeApp/7 (ios; bridge 1)")
        XCTAssertEqual(AppUserAgent.applicationName(default: " ", build: 7, bridge: 1),
                       "Mobile/15E148 PickARecipeApp/7 (ios; bridge 1)")
    }

    func testTheHandshakeSpeaksTheAppsLevels() {
        XCTAssertEqual(HandshakeCheck.bridgeLevels, AppBridge.levels)
        XCTAssertEqual(AppBridge.levels, 1...1)
    }
}
