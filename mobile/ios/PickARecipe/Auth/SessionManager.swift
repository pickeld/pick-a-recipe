import Foundation

/// The selected server, its signed-in session and the generation, which changes on
/// every sign-in and sign-out but not on a rotation.
struct SessionSnapshot: Sendable, Equatable {
    var server: String?
    var session: Session?
    var generation: Int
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
/// nothing interleaved. The only suspensions are logout calls, and every method
/// rechecks what it expects after one, since the actor is reentrant: a sign-out can
/// always fence a request that is still waiting for its answer. A pair is published
/// only after it is in the Keychain.
actor SessionManager {
    private let store: any CredentialStore
    private let auth: any SessionAuth
    private let clock: @Sendable () -> Date

    /// The source of truth: route on a nil `session` and on the generation.
    private(set) var snapshot = SessionSnapshot(server: nil, session: nil, generation: 0)
    private var attempt = 0
    private var closing = 0
    /// True when the Keychain may still hold a session that memory dropped.
    private var uncleared = false
    /// True when it may still hold a browser attempt a sign-out or reset ended: no
    /// callback may claim it.
    private var attemptUncleared = false
    /// The attempt whose browser record was last stored.
    private var savedAttempt = 0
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
    /// dropped. A clear an earlier sign-out failed is finished first. Throws a
    /// Keychain failure.
    @discardableResult
    func load() throws -> SessionSnapshot {
        if uncleared { try clearSession() }
        if attemptUncleared { try clearPending() }
        let stored = try store.readSession()
        let record = try store.readPending()
        let recovered = stored == .recovered || record == .recovered
        if recovered {
            // Until both clears succeed, the next load repeats them.
            uncleared = true
            attemptUncleared = true
            try clearSession()
            try clearPending()
        } else if case let .found(pending) = record, pending.isExpired(at: clock()) {
            try clearPending()
        }
        var session: Session?
        if !recovered, case let .found(value) = stored { session = value }
        // A sign-out still clearing must not see its session come back.
        if closing == 0, recovered || snapshot.session != session {
            publish(SessionSnapshot(server: snapshot.server, session: session, generation: snapshot.generation + 1))
        }
        return snapshot
    }

    /// Invalidates every ticket when the base changes, and the previous server's
    /// browser attempt. The first selection at startup keeps it, so a callback that
    /// cold-starts the app can still be claimed.
    func selectServer(_ server: String) throws {
        let previous = snapshot.server
        guard previous != server else { return }
        attempt += 1
        publish(SessionSnapshot(server: server, session: snapshot.session, generation: snapshot.generation))
        if previous != nil { try clearPending() }
    }

    /// A new attempt for `server`: the previous browser attempt ends, a retained pair stays.
    func beginSignIn(server: String) throws -> AuthTicket {
        attempt += 1
        let ticket = AuthTicket(server: server, generation: snapshot.generation, attempt: attempt)
        try clearPending()
        return ticket
    }

    /// Stores `record` only while `ticket` is current; false if it was overtaken.
    func savePendingIfCurrent(_ ticket: AuthTicket, _ record: PendingSignIn) throws -> Bool {
        guard isCurrent(ticket), record.server == ticket.server else { return false }
        try store.savePending(record)
        savedAttempt = ticket.attempt
        return true
    }

    /// Takes the matching live record for the selected `server`, with a fresh ticket
    /// to finish it under. Nil while a sign-out is closing.
    func claimCallback(server: String, state: String, now: Date? = nil) throws -> ClaimedCallback? {
        guard closing == 0, !attemptUncleared, snapshot.server == server,
              let record = try store.takePending(server: server, state: state, now: now ?? clock()) else { return nil }
        attempt += 1
        return ClaimedCallback(pending: record,
                               ticket: AuthTicket(server: server, generation: snapshot.generation, attempt: attempt))
    }

    /// Stores `pair` as the session for `ticket` and publishes it under a new
    /// generation. A retained pair is ended on its own server first. A pair that can't
    /// be installed is revoked, except after a server switch, when it is dropped.
    /// Throws, after revoking the pair, if the write fails.
    func install(_ ticket: AuthTicket, _ pair: TokenPair) async throws -> InstallResult {
        if isCurrent(ticket), let retained = snapshot.session {
            await endFamily(retained.server, retained.pair.refreshToken)
        }
        // Rechecked after the await: a sign-out or switch may have happened meanwhile.
        guard isCurrent(ticket) else {
            await revokeUnlessSwitched(ticket, pair)
            return .superseded
        }
        let session = Session(server: ticket.server, pair: pair)
        do {
            try store.writeSession(session)
        } catch {
            await revokeUnlessSwitched(ticket, pair)
            throw error
        }
        attempt += 1
        uncleared = false
        publish(SessionSnapshot(server: ticket.server, session: session, generation: snapshot.generation + 1))
        return .installed(snapshot)
    }

    /// Stores a rotated pair if `expected` is still the snapshot and the Keychain still
    /// holds its pair, keeping the generation. Nil if either changed; another process
    /// may have cleared it. Throws if the write fails, and then publishes nothing.
    func replace(_ expected: SessionSnapshot, with next: TokenPair) throws -> SessionSnapshot? {
        guard snapshot == expected, let session = expected.session,
              case let .found(stored) = try store.readSession(), stored == session else { return nil }
        let rotated = Session(server: session.server, pair: next)
        try store.writeSession(rotated)
        publish(SessionSnapshot(server: expected.server, session: rotated, generation: expected.generation))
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
    /// when that fails or the device is offline. False when `expected` is no longer the
    /// generation. Throws if a clear fails; calling again retries it.
    @discardableResult
    func signOut(remote: Bool = true, expected: Int? = nil) async throws -> Bool {
        if let expected, snapshot.generation != expected { return false }
        closing += 1
        defer { closing -= 1 }
        let captured = snapshot.session
        let fenced = fence()
        attempt += 1
        let fencedAttempt = attempt
        if captured != nil { signedOutObservers.yield(SignedOut(reason: .user, generation: fenced)) }
        if remote, let captured { await endFamily(captured.server, captured.pair.refreshToken) }
        var attemptFailure: (any Error)?
        // Spare only a record a newer attempt stored after the fence.
        if savedAttempt <= fencedAttempt {
            do { try clearPending() } catch {
                attemptUncleared = true
                attemptFailure = error
            }
        }
        try clearSession(ifGeneration: fenced)
        if let attemptFailure { throw attemptFailure }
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

    /// Inside the refresh lock: another process (the Share Extension) may have rotated
    /// the pair while this one waited. Its pair is adopted, already stored, under the
    /// same generation. Nil if the Keychain still holds `expected`'s pair.
    func adoptStored(over expected: SessionSnapshot) throws -> SessionSnapshot? {
        guard snapshot == expected, let mine = expected.session,
              case let .found(stored) = try store.readSession(),
              stored.server == mine.server, stored.pair.refreshToken != mine.pair.refreshToken else { return nil }
        publish(SessionSnapshot(server: expected.server, session: stored, generation: expected.generation))
        return snapshot
    }

    private func landed(_ expected: SessionSnapshot) {
        if flight?.expected == expected { flight = nil }
    }

    // MARK: - Private

    private func isCurrent(_ ticket: AuthTicket) -> Bool {
        ticket.attempt == attempt && ticket.server == snapshot.server
    }

    /// Drops the session from memory under a new generation, which it returns.
    private func fence() -> Int {
        uncleared = true
        publish(SessionSnapshot(server: snapshot.server, session: nil, generation: snapshot.generation + 1))
        return snapshot.generation
    }

    /// A newer sign-in owns the item once the generation has moved on.
    private func clearSession(ifGeneration fenced: Int) throws {
        guard snapshot.generation == fenced else { return }
        try clearSession()
    }

    private func clearSession() throws {
        try store.clearSession()
        uncleared = false
    }

    private func clearPending() throws {
        try store.clearPending()
        attemptUncleared = false
    }

    private func publish(_ next: SessionSnapshot) {
        snapshot = next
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
