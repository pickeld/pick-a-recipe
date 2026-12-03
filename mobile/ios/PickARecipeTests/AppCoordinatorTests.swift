import UIKit
import XCTest
@testable import PickARecipe

private struct FixtureHandshake: HandshakeClient {
    let outcome: HandshakeOutcome

    func fetch(_ url: URL, userAgent: String) async throws -> HandshakeOutcome { outcome }
}

private struct NoProbe: LocalNetworkProbing {
    func isDenied(host: String, port: Int) async -> Bool { false }
}

private final class MemoryValues: KeyValueStore {
    var values: [String: String] = [:]
    func string(forKey key: String) -> String? { values[key] }
    func set(_ value: String, forKey key: String) { values[key] = value }
    func removeValue(forKey key: String) { values[key] = nil }
}

/// contracts/fixtures/handshake.v1.json with its features replaced.
private func handshake(_ features: [String: Bool]) -> Data {
    let bundle = Bundle(for: AppCoordinatorTests.self)
    guard let url = bundle.url(forResource: "handshake.v1", withExtension: "json"),
          let data = try? Data(contentsOf: url),
          var json = try? JSONSerialization.jsonObject(with: data) as? [String: Any] else {
        fatalError("handshake.v1.json is not bundled")
    }
    json["features"] = features
    return try! JSONSerialization.data(withJSONObject: json)
}

@MainActor
private final class CoordinatorHarness {
    let flowParts = FlowHarness()
    let window = UIWindow(frame: CGRect(x: 0, y: 0, width: 390, height: 844))
    let values = MemoryValues()
    let coordinator: AppCoordinator

    init(features: [String: Bool] = ["mobile_auth": true, "local_auth": true, "oidc": false],
         handshakeOutcome: HandshakeOutcome? = nil) {
        values.values[ServerStore.key] = rootServer
        let outcome = handshakeOutcome ?? .response(status: 200, body: handshake(features))
        coordinator = AppCoordinator(window: window, store: ServerStore(store: values),
                                     client: FixtureHandshake(outcome: outcome), probe: NoProbe(),
                                     sessions: flowParts.manager, api: flowParts.api, browser: flowParts.browser)
    }

    var root: UIViewController? { window.rootViewController }
}

final class AppCoordinatorTests: XCTestCase {
    @MainActor
    func testAPassingHandshakeCarriesThroughToSignIn() async {
        let h = CoordinatorHarness()
        h.coordinator.start()
        await until { h.root is SignInViewController }
        XCTAssertEqual(h.coordinator.flow.state, form())
    }

    @MainActor
    func testAnOIDCOnlyServerOffersOnlyTheBrowser() async {
        let h = CoordinatorHarness(features: ["mobile_auth": true, "local_auth": false, "oidc": true])
        h.coordinator.start()
        await until { h.root is SignInViewController }
        XCTAssertEqual(h.coordinator.flow.state, .form(SignInForm(password: false, sso: true)))
    }

    @MainActor
    func testAServerWithNeitherMethodIsBlocked() async {
        let h = CoordinatorHarness(features: ["mobile_auth": true, "local_auth": false, "oidc": false])
        h.coordinator.start()
        await until { (h.root as? ServerStatusViewController)?.status == .noAuthMethods }
    }

    @MainActor
    func testChangeServerSignsOutBeforeTheAddressGoes() async throws {
        let h = CoordinatorHarness()
        try await h.flowParts.storeSession(rootServer)
        await h.flowParts.api.enqueueMe(.success(alice))
        h.coordinator.start()
        await until { h.root is SignedInViewController }

        var asked = 0
        h.coordinator.confirmServerChange = {
            asked += 1
            return asked > 1
        }
        h.coordinator.handle(.change)
        await until { asked == 1 }
        try await Task.sleep(for: .milliseconds(50))
        XCTAssertTrue(h.root is SignedInViewController, "Cancel keeps the server and the session")
        XCTAssertEqual(h.values.values[ServerStore.key], rootServer)

        h.coordinator.handle(.change)
        await until { h.root is ServerPickerViewController }
        XCTAssertNil(h.values.values[ServerStore.key])
        let loggedOut = await h.flowParts.sessionAuth.loggedOut
        XCTAssertEqual(loggedOut, ["\(rootServer) SYNTHETIC-r1"])
        let session = await h.flowParts.session
        XCTAssertNil(session)
    }

    @MainActor
    func testChangeServerAsksAboutAStoredSessionTheHandshakeNeverReached() async throws {
        let h = CoordinatorHarness(handshakeOutcome: .failed(.badServerResponse))
        try await h.flowParts.storeSession(rootServer)
        h.coordinator.start()
        await until { ((h.root as? ServerStatusViewController)?.status).map { $0 != .checking } ?? false }

        var asked = 0
        h.coordinator.confirmServerChange = {
            asked += 1
            return false
        }
        h.coordinator.handle(.change)
        await until { asked == 1 }
        await until { !h.coordinator.isChanging }
        XCTAssertEqual(h.values.values[ServerStore.key], rootServer, "Cancel keeps the address")
        let session = await h.flowParts.session
        XCTAssertNotNil(session, "and the Keychain session")
        let loggedOut = await h.flowParts.sessionAuth.loggedOut
        XCTAssertEqual(loggedOut, [])
    }

    @MainActor
    func testReplacingTheScreenUnderTheQuestionAnswersCancel() async throws {
        let h = CoordinatorHarness()
        h.window.makeKeyAndVisible()
        let gate = Gate()
        try await h.flowParts.storeSession(rootServer)
        await h.flowParts.api.enqueueMe(.success(alice))
        await h.flowParts.api.setBeforeMe { await gate.wait() }
        h.coordinator.start()
        await until { (h.root as? ServerStatusViewController)?.status == .verifyingSession }

        h.coordinator.handle(.change)
        await until { h.coordinator.isAsking }
        await gate.release()
        await until { h.root is SignedInViewController }
        await until { !h.coordinator.isChanging }
        XCTAssertFalse(h.coordinator.isAsking)
        XCTAssertEqual(h.values.values[ServerStore.key], rootServer)
        let session = await h.flowParts.session
        XCTAssertNotNil(session)

        var asked = 0
        h.coordinator.confirmServerChange = {
            asked += 1
            return false
        }
        h.coordinator.handle(.change)
        await until { asked == 1 }
    }
}
