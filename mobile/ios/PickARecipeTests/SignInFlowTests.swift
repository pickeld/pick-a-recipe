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

        // OIDC alone shows only the browser button; both show both.
        h.flow.start(connection(local: false, oidc: true))
        let ssoOnly = SignInForm(password: false, sso: true, problem: .restoreFailed, canRetry: true)
        await until { h.flow.state == .form(ssoOnly) }
        h.flow.start(connection(oidc: true))
        await until { h.flow.state == form(problem: .restoreFailed, canRetry: true, sso: true) }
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
    func testPasswordSignInSendsThePasswordAsTypedOnce() async throws {
        let h = FlowHarness()
        h.flow.start(connection())
        await until { h.flow.state == form() }
        await h.api.enqueueLogin(.success(pair1))
        await h.api.enqueueMe(.success(alice))
        h.flow.submitPassword(username: "alice", password: " pass word ")
        h.flow.submitPassword(username: "alice", password: " pass word ")
        await until { h.flow.state == .signedIn(username: "alice") }
        let logins = await h.api.logins
        XCTAssertEqual(logins, ["\(serverA) [alice] [ pass word ]"])
        let session = await h.session
        XCTAssertEqual(session?.pair, pair1)
    }

    @MainActor
    func testAFreshPairMeCannotConfirmIsRevokedAndDiscarded() async throws {
        let h = FlowHarness()
        h.flow.start(connection())
        await until { h.flow.state == form() }
        await h.api.enqueueLogin(.success(pair2))
        await h.api.enqueueMe(.failure(.rejected(status: 500)))
        h.flow.submitPassword(username: "alice", password: "pw")
        await until { h.flow.state == form(problem: .failed) }
        let session = await h.session
        XCTAssertNil(session)
        let loggedOut = await h.sessionAuth.loggedOut
        XCTAssertEqual(loggedOut, ["\(serverA) SYNTHETIC-r2"])
    }

    @MainActor
    func testRefusalsShowTheirOwnProblem() async throws {
        let h = FlowHarness()
        var rechecks = 0
        h.flow.onRecheck = { rechecks += 1 }
        h.flow.start(connection())
        await until { h.flow.state == form() }
        let cases: [(Int, SignInState)] = [
            (401, form(problem: .invalidCredentials)), (400, form(problem: .ssoOnly, canRetry: true)),
            (503, form(problem: .unavailable)), (418, form(problem: .failed)), (409, form(problem: .failed)),
        ]
        for (status, expected) in cases {
            await h.api.enqueueLogin(.failure(.rejected(status: status)))
            h.flow.submitPassword(username: "alice", password: "pw")
            await until { h.flow.state == expected }
        }
        h.flow.start(connection())
        await until { h.flow.state == form() }
        await h.api.enqueueLogin(.failure(.rejected(status: 400)))
        h.flow.submitPassword(username: "alice", password: "pw")
        await until { h.flow.state == form(problem: .ssoOnly, canRetry: true) }
        h.flow.retry()
        XCTAssertEqual(rechecks, 1, "Try again rechecks the server's flags")
    }

    @MainActor
    func testSetupRequiredOpensSetupInSafari() async throws {
        let h = FlowHarness()
        h.flow.start(connection())
        await until { h.flow.state == form() }
        await h.api.enqueueLogin(.failure(.rejected(status: 409, setupRequired: true)))
        h.flow.submitPassword(username: "alice", password: "pw")
        await until { h.flow.state == form(problem: .setupRequired) }
        h.opener.succeeds = false
        h.flow.openSetup()
        await until { h.flow.state == form(problem: .setupOpenFailed) }
        XCTAssertEqual(h.opener.opened, [URL(string: serverA + "/setup")!])
    }

    @MainActor
    func testRateLimitShowsTheServersTextAndLocksSubmitUntilRetryAfter() async throws {
        let h = FlowHarness()
        h.flow.start(connection())
        await until { h.flow.state == form() }
        await h.api.enqueueLogin(.failure(.rejected(status: 429, serverText: "Slow down", retryAfterSeconds: 1)))
        h.flow.submitPassword(username: "alice", password: "pw")
        await until { if case let .form(f) = h.flow.state { f.locked } else { false } }
        guard case let .form(locked) = h.flow.state else { return XCTFail("no form") }
        XCTAssertEqual(locked.problem, .rateLimited)
        XCTAssertEqual(SignInViewController.lines(locked).first, "Slow down")
        XCTAssertEqual(SignInViewController.lines(locked).count, 2, "and when to try again")
        h.flow.submitPassword(username: "alice", password: "pw")
        await until { if case let .form(f) = h.flow.state { !f.locked } else { false } }
        let logins = await h.api.logins
        XCTAssertEqual(logins.count, 1, "a locked form sends nothing")
    }

    @MainActor
    func testALoginStillOutWhenTheScreenGoesIsRevokedOnItsServer() async throws {
        let h = FlowHarness()
        let gate = Gate()
        h.flow.start(connection())
        await until { h.flow.state == form() }
        await h.api.setBeforeLogin { await gate.wait() }
        await h.api.enqueueLogin(.success(pair2))
        h.flow.submitPassword(username: "alice", password: "pw")
        await until { await h.api.logins.count == 1 }
        let cleared = await h.flow.signOutForServerChange()
        XCTAssertTrue(cleared)
        await gate.release()
        await until { await h.sessionAuth.loggedOut == ["\(serverA) SYNTHETIC-r2"] }
        let session = await h.session
        XCTAssertNil(session, "the stale ticket installs nothing")
    }

    @MainActor
    func testThe429WaitOutlivesTheFormAndGuardsSubmit() async throws {
        let h = FlowHarness()
        h.flow.start(connection())
        await until { h.flow.state == form() }
        await h.api.enqueueLogin(.failure(.rejected(status: 429, retryAfterSeconds: 2)))
        h.flow.submitPassword(username: "alice", password: "pw")
        await until { if case let .form(f) = h.flow.state { f.locked } else { false } }

        // A new handshake redraws the form; the server's wait still holds.
        h.flow.start(connection())
        await until { if case let .form(f) = h.flow.state { f.locked && f.problem == .rateLimited } else { false } }
        guard case let .form(again) = h.flow.state else { return XCTFail("no form") }
        XCTAssertEqual(SignInViewController.lines(again).count, 2, "and says how long")
        h.flow.submitPassword(username: "alice", password: "pw")
        var logins = await h.api.logins
        XCTAssertEqual(logins.count, 1, "a locked form sends nothing")

        await until { if case let .form(f) = h.flow.state { !f.locked } else { false } }
        await h.api.enqueueLogin(.failure(.rejected(status: 401)))
        h.flow.submitPassword(username: "alice", password: "pw")
        await until { h.flow.state == form(problem: .invalidCredentials) }
        logins = await h.api.logins
        XCTAssertEqual(logins.count, 2)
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
