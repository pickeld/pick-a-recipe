import XCTest
@testable import PickARecipe

private let fixture: [String: String] = {
    guard let url = Bundle(for: WebSessionGateTests.self).url(forResource: "web-session.v1", withExtension: "json"),
          let data = try? Data(contentsOf: url),
          let object = try? JSONSerialization.jsonObject(with: data) as? [String: String] else { return [:] }
    return object
}()
private let fixtureCode = fixture["code"] ?? "missing-fixture"
private let fixtureAccount = fixture["account_id"] ?? "missing-fixture"

/// The session's account as the gate reads it.
private final class Accounts: @unchecked Sendable {
    private let lock = NSLock()
    private var account: String? = fixtureAccount
    var current: String? { lock.withLock { account } }
    func set(_ value: String?) { lock.withLock { account = value } }
}

/// Mint answers from a queue, 500 once it is empty; optionally held until `release()`.
private actor FakeMint: AuthHTTPClient {
    private(set) var requests: [URLRequest] = []
    private var replies: [AuthReply] = []
    private var holding = false
    private var waiters: [CheckedContinuation<Void, Never>] = []

    func enqueue(_ status: Int, _ body: String = "", retryAfter: String? = nil) {
        replies.append(AuthReply(status: status, retryAfter: retryAfter, body: Data(body.utf8)))
    }
    func minted(account: String? = fixtureAccount) {
        let id = account.map { #", "account_id": "\#($0)""# } ?? ""
        enqueue(200, #"{"code": "\#(fixtureCode)"\#(id)}"#)
    }
    func hold() { holding = true }
    func release() {
        holding = false
        waiters.forEach { $0.resume() }
        waiters = []
    }

    func send(_ request: URLRequest, maxBodyBytes: Int) async throws -> AuthReply? {
        requests.append(request)
        if holding { await withCheckedContinuation { waiters.append($0) } }
        // A replay after a refresh is answered like the request.
        if request.value(forHTTPHeaderField: "Authorization") == "Bearer SYNTHETIC-a1", replies.first?.status == 401 {
            return replies.first
        }
        return replies.isEmpty ? AuthReply(status: 500, retryAfter: nil, body: Data()) : replies.removeFirst()
    }
}

/// Time that moves only when told; a sleep is recorded and returns at once, or waits
/// until cancelled while `holding`.
private final class FakeClock: GateClock, @unchecked Sendable {
    private let lock = NSLock()
    private var instant = ContinuousClock.now
    private var slept: [Duration] = []
    private var holding = false

    var now: ContinuousClock.Instant { lock.withLock { instant } }
    var sleeps: [Duration] { lock.withLock { slept } }
    func advance(_ duration: Duration) { lock.withLock { instant += duration } }
    func hold() { lock.withLock { holding = true } }

    func sleep(for duration: Duration) async throws {
        let wait = lock.withLock { slept.append(duration); return holding }
        if wait { try await Task.sleep(for: .seconds(3_600)) }
    }
}

final class WebSessionGateTests: XCTestCase {
    private let items = LockedItems()
    private lazy var store = KeychainCredentialStore(items: items)
    private let auth = FakeSessionAuth()
    private let http = FakeMint()
    private let clock = FakeClock()
    private let accounts = Accounts()
    private lazy var manager = SessionManager(store: store, auth: auth)
    private lazy var gate = WebSessionGate(scope: manager.current,
                                           client: AuthorizedClient(manager: manager, auth: auth, http: http),
                                           accountID: { [accounts] _ in accounts.current }, clock: clock)

    override func setUp() async throws {
        try await manager.selectServer(serverA)
        let ticket = try await manager.beginSignIn(server: serverA)
        _ = try await manager.install(ticket, pair1)
    }

    private func url(_ path: String) -> URL { URL(string: serverA + path)! }
    private func query(_ load: HandoffLoad?, _ name: String) -> String? {
        load.flatMap { URLComponents(url: $0.url, resolvingAgainstBaseURL: false) }?
            .queryItems?.first { $0.name == name }?.value
    }
    private var requestCount: Int { get async { await http.requests.count } }
    /// The shell reports the owner's landing; a test with a later mint must too.
    private func land() async { await gate.handoffLanded(true) }

    func testBuildsTheHandoffFromTheMintedCode() async throws {
        await http.minted()
        let minted = await gate.firstLoad(next: "/library/1?tab=a&b=c+d")
        let load = try XCTUnwrap(minted)
        XCTAssertTrue(load.isMintOwner)
        XCTAssertEqual(load.url.path, "/recipes/auth/app-session")
        XCTAssertEqual(query(load, "code"), fixtureCode)
        XCTAssertEqual(query(load, "next"), "/library/1?tab=a&b=c+d")
        XCTAssertEqual(load.request.value(forHTTPHeaderField: "X-PAR-Handoff"), "1")
        XCTAssertTrue(load.landings.contains(serverA + "/library/1?tab=a&b=c+d"))

        let sent = await http.requests.first
        let mint = try XCTUnwrap(sent)
        XCTAssertEqual(mint.httpMethod, "POST")
        XCTAssertEqual(mint.url?.absoluteString, serverA + "/api/mobile/web-session")
        XCTAssertEqual(mint.value(forHTTPHeaderField: "Authorization"), "Bearer SYNTHETIC-a1")
        XCTAssertNil(mint.value(forHTTPHeaderField: "X-PAR-Handoff"))
    }

    /// A code that names another account would set its cookie in this account's profile.
    func testACodeForAnotherAccountIsNeverHandedOff() async {
        let cases: [(session: String?, minted: String?, ok: Bool)] = [
            ("acct-1", "acct-2", false), (nil, "acct-1", false),
            ("acct-1", "acct-1", true), ("acct-1", nil, true), ("acct-1", "", true), (nil, nil, true),
        ]
        for (index, row) in cases.enumerated() {
            accounts.set(row.session)
            await http.minted(account: row.minted)
            let load = await gate.firstLoad(next: "/")
            await land()
            XCTAssertEqual(load != nil, row.ok, "case \(index)")
        }
        XCTAssertNotNil(manager.current.session)
    }

    func testAnUnsafeNextLandsOnTheRoot() async {
        await http.minted()
        let load = await gate.firstLoad(next: "//evil.example/x")
        XCTAssertEqual(query(load, "next"), "/")
    }

    func testRetryAfterIsClampedToTheCodeLifetime() {
        let cases: [(String?, Int)] = [("0", 1), ("1", 1), ("9", 9), ("11", 11), ("50", 50), ("61", 60), (" 7 ", 7),
                                       ("Wed, 21 Oct 2026 07:28:00 GMT", 1), ("soon", 1), ("-5", 1), ("", 1), (nil, 1)]
        for (header, seconds) in cases {
            XCTAssertEqual(WebSessionGate.retryAfter(header), .seconds(seconds), String(describing: header))
        }
    }

    func testWaitsTheFullRetryAfterAndRetriesSilently() async {
        await http.enqueue(429, retryAfter: "50")
        await http.enqueue(429, retryAfter: "61")
        await http.minted()
        let load = await gate.firstLoad(next: "/")
        XCTAssertEqual(query(load, "code"), fixtureCode)
        XCTAssertEqual(clock.sleeps, [.seconds(50), .seconds(60)])
        let count = await requestCount
        XCTAssertEqual(count, 3)
    }

    func testASignOutCancelsTheWait() async throws {
        clock.hold()
        await http.enqueue(429, retryAfter: "30")
        let gate = self.gate
        let owner = Task { await gate.firstLoad(next: "/") }
        await eventually { [clock] in clock.sleeps.count == 1 }
        try await manager.signOut(remote: false)
        let load = await owner.value
        XCTAssertNil(load)
        let count = await requestCount
        XCTAssertEqual(count, 1)
    }

    func testACancelledCallerCancelsTheWaitAndItsJoinersGetNil() async {
        clock.hold()
        await http.enqueue(429, retryAfter: "30")
        let gate = self.gate
        let owner = Task { await gate.authExpired(next: "/planner") }
        await eventually { [clock] in clock.sleeps.count == 1 }
        let joiner = Task { await gate.authExpired(next: "/shopping") }
        try? await Task.sleep(for: .milliseconds(50))
        owner.cancel()
        let ownerLoad = await owner.value
        let joinerLoad = await joiner.value
        XCTAssertNil(ownerLoad)
        XCTAssertNil(joinerLoad)
        // A cancellation does not count toward the 30 s window.
        let verdict = await gate.classify(url("/login"))
        XCTAssertEqual(verdict, .rehandoff(next: "/shopping"))
    }

    /// #147: several tabs reported `auth.expired` at once.
    func testSimultaneousCallersShareOneMintAndJoinersGetAPlainLoad() async throws {
        await http.hold()
        await http.minted()
        let gate = self.gate
        let owner = Task { await gate.authExpired(next: "/planner") }
        await eventually { [http] in await http.requests.count == 1 }
        let joiner = Task { await gate.authExpired(next: "/shopping") }
        try await Task.sleep(for: .milliseconds(50))
        await http.release()
        let ownerLoad = await owner.value
        // The joiner waits for the owner's landing, not just the code.
        try await Task.sleep(for: .milliseconds(50))
        let early = await requestCount
        XCTAssertEqual(early, 1)
        await land()
        let joinerLoad = await joiner.value
        let joined = try XCTUnwrap(joinerLoad)
        XCTAssertEqual(query(ownerLoad, "next"), "/planner")
        XCTAssertFalse(joined.isMintOwner)
        XCTAssertEqual(joined.url.absoluteString, serverA + "/shopping")
        XCTAssertNil(joined.request.value(forHTTPHeaderField: "X-PAR-Handoff"))
        let count = await requestCount
        XCTAssertEqual(count, 1)
    }

    func testAFailedLandingGivesTheJoinersNil() async throws {
        await http.hold()
        await http.minted()
        let gate = self.gate
        let owner = Task { await gate.authExpired(next: "/planner") }
        await eventually { [http] in await http.requests.count == 1 }
        let joiner = Task { await gate.authExpired(next: "/shopping") }
        try await Task.sleep(for: .milliseconds(50))
        await http.release()
        let ownerLoad = await owner.value
        XCTAssertNotNil(ownerLoad)
        await gate.handoffLanded(false)
        let joinerLoad = await joiner.value
        XCTAssertNil(joinerLoad)
    }

    /// A gate serves one sign-in: a replacing account's bearer never mints for it, and
    /// a code minted meanwhile is dropped.
    func testAReplacedSignInNeverGetsTheNewAccountsCode() async throws {
        await http.hold()
        await http.minted()
        let gate = self.gate
        let owner = Task { await gate.firstLoad(next: "/") }
        await eventually { [http] in await http.requests.count == 1 }
        _ = try await manager.install(try await manager.beginSignIn(server: serverA), pair2)
        await http.release()
        let load = await owner.value
        XCTAssertNil(load)
        await http.minted()
        let later = await gate.firstLoad(next: "/")
        XCTAssertNil(later)
        let count = await requestCount
        XCTAssertEqual(count, 1)
    }

    func testA429RunStopsAtThreeRetriesOr120Seconds() async {
        for _ in 0..<4 { await http.enqueue(429, retryAfter: "1") }
        let short = await gate.firstLoad(next: "/")
        XCTAssertNil(short)
        XCTAssertEqual(clock.sleeps, [.seconds(1), .seconds(1), .seconds(1)])
        let first = await requestCount
        XCTAssertEqual(first, 4)

        for _ in 0..<3 { await http.enqueue(429, retryAfter: "60") }
        let long = await gate.firstLoad(next: "/")
        XCTAssertNil(long)
        XCTAssertEqual(Array(clock.sleeps.dropFirst(3)), [.seconds(60), .seconds(60)])
        let second = await requestCount
        XCTAssertEqual(second, 7)
        XCTAssertNotNil(manager.current.session)
    }

    func testRefusesOversizedBodiesAndBadCodes() async {
        let bodies = [#"{"code": ""}"#, #"{"code": " "}"#, #"{"code": 7}"#, "not json", "[]",
                      #"{"code": "\#(String(repeating: "c", count: 513))"}"#,
                      #"{"code": "ok", "pad": "\#(String(repeating: "p", count: 4_096))"}"#]
        for body in bodies {
            await http.enqueue(200, body)
            clock.advance(.seconds(31))
            let load = await gate.authExpired(next: "/")
            XCTAssertNil(load, body.prefix(40).description)
        }
        await http.enqueue(200, #"{"code": "\#(String(repeating: "c", count: 512))"}"#)
        clock.advance(.seconds(31))
        let longest = await gate.authExpired(next: "/")
        XCTAssertNotNil(longest)
    }

    func testOtherAnswersFailWithoutSigningOut() async {
        for status in [500, 302, 403, 503] {
            await http.enqueue(status)
            clock.advance(.seconds(31))
            let load = await gate.authExpired(next: "/")
            XCTAssertNil(load, "\(status)")
        }
        XCTAssertNotNil(manager.current.session)
    }

    /// #147 vs #144: only a refused refresh ends the session; a refused replay keeps it.
    func testAnExpiredSessionEndsButARefreshFailureKeepsIt() async {
        await http.enqueue(401)
        await auth.enqueue(.failure(.transport))
        let failed = await gate.firstLoad(next: "/")
        XCTAssertNil(failed)
        XCTAssertNotNil(manager.current.session)

        await auth.enqueue(.failure(.rejected(status: 401)))
        let expired = await gate.firstLoad(next: "/")
        XCTAssertNil(expired)
        XCTAssertNil(manager.current.session)
    }

    func testAuthExpiredMintsAtMostOncePer30SecondsFailuresIncluded() async {
        await http.minted()
        let first = await gate.authExpired(next: "/planner")
        XCTAssertNotNil(first)
        await land()
        clock.advance(.milliseconds(29_999))
        let early = await gate.authExpired(next: "/planner")
        XCTAssertNil(early)
        let duringLogin = await gate.classify(url("/login"))
        XCTAssertEqual(duringLogin, .proceed)
        clock.advance(.milliseconds(1))
        await http.enqueue(500)
        let failed = await gate.authExpired(next: "/planner")
        XCTAssertNil(failed)
        clock.advance(.seconds(5))
        let afterFailure = await gate.authExpired(next: "/planner")
        XCTAssertNil(afterFailure)
        let count = await requestCount
        XCTAssertEqual(count, 2)
        clock.advance(.seconds(30))
        let rehandoff = await gate.classify(url("/login/"))
        XCTAssertEqual(rehandoff, .rehandoff(next: "/planner"))
    }

    func testLoginRehandsOffToTheLastContentPath() async {
        let content = await gate.classify(url("/library/1?x=2"))
        XCTAssertEqual(content, .proceed)
        let login = await gate.classify(url("/login?next=/x"))
        XCTAssertEqual(login, .rehandoff(next: "/library/1?x=2"))
        // An /auth page is never remembered as the page to come back to.
        _ = await gate.classify(url("/auth/oidc/start"))
        let again = await gate.classify(url("/%6Cogin"))
        XCTAssertEqual(again, .rehandoff(next: "/library/1?x=2"))
        // `/loginx` is not the login page: an ordinary content path.
        let near = await gate.classify(url("/loginx"))
        XCTAssertEqual(near, .proceed)
        let afterNear = await gate.classify(url("/login"))
        XCTAssertEqual(afterNear, .rehandoff(next: "/loginx"))
    }

    /// #147: `/%6Cogout` and `//logout` slipped past Android's encoded-path checks.
    func testMatchesPathsAsTheServerDecodesThem() async {
        for path in ["/logout", "/logout?all=1", "/%6Cogout", "/%6cogout", "//logout", "/%2Flogout", "/%2flogout",
                     "/library%2F..%2Flogout", "/a%5C..%5Clogout"] {
            let verdict = await gate.classify(url(path))
            XCTAssertEqual(verdict, .signOut, path)
        }
        for path in ["/library%2F..%2Fauth", "/library%5Cx", "/logoutx", "/auth/oidc/start"] {
            let verdict = await gate.classify(url(path))
            XCTAssertEqual(verdict, .proceed, path)
        }
        let elsewhere = await gate.classify(URL(string: "https://elsewhere.example/recipes/logout")!)
        XCTAssertEqual(elsewhere, .proceed)
        let outside = await gate.classify(URL(string: "https://example.com/logout")!)
        XCTAssertEqual(outside, .proceed)
    }

    func testRefusesAuthAppLinksHoweverTheyAreEncoded() {
        for path in ["/auth/app-session?code=x", "/auth", "/%61uth/app-session?code=x", "//auth/app-session",
                     "/auth%2Fapp-session", "/library%2F..%2Fauth", "/%2E%2E/auth", "/a%5Cb"] {
            XCTAssertFalse(gate.acceptsAppLink(url(path)), path)
        }
        XCTAssertFalse(gate.acceptsAppLink(URL(string: "https://example.com/%72ecipes/%61uth")!))
        XCTAssertFalse(gate.acceptsAppLink(URL(string: "https://elsewhere.example/recipes/library")!))
        XCTAssertTrue(gate.acceptsAppLink(url("/%6Cibrary/3")))
    }

    func testWithoutANativeSessionTheWebSignsInItself() async throws {
        try await manager.signOut(remote: false)
        let login = await gate.classify(url("/login"))
        let logout = await gate.classify(url("/logout"))
        XCTAssertEqual(login, .proceed)
        XCTAssertEqual(logout, .proceed)
        let expired = await gate.authExpired(next: "/")
        let first = await gate.firstLoad(next: "/")
        XCTAssertNil(expired)
        XCTAssertNil(first)
        let count = await requestCount
        XCTAssertEqual(count, 0)
    }

    func testAPlainLoadNeverCarriesTheHeader() throws {
        let plain = try XCTUnwrap(HandoffLoad.plain(server: serverA, next: "/auth/app-session?code=someone-elses"))
        XCTAssertFalse(plain.isMintOwner)
        XCTAssertNil(plain.request.value(forHTTPHeaderField: "X-PAR-Handoff"))
    }
}
