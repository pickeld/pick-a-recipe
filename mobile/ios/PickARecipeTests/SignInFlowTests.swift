import XCTest
@testable import PickARecipe

final class SignInFlowTests: XCTestCase {
    func testOnlyAJSONTrueTurnsAFlagOn() {
        let options = AuthOptions(features: ["mobile_auth": .string("true"), "local_auth": .number(1), "oidc": .null])
        XCTAssertEqual(options, AuthOptions(mobileAuth: false, localAuth: false, oidc: false))
        XCTAssertEqual(AuthOptions(features: [:]), options)
    }

    @MainActor
    func testFlagsChooseTheControlsAndGateEveryAuthCall() async throws {
        let h = FlowHarness()
        try await h.storeSession()
        h.flow.start(connection(mobile: false))
        XCTAssertEqual(h.flow.state, .blocked(.mobileAuthUnavailable))
        h.flow.start(connection(local: false, oidc: false))
        XCTAssertEqual(h.flow.state, .blocked(.noMethods))
        try await Task.sleep(for: .milliseconds(50))
        let gated = await h.api.meCalls
        XCTAssertEqual(gated, 0, "no auth traffic until a method is offered")
        let kept = await h.session
        XCTAssertNil(kept, "nothing loaded yet")

        // No browser sign-in yet, so an OIDC-only server shows no dead SSO button.
        await h.api.enqueueMe(.failure(.transport))
        h.flow.start(connection(local: false, oidc: true))
        await until {
            let calls = await h.api.meCalls
            return calls == 1 && h.flow.state == .blocked(.noMethods)
        }
        h.flow.start(connection())
        await until { h.flow.state == form(problem: .restoreFailed, canRetry: true) }
    }

    @MainActor
    func testARepeatedHandshakeRendersItsStateAgain() {
        let h = FlowHarness()
        var rendered: [SignInState] = []
        h.flow.onChange = { rendered.append($0) }
        h.flow.start(connection(mobile: false))
        h.flow.start(connection(mobile: false))
        XCTAssertEqual(rendered, [.blocked(.mobileAuthUnavailable), .blocked(.mobileAuthUnavailable)])
    }

    @MainActor
    func testRestoreConfirmsAStoredPairWithMe() async throws {
        let h = FlowHarness()
        try await h.storeSession()
        await h.api.enqueueMe(.success(alice))
        h.flow.start(connection())
        await until { h.flow.state == .signedIn(username: "alice") }
    }

    @MainActor
    func testATransientRestoreFailureKeepsThePairAndRetryRestores() async throws {
        let h = FlowHarness()
        try await h.storeSession()
        h.flow.start(connection())
        await until { h.flow.state == form(problem: .restoreFailed, canRetry: true) }
        let kept = await h.session
        XCTAssertEqual(kept?.pair, pair1)

        await h.api.enqueueMe(.success(alice))
        h.flow.retry()
        await until { h.flow.state == .signedIn(username: "alice") }
        let calls = await h.api.meCalls
        XCTAssertEqual(calls, 2)
    }

    @MainActor
    func testARefusedRefreshDuringRestoreGoesToSignInWithoutRetry() async throws {
        let h = FlowHarness()
        try await h.storeSession()
        // What AuthorizedClient does on a refused refresh: a local clear, no logout.
        let manager = h.manager
        await h.api.setBeforeMe { _ = try? await manager.signOut(remote: false) }
        h.flow.start(connection())
        await until { h.flow.state == form() }
        let session = await h.session
        XCTAssertNil(session)
        let loggedOut = await h.sessionAuth.loggedOut
        XCTAssertEqual(loggedOut, [])
    }

    @MainActor
    func testAnotherServersPairIsEndedThereAndNeverChecked() async throws {
        let h = FlowHarness()
        try await h.storeSession(serverB)
        h.flow.start(connection())
        await until { h.flow.state == form() }
        let loggedOut = await h.sessionAuth.loggedOut
        XCTAssertEqual(loggedOut, ["\(serverB) SYNTHETIC-r1"])
        let calls = await h.api.meCalls
        XCTAssertEqual(calls, 0)
    }

    @MainActor
    func testSignOutEndsTheSessionOnItsServerAndShowsSignIn() async throws {
        let h = FlowHarness()
        try await h.storeSession()
        await h.api.enqueueMe(.success(alice))
        h.flow.start(connection())
        await until { h.flow.state == .signedIn(username: "alice") }
        h.flow.signOut()
        await until { h.flow.state == form() }
        let loggedOut = await h.sessionAuth.loggedOut
        XCTAssertEqual(loggedOut, ["\(serverA) SYNTHETIC-r1"])
        XCTAssertEqual(try KeychainCredentialStore(items: h.items).readSession(), .empty)
    }
}
