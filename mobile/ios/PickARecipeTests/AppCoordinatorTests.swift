import UIKit
import XCTest
@testable import PickARecipe

private struct FixtureHandshake: HandshakeClient {
    let body: Data

    func fetch(_ url: URL, userAgent: String) async throws -> HandshakeOutcome { .response(status: 200, body: body) }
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

    init(features: [String: Bool] = ["mobile_auth": true, "local_auth": true, "oidc": false]) {
        values.values[ServerStore.key] = rootServer
        coordinator = AppCoordinator(window: window, store: ServerStore(store: values),
                                     client: FixtureHandshake(body: handshake(features)), probe: NoProbe(),
                                     sessions: flowParts.manager, api: flowParts.api)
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
    func testAnOIDCOnlyServerIsBlockedUntilBrowserSignIn() async {
        let h = CoordinatorHarness(features: ["mobile_auth": true, "local_auth": false, "oidc": true])
        h.coordinator.start()
        await until { (h.root as? ServerStatusViewController)?.status == .noAuthMethods }
    }

    @MainActor
    func testChangeServerClearsTheAddressAndShowsThePicker() async {
        let h = CoordinatorHarness()
        h.coordinator.start()
        await until { h.root is SignInViewController }
        h.coordinator.handle(.change)
        XCTAssertTrue(h.root is ServerPickerViewController)
        XCTAssertNil(h.values.values[ServerStore.key])
    }
}
