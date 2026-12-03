import Foundation

/// What to do with a main-frame navigation on the server.
enum SessionVerdict: Sendable, Equatable {
    case proceed
    /// Mint a new code and load `next` through it (`firstLoad`).
    case rehandoff(next: String)
    /// `/logout`: native sign-out, then the purge.
    case signOut
}

/// Time for the gate, injectable so tests need not wait.
protocol GateClock: Sendable {
    var now: ContinuousClock.Instant { get }
    func sleep(for duration: Duration) async throws
}

struct SystemGateClock: GateClock {
    var now: ContinuousClock.Instant { .now }
    func sleep(for duration: Duration) async throws { try await Task.sleep(for: duration) }
}

/// Signs the WebView in with a code from `POST /api/mobile/web-session` (AGENTS.md,
/// "WebView session"), as Android's session/WebSessionHandoff.kt.
///
/// One gate per sign-in: it is bound to the shell's snapshot (server, generation,
/// sign-in id), and mints and releases loads only while that sign-in is current, so a
/// replacing account's code never reaches this account's WebView profile.
///
/// One mint runs at a time. Every WebView of the profile shares its cookies and reports
/// `auth.expired` on its own, so a caller that arrives during a mint waits for the
/// owner's handoff to land (`handoffLanded`) and then gets a plain reload of its own
/// path, or nil if the mint or the landing failed (#147). The gate never signs out:
/// only a `/logout` navigation or the session itself ending (a refused refresh, which
/// `AuthorizedClient` reports as `expired` after clearing the session) leads there.
actor WebSessionGate {
    static let mintPath = "/api/mobile/web-session"
    static let rehandoffInterval: Duration = .seconds(30)
    /// A code lives 60 s, so no wait for a free slot is longer.
    static let retryAfterSeconds = 1...60
    /// A 429 is retried at most this often, sleeping at most `maxRetryWait` in all; past
    /// that the mint fails as a plain, retryable failure.
    static let maxRetries = 3
    static let maxRetryWait: Duration = .seconds(120)
    static let maxBodyBytes = 4 * 1024
    static let maxCodeLength = 512

    private enum Mint: Equatable { case code(String), failed, cancelled }

    /// `account_id` of a `web-session` reply: a missing or empty one is unknown.
    private struct Minted: Equatable {
        let code: String
        let accountID: String?
    }

    let server: String
    private let scope: SessionSnapshot
    private let client: AuthorizedClient
    private let clock: any GateClock
    private let accountID: @Sendable (Session) -> String?
    private var lastContentPath = "/"
    private var inFlight: Task<Mint, Never>?
    private var finishedAt: ContinuousClock.Instant?
    /// Set when the owner's code is minted, until it reports the landing.
    private var awaitingLanding = false
    private var landingResult = false
    private var landingWaiters: [CheckedContinuation<Bool, Never>] = []

    /// `scope` is the shell's snapshot of the sign-in this gate serves. `accountID` reads
    /// a session's account (`Session.accountID`). A code that names another account is
    /// never handed off: its cookie would land in this account's WebView profile.
    init(scope: SessionSnapshot, client: AuthorizedClient, accountID: @escaping @Sendable (Session) -> String?,
         clock: any GateClock = SystemGateClock()) {
        self.scope = scope
        server = scope.session?.server ?? scope.server ?? ""
        self.client = client
        self.accountID = accountID
        self.clock = clock
    }

    /// The handoff for a tab root's first load, or a re-handoff after `/login`. Joins a
    /// mint in flight; nil without a session on this server, or when the mint failed.
    func firstLoad(next: String) async -> HandoffLoad? {
        let target = ContentPath.safeNext(next)
        remember(target)
        guard isSignedIn else { return nil }
        return await board(next: target)
    }

    /// `auth.expired`: joins or starts a mint, except within 30 s of the last one
    /// finishing, failed ones included; then nil, and the shell shows native sign-in.
    func authExpired(next: String) async -> HandoffLoad? {
        let target = ContentPath.safeNext(next)
        remember(target)
        guard isSignedIn, inFlight != nil || awaitingLanding || !mintedRecently else { return nil }
        return await board(next: target)
    }

    /// The owner's handoff load finished: `landed` when it reached its landing after a
    /// 2xx (AuthRecovery). Releases the callers that joined its mint. The shell reports
    /// every minted load it issues, failures and timeouts included.
    func handoffLanded(_ landed: Bool) {
        if awaitingLanding { resolveLanding(landed) }
    }

    /// The shell is going away: nobody waits on a landing that will never be reported.
    func close() { resolveLanding(false) }

    /// `/login` re-hands off to the last content path unless a mint is in flight or
    /// finished within 30 s; then the web login shows. Only `/logout` signs out. A path
    /// that hides its route behind an encoded slash or a bad escape signs out if it could
    /// reach `/logout`, and otherwise proceeds without counting as a content path.
    func classify(_ url: URL) -> SessionVerdict {
        guard isSignedIn else { return .proceed }
        switch ContentPath.routeOf(server: server, url: url) {
        case .elsewhere:
            return .proceed
        case let .unsafe(path):
            return ContentPath.isUnder(path, "/logout") ? .signOut : .proceed
        case let .path(path):
            if ContentPath.isUnder(path, "/login") {
                let busy = inFlight != nil || awaitingLanding || mintedRecently
                return busy ? .proceed : .rehandoff(next: lastContentPath)
            }
            if ContentPath.isUnder(path, "/logout") { return .signOut }
            if let content = ContentPath.contentPath(server: server, url: url) { remember(content) }
            return .proceed
        }
    }

    /// An app link may open in the WebView only on this origin, never under `/auth`,
    /// and with nothing encoded to hide where it goes.
    nonisolated func acceptsAppLink(_ url: URL) -> Bool {
        guard case let .path(path) = ContentPath.routeOf(server: server, url: url) else { return false }
        return !ContentPath.isUnder(path, "/auth")
    }

    /// `Retry-After` in whole seconds, clamped to 1...60. An HTTP-date or anything else
    /// reads as 1 s: the next answer says again how long to wait.
    static func retryAfter(_ header: String?) -> Duration {
        let text = header?.trimmingCharacters(in: .whitespaces) ?? ""
        let seconds = text.wholeMatch(of: /[0-9]{1,6}/) == nil ? 1 : Int(text) ?? 1
        return .seconds(min(max(seconds, retryAfterSeconds.lowerBound), retryAfterSeconds.upperBound))
    }

    // MARK: - Private

    /// The manager still holds the sign-in this gate was made for.
    private var isSignedIn: Bool {
        let now = client.manager.current
        guard let mine = scope.session, let current = now.session else { return false }
        return now.isSameSignIn(as: scope) && current.signInID == mine.signInID && current.server == mine.server
            && now.server == mine.server
    }

    private var mintedRecently: Bool {
        finishedAt.map { clock.now - $0 < Self.rehandoffInterval } ?? false
    }

    private func remember(_ path: String) {
        if ContentPath.safeNext(path) == path { lastContentPath = path }
    }

    private func board(next: String) async -> HandoffLoad? {
        if inFlight != nil || awaitingLanding { return await join(next: next) }
        let flight = Task { () -> Mint in
            let outcome = await mint()
            // In the flight itself, so no caller can join a finished flight unseen.
            inFlight = nil
            if outcome != .cancelled { finishedAt = clock.now }
            if case .code = outcome {
                awaitingLanding = true
                landingResult = false
            }
            return outcome
        }
        inFlight = flight
        let outcome = await withTaskCancellationHandler { await flight.value } onCancel: { flight.cancel() }
        guard case let .code(code) = outcome else { return nil }
        // Rechecked before any load is released.
        guard isSignedIn, let load = HandoffLoad.minted(server: server, code: code, next: next) else {
            resolveLanding(false)
            return nil
        }
        return load
    }

    /// A joiner reloads only after the owner's handoff landed, or its cookie isn't set yet.
    private func join(next: String) async -> HandoffLoad? {
        if let flight = inFlight {
            guard case .code = await flight.value else { return nil }
        }
        let landed = awaitingLanding ? await withCheckedContinuation { landingWaiters.append($0) } : landingResult
        guard landed, isSignedIn else { return nil }
        return HandoffLoad.plain(server: server, next: next)
    }

    private func resolveLanding(_ landed: Bool) {
        awaitingLanding = false
        landingResult = landed
        let waiters = landingWaiters
        landingWaiters = []
        for waiter in waiters { waiter.resume(returning: landed) }
    }

    private func mint() async -> Mint {
        guard let url = ServerURL.url(Self.mintPath, under: server) else { return .failed }
        var request = URLRequest(url: url)
        request.httpMethod = "POST"
        request.setValue("application/json", forHTTPHeaderField: "Accept")
        var retries = 0
        var waited: Duration = .zero
        while true {
            // Another sign-in's bearer must not mint for this one's profile.
            guard isSignedIn else { return .cancelled }
            let reply: AuthReply
            do {
                reply = try await client.send(request, maxBodyBytes: Self.maxBodyBytes)
            } catch is CancellationError {
                return .cancelled
            } catch {
                // `expired` already ended the session; `refreshFailed`, `transport` and
                // `sessionChanged` keep it. Either way this mint failed, and nothing more.
                return .failed
            }
            guard isSignedIn else { return .cancelled }
            switch reply.status {
            case 200:
                guard let minted = Self.minted(reply.body) else { return .failed }
                // Compared only for equality. A server older than #204 names no account.
                if let account = minted.accountID, account != scope.session.flatMap(accountID) { return .failed }
                return .code(minted.code)
            case 429:
                // AGENTS.md: wait that long and retry silently, within the budget.
                let delay = Self.retryAfter(reply.retryAfter)
                guard retries < Self.maxRetries, waited + delay <= Self.maxRetryWait else { return .failed }
                retries += 1
                waited += delay
                guard await wait(delay, under: scope) else { return .cancelled }
            default:
                return .failed
            }
        }
    }

    /// True when the wait ran out; false when it was cancelled, or the sign-in ended, was
    /// replaced or the server changed meanwhile.
    private func wait(_ duration: Duration, under sent: SessionSnapshot) async -> Bool {
        let clock = clock, manager = client.manager
        return await withTaskGroup(of: Bool.self) { group in
            group.addTask { (try? await clock.sleep(for: duration)) != nil }
            group.addTask {
                for await now in await manager.states() where !now.isSameSignIn(as: sent) { return false }
                return false
            }
            let first = await group.next() ?? false
            group.cancelAll()
            return first && !Task.isCancelled
        }
    }

    private static func minted(_ body: Data) -> Minted? {
        guard body.count <= maxBodyBytes,
              let object = try? JSONSerialization.jsonObject(with: body) as? [String: Any],
              let code = object["code"] as? String,
              !code.trimmingCharacters(in: .whitespaces).isEmpty, code.count <= maxCodeLength else { return nil }
        let account = (object["account_id"] as? String).flatMap { $0.isEmpty ? nil : $0 }
        return Minted(code: code, accountID: account)
    }
}
