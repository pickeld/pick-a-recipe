import UIKit
import XCTest
@testable import PickARecipe

let alice = MobileIdentity(username: "alice", isAdmin: false)

/// Server answers from queues; an empty queue answers `.transport`. `beforeMe` runs
/// while `/me` is out: what a refresh or another screen did meanwhile.
actor FakeSignInAPI: SignInAPI {
    private var loginReplies: [AuthResult<TokenPair>] = []
    private var meReplies: [AuthResult<MobileIdentity>] = []
    private var beforeMe: (@Sendable () async -> Void)?
    private var beforeLogin: (@Sendable () async -> Void)?
    private var loginURLReply = AuthResult<LoginURL>.success(LoginURL(authURL: idpURL, state: "s1"))
    private var exchangeReplies: [AuthResult<TokenPair>] = []
    private var provider: String?
    private(set) var logins: [String] = []
    private(set) var meCalls = 0
    private(set) var challenges: [String] = []
    /// "server code verifier"
    private(set) var exchanges: [String] = []

    func enqueueLogin(_ reply: AuthResult<TokenPair>) { loginReplies.append(reply) }
    func setLoginURL(_ reply: AuthResult<LoginURL>) { loginURLReply = reply }
    func enqueueExchange(_ reply: AuthResult<TokenPair>) { exchangeReplies.append(reply) }
    func setProvider(_ name: String?) { provider = name }
    func enqueueMe(_ reply: AuthResult<MobileIdentity>) { meReplies.append(reply) }
    func setBeforeMe(_ action: (@Sendable () async -> Void)?) { beforeMe = action }
    func setBeforeLogin(_ action: (@Sendable () async -> Void)?) { beforeLogin = action }

    /// Throws once cancelled, as URLSession does, so a cancelled caller loses the reply.
    func login(server: String, username: String, password: String) async throws -> AuthResult<TokenPair> {
        logins.append("\(server) [\(username)] [\(password)]")
        if let beforeLogin { await beforeLogin() }
        try Task.checkCancellation()
        return loginReplies.isEmpty ? .failure(.transport) : loginReplies.removeFirst()
    }

    func me(server: String) async throws -> AuthResult<MobileIdentity> {
        meCalls += 1
        if let beforeMe { await beforeMe() }
        return meReplies.isEmpty ? .failure(.transport) : meReplies.removeFirst()
    }

    func loginURL(server: String, challenge: String) async throws -> AuthResult<LoginURL> {
        challenges.append(challenge)
        return loginURLReply
    }

    func exchange(server: String, code: String, verifier: String) async throws -> AuthResult<TokenPair> {
        exchanges.append("\(server) \(code) \(verifier)")
        return exchangeReplies.isEmpty ? .failure(.transport) : exchangeReplies.removeFirst()
    }

    func providerName(server: String) async -> String? { provider }
}

let idpURL = URL(string: "https://idp.example.test/authorize?state=s1")!

func callback(_ query: String) -> BrowserOutcome { .callback(URL(string: "par://auth/callback?" + query)!) }

/// Answers at once with `immediate`, or holds until `answer(_:)`.
@MainActor
final class FakeBrowser: BrowserSession {
    private(set) var opened: [URL] = []
    private var waiting: CheckedContinuation<BrowserOutcome, Never>?
    var immediate: BrowserOutcome?
    var isWaiting: Bool { waiting != nil }

    func signIn(at url: URL) async -> BrowserOutcome {
        opened.append(url)
        if let immediate { return immediate }
        return await withCheckedContinuation { waiting = $0 }
    }

    func answer(_ outcome: BrowserOutcome) {
        waiting?.resume(returning: outcome)
        waiting = nil
    }
}

/// One flow over an in-memory Keychain. The manager is the real one: an `AuthTicket`
/// comes only from it, so a fake manager would have to forge them.
@MainActor
final class FlowHarness {
    let items = LockedItems()
    let sessionAuth = FakeSessionAuth()
    let api = FakeSignInAPI()
    let opener = URLOpener()
    let browser = FakeBrowser()
    let manager: SessionManager
    let flow: SignInFlow

    init() {
        manager = SessionManager(store: KeychainCredentialStore(items: items), auth: sessionAuth)
        flow = SignInFlow(manager: manager, api: api, browser: browser, openURL: { [opener] in opener.open($0) })
    }

    /// A session stored by an earlier launch, through another manager's public path.
    func storeSession(_ server: String = serverA, _ pair: TokenPair = pair1) async throws {
        let earlier = SessionManager(store: KeychainCredentialStore(items: items), auth: FakeSessionAuth())
        try await earlier.selectServer(server)
        let ticket = try await earlier.beginSignIn(server: server)
        _ = try await earlier.install(ticket, pair)
    }

    var session: Session? {
        get async { await manager.snapshot.session }
    }

    var pending: StoreRead<PendingSignIn>? { try? KeychainCredentialStore(items: items).readPending() }
}

@MainActor
final class URLOpener {
    var opened: [URL] = []
    var succeeds = true

    func open(_ url: URL) -> Bool {
        opened.append(url)
        return succeeds
    }
}

func connection(_ server: String = serverA, mobile: Bool = true, local: Bool = true, oidc: Bool = false) -> ServerConnection {
    let features: [String: JSONValue] = ["mobile_auth": .bool(mobile), "local_auth": .bool(local), "oidc": .bool(oidc)]
    let handshake = HandshakeResponse(schema: 1, webBuild: "w", bridgeAPI: .init(min: 1, max: 1),
                                      minAppBuild: .init(ios: 0, android: 0), pathConfigVersion: "p", features: features)
    return ServerConnection(baseURL: server, handshake: handshake, bridgeLevel: 1)
}

func form(problem: SignInProblem? = nil, canRetry: Bool = false, sso: Bool = false) -> SignInState {
    .form(SignInForm(password: true, sso: sso, problem: problem, canRetry: canRetry))
}

/// Polls on the main actor until `condition` holds.
@MainActor
func until(_ condition: () async -> Bool, file: StaticString = #filePath, line: UInt = #line) async {
    for _ in 0..<2_500 {
        if await condition() { return }
        try? await Task.sleep(for: .milliseconds(2))
    }
    XCTFail("condition not reached", file: file, line: line)
}

/// Holds a fake server reply until the test opens it.
actor Gate {
    private var open = false
    private var waiting: [CheckedContinuation<Void, Never>] = []

    func wait() async {
        if open { return }
        await withCheckedContinuation { waiting.append($0) }
    }

    func release() {
        open = true
        waiting.forEach { $0.resume() }
        waiting = []
    }
}
