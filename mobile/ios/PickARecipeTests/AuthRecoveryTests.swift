import XCTest
@testable import PickARecipe

final class AuthRecoveryTests: XCTestCase {
    private let start = ContinuousClock.now
    private let landing: Set<String> = ["https://r.example/planner"]
    private func page(_ path: String) -> URL { URL(string: "https://r.example" + path)! }

    /// #147: several tabs reported `auth.expired`; one gate call serves the burst.
    func testOneGateCallPerBurstAndTheWaitersReloadOnLanding() {
        var recovery = AuthRecovery<String>()
        XCTAssertEqual(recovery.report("planner"), .recover(attempt: 1))
        XCTAssertEqual(recovery.report("shopping"), .wait)
        XCTAssertEqual(recovery.report("library"), .wait)
        XCTAssertEqual(recovery.report("shopping"), .wait)
        XCTAssertEqual(recovery.gateLoaded(1, landings: landing, now: start), [])
        XCTAssertEqual(recovery.report("library"), .wait)
        XCTAssertEqual(recovery.landed("planner", url: page("/planner"), ok: true), ["shopping", "library"])
        XCTAssertEqual(recovery.report("planner"), .recover(attempt: 2))
    }

    /// #157: success was declared before the page landed.
    func testLandsOnlyOnTheOriginsLandingAfterA2xx() {
        var recovery = AuthRecovery<String>()
        _ = recovery.report("planner")
        _ = recovery.report("shopping")
        _ = recovery.gateLoaded(1, landings: landing, now: start)
        XCTAssertEqual(recovery.landed("planner", url: page("/planner"), ok: false), [])
        XCTAssertEqual(recovery.landed("planner", url: page("/login"), ok: true), [])
        XCTAssertEqual(recovery.landed("shopping", url: page("/planner"), ok: true), [])
        XCTAssertEqual(recovery.landed("planner", url: page("/planner"), ok: true), ["shopping"])
    }

    func testTheSameScreenReportingAgainNeedsSignIn() {
        var recovery = AuthRecovery<String>()
        _ = recovery.report("planner")
        _ = recovery.report("shopping")
        _ = recovery.gateLoaded(1, landings: landing, now: start)
        XCTAssertEqual(recovery.report("planner"), .signIn)
        XCTAssertEqual(recovery.signInFinished(signedIn: false), [])
        XCTAssertEqual(recovery.signInFinished(signedIn: true), ["planner", "shopping"])
    }

    func testAnEmptyGateNeedsSignInAndAStaleAttemptIsIgnored() {
        var recovery = AuthRecovery<String>()
        _ = recovery.report("planner")
        XCTAssertFalse(recovery.gateEmpty(7))
        XCTAssertEqual(recovery.gateLoaded(7, landings: landing, now: start), [])
        XCTAssertTrue(recovery.isCurrent(1))
        XCTAssertTrue(recovery.gateEmpty(1))
        XCTAssertFalse(recovery.isCurrent(1))
        XCTAssertEqual(recovery.report("shopping"), .wait)
    }

    /// The 25 s run from the handoff load: a long Retry-After wait never expires the
    /// burst and throws a minted code away (Android main's 10 s timeout did). Once it
    /// expires, the burst waits for sign-in, which reloads every screen in it.
    func testTheDeadlineStartsAtTheHandoffLoadAndExpiresIntoSignIn() {
        var recovery = AuthRecovery<String>()
        _ = recovery.report("planner")
        XCTAssertEqual(recovery.report("shopping"), .wait)
        XCTAssertNil(recovery.deadline)
        XCTAssertFalse(recovery.expire(now: start + .seconds(120)))
        XCTAssertTrue(recovery.isCurrent(1))
        let issued = start + .seconds(120)
        _ = recovery.gateLoaded(1, landings: landing, now: issued)
        XCTAssertEqual(recovery.deadline, issued + .seconds(25))
        XCTAssertFalse(recovery.expire(now: issued + .milliseconds(24_999)))
        XCTAssertEqual(recovery.report("library"), .wait)
        XCTAssertTrue(recovery.expire(now: issued + .seconds(25)))
        XCTAssertFalse(recovery.expire(now: issued + .seconds(26)))
        XCTAssertNil(recovery.deadline)
        // No new mint, and the expired attempt's landing changes nothing.
        XCTAssertEqual(recovery.report("library"), .wait)
        XCTAssertEqual(recovery.report("planner"), .wait)
        XCTAssertEqual(recovery.landed("planner", url: page("/planner"), ok: true), [])
        XCTAssertFalse(recovery.isCurrent(1))
        XCTAssertEqual(recovery.signInFinished(signedIn: true), ["planner", "shopping", "library"])
        XCTAssertEqual(recovery.report("planner"), .recover(attempt: 2))
        XCTAssertEqual(AuthRecovery<String>.timeout, .seconds(25))
    }

    /// WebKit reports the landed page as a URL, encoded its own way.
    func testALandingMatchesOnTheParsedURL() {
        let cases: [(landing: String, url: String, match: Bool)] = [
            ("https://r.example/recipes/מתכון", "https://r.example/recipes/%D7%9E%D7%AA%D7%9B%D7%95%D7%9F", true),
            ("https://r.example/library?q=a%20b", "https://R.example:443/library?q=a b#top", true),
            ("https://r.example/l%69brary", "https://r.example/library", true),
            ("https://r.example/l?x=a%26b=c", "https://r.example/l?x=a&b=c", false),
            ("https://r.example/a%2Fb", "https://r.example/a/b", false),
            ("https://r.example/library", "https://r.example/library?", false),
            ("https://r.example/library", "http://r.example/library", false),
            ("https://r.example/library", "https://r.example:8443/library", false),
            ("https://r.example/library", "https://evil.example/library", false),
        ]
        for (index, row) in cases.enumerated() {
            var recovery = AuthRecovery<String>()
            _ = recovery.report("planner")
            _ = recovery.report("shopping")
            _ = recovery.gateLoaded(1, landings: [row.landing], now: start)
            let reload = recovery.landed("planner", url: URL(string: row.url)!, ok: true)
            XCTAssertEqual(reload == ["shopping"], row.match, "case \(index)")
        }
    }

    func testARemovedOriginEndsALoadingBurst() {
        var recovery = AuthRecovery<String>()
        _ = recovery.report("planner")
        _ = recovery.report("shopping")
        _ = recovery.report("library")
        XCTAssertEqual(recovery.removed("library"), [])
        _ = recovery.gateLoaded(1, landings: landing, now: start)
        XCTAssertEqual(recovery.removed("planner"), ["shopping"])
        XCTAssertEqual(recovery.report("planner"), .recover(attempt: 2))
        XCTAssertEqual(recovery.removed("planner"), [])
        XCTAssertEqual(recovery.gateLoaded(2, landings: landing, now: start), [])
    }
}
