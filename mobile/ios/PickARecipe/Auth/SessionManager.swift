import Foundation
import Synchronization

/// The selected server, its signed-in session and the generation, which changes on
/// every sign-in and sign-out but not on a rotation. `selection` changes whenever the
/// selected server does, so after A → B → A an old snapshot is still not current; the
/// generation alone decides which sign-out owns the stored session.
struct SessionSnapshot: Sendable, Equatable {
    var server: String?
    var session: Session?
    var generation: Int
    var selection = 0
}

/// One sign-in attempt. Stale once another starts, the server changes, or a sign-out
/// or install happens. Only this file can make one.
struct AuthTicket: Sendable, Equatable {
    let server: String
    /// The generation when the ticket was made, for the UI's own check.
    let generation: Int
    fileprivate let attempt: Int
}

struct SignedOut: Sendable, Equatable {
    enum Reason: Sendable { case user, expired }
    let reason: Reason
    let generation: Int
}

enum InstallResult: Sendable, Equatable {
    case installed(SessionSnapshot)
    /// The attempt was overtaken: the pair was revoked on the same server, or dropped
    /// after a switch.
    case superseded
}

struct ClaimedCallback: Sendable, Equatable {
    let pending: PendingSignIn
    let ticket: AuthTicket
}

enum StoredCheck: Sendable, Equatable { case current, adopted, superseded }

/// The calls the session needs from the server. `AuthAPI` is the real one.
protocol SessionAuth: Sendable {
    func refresh(server: String, refreshToken: String) async throws -> AuthResult<TokenPair>
    func logout(server: String, refreshToken: String) async throws -> AuthError?
}

extension AuthAPI: SessionAuth {}

