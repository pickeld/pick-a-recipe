import XCTest
@testable import PickARecipe

final class BrowserSignInTests: XCTestCase {
    /// A form with only the browser button, ready to tap.
    @MainActor
    private func ready(provider: String? = nil) async -> FlowHarness {
        let h = FlowHarness()
        await h.api.setProvider(provider)
        h.flow.start(connection(local: false, oidc: true))
        await until { h.flow.state == .form(SignInForm(password: false, sso: true, providerName: provider)) }
        return h
    }

    @MainActor
    private func ended(_ h: FlowHarness, _ problem: SignInProblem) async {
        await until { h.flow.state == .form(SignInForm(password: false, sso: true, problem: problem)) }
    }

    @MainActor
    func testAMatchingCallbackExchangesOnceWithTheStoredVerifier() async throws {
        let h = await ready(provider: "Authentik")
        await h.api.enqueueExchange(.success(pair1))
        await h.api.enqueueMe(.success(alice))
        h.browser.immediate = callback("code=c1&state=s1")
        h.flow.beginSSO()
        h.flow.beginSSO()
        await until { h.flow.state == .signedIn(username: "alice") }

        XCTAssertEqual(h.browser.opened, [idpURL])
        let challenges = await h.api.challenges
        let exchanges = await h.api.exchanges
        XCTAssertEqual(exchanges.count, 1, "a second tap spends nothing")
        let parts = try XCTUnwrap(exchanges.first).split(separator: " ").map(String.init)
        XCTAssertEqual(Array(parts.prefix(2)), [serverA, "c1"])
        XCTAssertEqual(challenges, [PKCE.challenge(for: parts[2])], "the verifier behind the challenge, from the record")
        XCTAssertEqual(h.pending, .empty, "the claim took the record")
        let session = await h.session
        XCTAssertEqual(session?.pair, pair1)
    }

    @MainActor
    func testACancelReEnablesSignInWithoutAnExchange() async {
        let h = await ready()
        h.browser.immediate = .cancelled
        h.flow.beginSSO()
        await ended(h, .cancelled)
        let exchanges = await h.api.exchanges
        XCTAssertEqual(exchanges, [])
        XCTAssertEqual(h.pending, .empty, "the closed session can't call back, so its attempt ends")
    }

    @MainActor
    func testALateCallbackAfterSignOutOrAServerChangeIsIgnored() async {
        let h = await ready()
        h.flow.beginSSO()
        await until { h.browser.isWaiting }
        let cleared = await h.flow.signOutForServerChange()
        XCTAssertTrue(cleared)
        h.browser.answer(callback("code=c1&state=s1"))

        h.flow.start(connection(local: false, oidc: true))
        await until { h.flow.state == .form(SignInForm(password: false, sso: true)) }
        h.flow.beginSSO()
        await until { h.browser.isWaiting }
        h.flow.start(connection(serverB, local: false, oidc: true))
        await until { h.flow.state == .form(SignInForm(password: false, sso: true)) }
        h.browser.answer(callback("code=c2&state=s1"))

        try? await Task.sleep(for: .milliseconds(50))
        let exchanges = await h.api.exchanges
        XCTAssertEqual(exchanges, [])
        XCTAssertEqual(h.pending, .empty)
        XCTAssertEqual(h.flow.state, .form(SignInForm(password: false, sso: true)))
    }

    @MainActor
    func testProviderErrorsAndStrangersEndTheWaitButExchangeNothing() async {
        let h = await ready()
        h.browser.immediate = callback("error=not_authorized&state=s1")
        h.flow.beginSSO()
        await ended(h, .notAuthorized)
        h.browser.immediate = callback("code=c1&state=someone-else")
        h.flow.beginSSO()
        await ended(h, .incomplete)
        h.browser.immediate = .callback(URL(string: "par://auth/callback#access_token=SYNTHETIC-access")!)
        h.flow.beginSSO()
        await ended(h, .incomplete)
        let exchanges = await h.api.exchanges
        XCTAssertEqual(exchanges, [])
    }

    @MainActor
    func testAServerWithoutS256OpensNothing() async {
        let h = await ready()
        await h.api.setLoginURL(.failure(.pkceUnsupported))
        h.flow.beginSSO()
        await ended(h, .unavailable)
        XCTAssertEqual(h.browser.opened, [])
        XCTAssertEqual(h.pending, .empty)
    }

    func testCallbackErrorsMapToFixedCopy() {
        XCTAssertEqual(SignInProblem(callbackError: "access_denied"), .cancelled)
        XCTAssertEqual(SignInProblem(callbackError: "invalid_grant"), .incomplete)
        XCTAssertEqual(SignInProblem(callbackError: "temporarily_unavailable"), .providerUnreachable)
        XCTAssertEqual(SignInProblem(callbackError: "server_misconfigured"), .unavailable)
        XCTAssertEqual(SignInProblem(callbackError: "something_new"), .failed)
    }

    @MainActor
    func testTheProviderNameIsForDisplayWithAGenericFallback() {
        XCTAssertEqual(SignInViewController.ssoTitle(nil), String(localized: "Sign in with single sign-on"))
        XCTAssertTrue(SignInViewController.ssoTitle("Authentik").contains("Authentik"))
    }

    @MainActor
    func testACancelledBrowserKeepsThePasswordWaitUntilItsDeadline() async {
        let h = FlowHarness()
        h.flow.start(connection(oidc: true))
        await until { h.flow.state == form(sso: true) }
        await h.api.enqueueLogin(.failure(.rejected(status: 429, retryAfterSeconds: 2)))
        h.flow.submitPassword(username: "alice", password: "pw")
        await until { if case let .form(f) = h.flow.state { f.locked } else { false } }

        h.browser.immediate = .cancelled
        h.flow.beginSSO()
        await until { if case let .form(f) = h.flow.state { f.problem == .cancelled && !f.busy } else { false } }
        guard case let .form(back) = h.flow.state else { return XCTFail("no form") }
        XCTAssertTrue(back.locked, "the browser doesn't end the password wait")
        h.flow.submitPassword(username: "alice", password: "pw")
        var logins = await h.api.logins
        XCTAssertEqual(logins.count, 1)

        await until { if case let .form(f) = h.flow.state { !f.locked } else { false } }
        await h.api.enqueueLogin(.failure(.rejected(status: 401)))
        h.flow.submitPassword(username: "alice", password: "pw")
        await until { h.flow.state == form(problem: .invalidCredentials, sso: true) }
        logins = await h.api.logins
        XCTAssertEqual(logins.count, 2, "and the deadline does")
    }
}