/// The only writer of the stored session in the process, ported from Android's
/// auth/SessionManager.kt.
///
/// Android needs two locks, one for memory and one for disk. Here the Keychain calls
/// are synchronous, so each check and the write it guards run in one actor turn with
/// nothing interleaved. The suspensions are logout calls and waits for an install or
/// sign-out under way, and every method rechecks what it expects after one, since the
/// actor is reentrant: a sign-out can always fence a request still waiting for its answer. A pair is published
/// only after it is in the Keychain.
actor SessionManager {
    private let store: any CredentialStore
    private let auth: any SessionAuth
    private let clock: @Sendable () -> Date

    /// The source of truth: route on a nil `session` and on the generation.
    private(set) var snapshot = SessionSnapshot(server: nil, session: nil, generation: 0)
    /// `snapshot`, readable without a hop, so a request is checked right before it starts.
    private let mirror = Mutex(SessionSnapshot(server: nil, session: nil, generation: 0))
    private var attempt = 0
    private var closing = 0
    /// True when a clear of the session failed, or is under way: the Keychain may still
    /// hold a session memory dropped, and the next `load()` finishes the clear.
    private var uncleared = false
    /// The same for the browser attempt. While set, no callback may claim the record.
    private var attemptUncleared = false
    /// The attempt whose browser record was last stored.
    private var savedAttempt = 0
    /// The sign-out in progress. It alone clears the session it fenced; a second call
    /// joins it rather than clearing before its remote logout.
    private var signingOut: (generation: Int, task: Task<Void, any Error>)?
    /// Set while an install ends the retained family and commits. Ticket changes wait
    /// for it, so a revoked family is never left published; sign-out does not wait.
    private var committing = false
    private var commitWaiters: [CheckedContinuation<Void, Never>] = []
    private var stateObservers = Observers<SessionSnapshot>()
    /// The one refresh in flight and the snapshot it renews.
    private var flight: (expected: SessionSnapshot, task: Task<RefreshOutcome, Never>)?
    private var signedOutObservers = Observers<SignedOut>()

    init(store: any CredentialStore, auth: any SessionAuth, clock: @escaping @Sendable () -> Date = { Date() }) {
        self.store = store
        self.auth = auth
        self.clock = clock
    }

    /// The current snapshot, then every change.
    func states() -> AsyncStream<SessionSnapshot> {
        stateObservers.add(self, first: snapshot) { await $0.dropStateObserver($1) }
    }

    /// Why a session ended, once per fenced session; a sign-out without a session
    /// emits nothing. Not replayed: route on `states()`, read this for the reason.
    func signedOutEvents() -> AsyncStream<SignedOut> {
        signedOutObservers.add(self, first: nil) { await $0.dropSignedOutObserver($1) }
    }

    /// Reads the stored session. A record that had to be reset clears both and
    /// publishes no session, even one that read intact; an expired browser attempt is
    /// dropped. A clear that a finished sign-out or expiry failed is retried first,
    /// never one a sign-out still owns. Throws a Keychain failure.
    @discardableResult
    func load() throws -> SessionSnapshot {
        if closing == 0, uncleared { try clearSession() }
        if closing == 0, attemptUncleared { try clearPending() }
        let stored = try store.readSession()
        let record = try store.readPending()
        let recovered = stored == .recovered || record == .recovered
        if recovered {
            try clearSession()
            try clearPending()
        } else if case let .found(pending) = record, pending.isExpired(at: clock()) {
            try clearPending()
        }
        var session: Session?
        if !recovered, case let .found(value) = stored { session = value }
        // A sign-out still closing must not see its session come back.
        if closing == 0, recovered || snapshot.session != session {
            var next = snapshot
            next.session = session
            next.generation += 1
            publish(next)
        }
        return snapshot
    }

    /// Invalidates every ticket and snapshot when the base changes, and the previous
    /// server's browser attempt. The first selection at startup keeps it, so a callback
    /// that cold-starts the app can still be claimed.
    func selectServer(_ server: String) async throws {
        await waitForCommit()
        let previous = snapshot.server
        guard previous != server else { return }
        attempt += 1
        var next = snapshot
        next.server = server
        next.selection += 1
        publish(next)
        if previous != nil { try clearPending() }
    }

    /// A new attempt for `server`: the previous browser attempt ends, a retained pair stays.
    func beginSignIn(server: String) async throws -> AuthTicket {
        await waitForCommit()
        attempt += 1
        let ticket = AuthTicket(server: server, generation: snapshot.generation, attempt: attempt)
        try clearPending()
        return ticket
    }

    /// Stores `record` only while `ticket` is current; false if it was overtaken.
    func savePendingIfCurrent(_ ticket: AuthTicket, _ record: PendingSignIn) throws -> Bool {
        guard isCurrent(ticket), record.server == ticket.server else { return false }
        try store.savePending(record)
        // The current attempt's record replaced whatever a failed clear left behind.
        savedAttempt = ticket.attempt
        attemptUncleared = false
        return true
    }

    /// Takes the matching live record for the selected `server`, with a fresh ticket
    /// to finish it under. Nil while a sign-out is closing or an ended attempt's record
    /// may still be stored.
    func claimCallback(server: String, state: String, now: Date? = nil) async throws -> ClaimedCallback? {
        await waitForCommit()
        guard closing == 0, !attemptUncleared, snapshot.server == server,
              let record = try store.takePending(server: server, state: state, now: now ?? clock()) else { return nil }
        attempt += 1
        return ClaimedCallback(pending: record,
                               ticket: AuthTicket(server: server, generation: snapshot.generation, attempt: attempt))
    }

    /// Stores `pair` as the session for `ticket` and publishes it under a new
    /// generation. A retained pair is ended on its own server first. A pair that can't
    /// be installed is revoked, except after a server switch, when it is dropped.
    /// Throws, after revoking the pair, if the write fails; a retained pair already
    /// ended is then signed out too.
    func install(_ ticket: AuthTicket, _ pair: TokenPair) async throws -> InstallResult {
        await waitForCommit()
        guard isCurrent(ticket) else {
            await revokeUnlessSwitched(ticket, pair)
            return .superseded
        }
        committing = true
        defer { endCommit() }
        let retained = snapshot.session
        if let retained { await endFamily(retained.server, retained.pair.refreshToken) }
        // Only a sign-out can have overtaken the ticket meanwhile, and it fenced the
        // retained session itself.
        guard isCurrent(ticket) else {
            await revokeUnlessSwitched(ticket, pair)
            return .superseded
        }
        let session = Session(server: ticket.server, pair: pair)
        do {
            try store.writeSession(session)
        } catch {
            if let retained, snapshot.session == retained {
                let fenced = fence()
                signedOutObservers.yield(SignedOut(reason: .expired, generation: fenced))
                try? clearSession(ifGeneration: fenced)
            }
            await revokeUnlessSwitched(ticket, pair)
            throw error
        }
        attempt += 1
        uncleared = false
        var next = snapshot
        next.session = session
        next.generation += 1
        publish(next)
        return .installed(snapshot)
    }

    /// Stores a rotated pair if `expected` is still the snapshot and the Keychain still
    /// holds its pair, keeping the generation. Nil if either changed; another process
    /// may have cleared it. Throws if the write fails, and then publishes nothing.
    func replace(_ expected: SessionSnapshot, with next: TokenPair) throws -> SessionSnapshot? {
        guard snapshot == expected, let session = expected.session,
              case let .found(stored) = try store.readSession(), stored == session else { return nil }
        let rotated = Session(server: session.server, pair: next, signInID: session.signInID)
        try store.writeSession(rotated)
        var published = expected
        published.session = rotated
        publish(published)
        return snapshot
    }

    /// Ends `expected`'s session locally, for a refused refresh: no remote logout.
    /// Fences it, emits `.expired`, then clears the Keychain. False if the snapshot
    /// changed.
    func clearIf(_ expected: SessionSnapshot) throws -> Bool {
        guard expected.session != nil, snapshot == expected else { return false }
        let fenced = fence()
        signedOutObservers.yield(SignedOut(reason: .expired, generation: fenced))
        try clearSession(ifGeneration: fenced)
        return true
    }

    /// Fences the session and any attempt at once, then ends the session on the
    /// server that issued it (`remote`) before clearing the device, which happens even
    /// when that fails or the device is offline. A call made while that is under way,
    /// with nothing installed since, joins it. False when `expected` is no longer the
    /// generation. Throws if a clear fails; calling again retries it.
    @discardableResult
    func signOut(remote: Bool = true, expected: Int? = nil) async throws -> Bool {
        if let active = signingOut, active.generation == snapshot.generation {
            if let expected, expected != active.generation, expected != active.generation - 1 { return false }
            try await active.task.value
            return true
        }
        if let expected, snapshot.generation != expected { return false }
        closing += 1
        let captured = snapshot.session
        let fenced = fence()
        attempt += 1
        let fencedAttempt = attempt
        if captured != nil { signedOutObservers.yield(SignedOut(reason: .user, generation: fenced)) }
        // Its own task: a cancelled caller can't stop it between the logout and the clear.
        let task = Task {
            try await self.finishSignOut(captured, remote: remote, fenced: fenced, fencedAttempt: fencedAttempt)
        }
        signingOut = (fenced, task)
        try await task.value
        return true
    }

    // MARK: - Refresh

    /// Joins the refresh of `expected`, or starts `perform` as it. Nil when `expected`
    /// is no longer the snapshot, for the caller to recheck. The check and the join are
    /// one actor turn, so a caller that read the old pair can't start a second refresh
    /// after the first has published. The flight is its own task: no caller's
    /// cancellation stops it, and the actor is free while it waits on the network.
    func refreshFlight(for expected: SessionSnapshot,
                       perform: @escaping @Sendable () async -> RefreshOutcome) -> Task<RefreshOutcome, Never>? {
        guard snapshot == expected, expected.session != nil else { return nil }
        if let flight, flight.expected == expected { return flight.task }
        let task = Task { [weak self] in
            let outcome = await perform()
            await self?.landed(expected)
            return outcome
        }
        flight = (expected, task)
        return task
    }

    /// The snapshot as of the last actor turn, read synchronously.
    nonisolated var current: SessionSnapshot { mirror.withLock { $0 } }

    /// Inside the refresh lock: what the Keychain holds for `expected`. Another process
    /// (the Share Extension) may have rotated the same sign-in while this one waited, and
    /// its pair is then adopted, already stored, under the same generation. Anything else
    /// (a sign-out, a switch, another account, an empty item) is `superseded`, and the
    /// caller must not spend the refresh token.
    func checkStored(_ expected: SessionSnapshot) throws -> StoredCheck {
        guard snapshot == expected, let mine = expected.session,
              case let .found(stored) = try store.readSession(),
              stored.server == mine.server, stored.signInID == mine.signInID else { return .superseded }
        guard stored.pair != mine.pair else { return .current }
        var next = expected
        next.session = stored
        publish(next)
        return .adopted
    }

    private func landed(_ expected: SessionSnapshot) {
        if flight?.expected == expected { flight = nil }
    }

    // MARK: - Private

    private func finishSignOut(_ captured: Session?, remote: Bool, fenced: Int, fencedAttempt: Int) async throws {
        defer {
            closing -= 1
            if signingOut?.generation == fenced { signingOut = nil }
        }
        if remote, let captured { await endFamily(captured.server, captured.pair.refreshToken) }
        var attemptFailure: (any Error)?
        // Spare only a record a newer attempt stored after the fence.
        if savedAttempt <= fencedAttempt {
            do { try clearPending() } catch { attemptFailure = error }
        }
        try clearSession(ifGeneration: fenced)
        if let attemptFailure { throw attemptFailure }
    }

    private func isCurrent(_ ticket: AuthTicket) -> Bool {
        ticket.attempt == attempt && ticket.server == snapshot.server
    }

    /// Drops the session from memory under a new generation, which it returns.
    private func fence() -> Int {
        var next = snapshot
        next.session = nil
        next.generation += 1
        publish(next)
        return next.generation
    }

    /// A newer sign-in owns the item once the generation has moved on.
    private func clearSession(ifGeneration fenced: Int) throws {
        guard snapshot.generation == fenced else { return }
        try clearSession()
    }

    /// Each mark is set before its delete and dropped only once the delete succeeds.
    private func clearSession() throws {
        uncleared = true
        try store.clearSession()
        uncleared = false
    }

    private func clearPending() throws {
        attemptUncleared = true
        try store.clearPending()
        attemptUncleared = false
    }

    private func waitForCommit() async {
        while committing { await withCheckedContinuation { commitWaiters.append($0) } }
    }

    private func endCommit() {
        committing = false
        let waiters = commitWaiters
        commitWaiters = []
        waiters.forEach { $0.resume() }
    }

    private func publish(_ next: SessionSnapshot) {
        snapshot = next
        mirror.withLock { $0 = next }
        stateObservers.yield(next)
    }

    /// Never sends a pair to a host the user has switched to.
    private func revokeUnlessSwitched(_ ticket: AuthTicket, _ pair: TokenPair) async {
        if snapshot.server == ticket.server { await endFamily(ticket.server, pair.refreshToken) }
    }

    /// Best effort and bounded by `AuthAPI.logoutDeadline`. In its own task, so a
    /// cancelled caller can't leave a fenced session on disk or a new pair unrevoked.
    private func endFamily(_ server: String, _ refreshToken: String) async {
        let auth = self.auth
        await Task { _ = try? await auth.logout(server: server, refreshToken: refreshToken) }.value
    }

    private func dropStateObserver(_ id: Int) { stateObservers.remove(id) }
    private func dropSignedOutObserver(_ id: Int) { signedOutObservers.remove(id) }
}

/// AsyncStream subscribers, kept by the actor that yields to them.
private struct Observers<Value: Sendable> {
    private var next = 0
    private var continuations: [Int: AsyncStream<Value>.Continuation] = [:]

    mutating func add<Owner: Actor>(_ owner: Owner, first: Value?,
                                    drop: @escaping @Sendable (Owner, Int) async -> Void) -> AsyncStream<Value> {
        let (stream, continuation) = AsyncStream.makeStream(of: Value.self, bufferingPolicy: .bufferingNewest(16))
        let id = next
        next += 1
        continuations[id] = continuation
        if let first { continuation.yield(first) }
        continuation.onTermination = { [weak owner] _ in
            guard let owner else { return }
            Task { await drop(owner, id) }
        }
        return stream
    }

    mutating func remove(_ id: Int) { continuations[id] = nil }

    func yield(_ value: Value) {
        for continuation in continuations.values { continuation.yield(value) }
    }
}
