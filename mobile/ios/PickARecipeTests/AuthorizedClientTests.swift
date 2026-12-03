import XCTest
@testable import PickARecipe

/// Answers through `respond`, which may act before answering; records "url bearer".
private actor FakeHTTP: AuthHTTPClient {
    private(set) var sent: [String] = []
    private var respond: @Sendable (URLRequest) async -> Int = { request in
        switch request.value(forHTTPHeaderField: "Authorization") {
        case "Bearer SYNTHETIC-a1": 401
        default: 200
        }
    }

    func setRespond(_ handler: @escaping @Sendable (URLRequest) async -> Int) { respond = handler }

    func send(_ request: URLRequest, maxBodyBytes: Int) async throws -> AuthReply? {
        let bearer = request.value(forHTTPHeaderField: "Authorization") ?? "none"
        sent.append("\(request.url?.absoluteString ?? "") \(bearer)")
        return AuthReply(status: await respond(request), retryAfter: nil, body: Data())
    }

    func count(_ bearer: String) -> Int { sent.filter { $0.hasSuffix(" " + bearer) }.count }
}

/// Runs the body at once, after `onAcquire` (what happened while this process waited
/// for the lock) and before `onRelease` (what happens before the caller replays).
private final class FakeLock: RefreshLock, @unchecked Sendable {
    var onAcquire: (@Sendable () async throws -> Void)?
    var onRelease: (@Sendable () async throws -> Void)?

    func withLock<T: Sendable>(_ body: @Sendable () async throws -> T) async throws -> T {
        try await onAcquire?()
        let result = try await body()
        try await onRelease?()
        return result
    }
}

final class AuthorizedClientTests: XCTestCase {
    private let items = LockedItems()
    private lazy var store = KeychainCredentialStore(items: items)
    private let auth = FakeSessionAuth()
    private let http = FakeHTTP()
    private let lock = FakeLock()
    private lazy var manager = SessionManager(store: store, auth: auth)
    private lazy var client = AuthorizedClient(manager: manager, auth: auth, http: http, lock: lock)
    private let api = URLRequest(url: URL(string: serverA + "/api/recipes")!)

    override func setUp() async throws {
        try await manager.selectServer(serverA)
        let ticket = try await manager.beginSignIn(server: serverA)
        _ = try await manager.install(ticket, pair1)
    }

    private func send(_ request: URLRequest? = nil) async -> Result<Int, SessionError> {
        await Self.send(client, request ?? api)
    }

    /// Static, so concurrent child tasks capture only Sendable values.
    private static func send(_ client: AuthorizedClient, _ request: URLRequest) async -> Result<Int, SessionError> {
        do {
            return .success(try await client.send(request).status)
        } catch {
            return .failure(error as! SessionError)
        }
    }

    private func stored() throws -> TokenPair? {
        guard case let .found(session) = try store.readSession() else { return nil }
        return session.pair
    }

    func testTheBearerGoesOnlyToTheSelectedBase() async throws {
        let covered = ["https://example.com/recipes/api/recipes", "https://EXAMPLE.com:443/recipes/api/mobile/me",
                       "https://example.com/recipes/api/%72ecipes/"]
        let uncovered = ["http://example.com/recipes/api", "https://example.com:8443/recipes/api",
                         "https://example.com/recipesx/api", "https://example.com/other", "https://evil.example/recipes/api",
                         "https://user@example.com/recipes/api",
                         // Ambiguous, or a credential endpoint spelled another way.
                         "https://example.com/recipes/%2e%2e/admin", "https://example.com/recipes/%2E./admin",
                         "https://example.com/recipes/../admin", "https://example.com/recipes/./api",
                         "https://example.com/recipes//api", "https://example.com/recipes/api%5Cx",
                         serverA + "/api/mobile/auth/%6Cogin", serverA + "/api/mobile/auth%2Flogin",
                         serverA + "/api/mobile/auth/refresh/"]
            + AuthorizedClient.credentialPaths.map { serverA + $0 }
        await http.setRespond { _ in 200 }
        for url in covered + uncovered { _ = await send(URLRequest(url: URL(string: url)!)) }
        let sent = await http.sent
        XCTAssertEqual(sent, covered.map { "\($0) Bearer SYNTHETIC-a1" } + uncovered.map { "\($0) none" })
        try await manager.selectServer(serverB)
        let afterSwitch = await send()
        XCTAssertEqual(afterSwitch, .success(200))
        let last = await http.sent.last
        XCTAssertEqual(last, "\(serverA)/api/recipes none", "a session is never sent once another server is selected")
    }

    func testConcurrent401sShareExactlyOneRefreshThenReplay() async throws {
        let (client, http, auth, api) = (self.client, self.http, self.auth, self.api)
        await auth.enqueue(.success(pair2))
        await auth.hold()
        let results = await withTaskGroup(of: Result<Int, SessionError>.self) { group in
            for _ in 0..<5 { group.addTask { await Self.send(client, api) } }
            await eventually { await http.count("Bearer SYNTHETIC-a1") == 5 }
            await auth.release()
            return await group.reduce(into: [Result<Int, SessionError>]()) { $0.append($1) }
        }
        XCTAssertEqual(results, Array(repeating: .success(200), count: 5))
        let refreshed = await auth.refreshed
        XCTAssertEqual(refreshed, ["SYNTHETIC-r1"])
        let replays = await http.count("Bearer SYNTHETIC-a2")
        XCTAssertEqual(replays, 5)
        XCTAssertEqual(try stored(), pair2)
    }

    func testSignOutDuringAFlightInstallsNothingAndReplaysNothing() async throws {
        let (client, auth, api) = (self.client, self.auth, self.api)
        await auth.enqueue(.success(pair2))
        await auth.hold()
        async let result = Self.send(client, api)
        await eventually { await auth.refreshed.count == 1 }
        try await manager.signOut()
        await auth.release()
        let outcome = await result
        XCTAssertEqual(outcome, .failure(.sessionChanged))
        let sent = await http.sent
        XCTAssertEqual(sent, ["\(serverA)/api/recipes Bearer SYNTHETIC-a1"], "no replay with either pair")
        XCTAssertNil(try stored())
        await eventually { await auth.loggedOut.contains("\(serverA) SYNTHETIC-r2") }
    }

    func testAServerSwitchDuringAFlightSendsTheLatePairNowhere() async throws {
        let (client, auth, api) = (self.client, self.auth, self.api)
        await auth.enqueue(.success(pair2))
        await auth.hold()
        async let result = Self.send(client, api)
        await eventually { await auth.refreshed.count == 1 }
        try await manager.selectServer(serverB)
        await auth.release()
        let outcome = await result
        XCTAssertEqual(outcome, .failure(.sessionChanged))
        let sent = await http.sent
        XCTAssertEqual(sent.count, 1)
        let loggedOut = await auth.loggedOut
        XCTAssertEqual(loggedOut, [])
        let snapshot = await manager.snapshot
        XCTAssertEqual(snapshot.session?.pair, pair1, "the rotated pair was not published either")
    }

    func testAPersistFailurePublishesNothingAndReplaysNothing() async throws {
        await auth.enqueue(.success(pair2))
        items.failWrites(true)
        let outcome = await send()
        XCTAssertEqual(outcome, .failure(.refreshFailed))
        let snapshot = await manager.snapshot
        XCTAssertEqual(snapshot.session?.pair, pair1)
        let replays = await http.count("Bearer SYNTHETIC-a2")
        XCTAssertEqual(replays, 0)
    }

    func testA5xxOrMalformedReplyKeepsThePairAndA400EndsItOnce() async throws {
        let events = await manager.signedOutEvents()
        await auth.enqueue(.failure(.rejected(status: 503)))
        await auth.enqueue(.failure(.malformed))
        await auth.enqueue(.failure(.transport))
        await auth.enqueue(.failure(.rejected(status: 400)))
        for _ in 0..<3 {
            let kept = await send()
            XCTAssertEqual(kept, .failure(.refreshFailed))
            XCTAssertEqual(try stored(), pair1)
        }
        let ended = await send()
        XCTAssertEqual(ended, .failure(.expired))
        XCTAssertNil(try stored())
        let refreshed = await auth.refreshed
        XCTAssertEqual(refreshed, Array(repeating: "SYNTHETIC-r1", count: 4), "retried with the same token")
        let after = await send()
        XCTAssertEqual(after, .success(200), "signed out: sent without a bearer")
        var iterator = events.makeAsyncIterator()
        let event = await iterator.next()
        XCTAssertEqual(event?.reason, .expired)
    }

    func testAPairAnotherProcessRotatedIsUsedWithoutARefresh() async throws {
        let store = self.store
        let signInID = try XCTUnwrap(manager.current.session).signInID
        lock.onAcquire = { try store.writeSession(Session(server: serverA, pair: pair2, signInID: signInID)) }
        let outcome = await send()
        XCTAssertEqual(outcome, .success(200))
        let refreshed = await auth.refreshed
        XCTAssertEqual(refreshed, [])
        let snapshot = await manager.snapshot
        XCTAssertEqual(snapshot.session?.pair, pair2)
    }

    func testARefusedReplayKeepsThePair() async throws {
        await auth.enqueue(.success(pair2))
        await http.setRespond { _ in 401 }
        let outcome = await send()
        XCTAssertEqual(outcome, .failure(.refreshFailed))
        let sent = await http.sent.count
        XCTAssertEqual(sent, 2, "replayed once")
        XCTAssertEqual(try stored(), pair2)
    }

    func testA401AfterAnotherAccountSignedInSpendsNothingOfIt() async throws {
        let manager = self.manager
        await http.setRespond { request in
            guard request.value(forHTTPHeaderField: "Authorization") == "Bearer SYNTHETIC-a1" else { return 200 }
            _ = try? await manager.signOut(remote: false)
            if let ticket = try? await manager.beginSignIn(server: serverA) { _ = try? await manager.install(ticket, pair2) }
            return 401
        }
        let outcome = await send()
        XCTAssertEqual(outcome, .failure(.sessionChanged))
        let refreshed = await auth.refreshed
        XCTAssertEqual(refreshed, [])
        let replays = await http.count("Bearer SYNTHETIC-a2")
        XCTAssertEqual(replays, 0)
        XCTAssertEqual(try stored(), pair2)
    }

    func testTheFileLockExcludesASecondHolderAndTimesOut() async throws {
        let url = FileManager.default.temporaryDirectory.appending(path: "refresh-\(UUID().uuidString).lock")
        let held = FileRefreshLock(url: url, timeout: .seconds(5))
        let waiter = FileRefreshLock(url: url, timeout: .milliseconds(100))
        let result = try await held.withLock { () async throws -> Bool in
            do {
                _ = try await waiter.withLock { true }
                return false
            } catch is RefreshLockTimeout {
                return true
            }
        }
        XCTAssertTrue(result)
        let again = try await waiter.withLock { 1 }
        XCTAssertEqual(again, 1, "released after the body")
    }

    // MARK: - Review interleavings

    /// The app installed another account on the same server while this process waited
    /// for the lock: its pair is not this sign-in's rotation.
    func testAnotherSignInStoredMeanwhileIsNeitherAdoptedNorRefreshed() async throws {
        let store = self.store
        lock.onAcquire = { try store.writeSession(Session(server: serverA, pair: pair2)) }
        let outcome = await send()
        XCTAssertEqual(outcome, .failure(.sessionChanged))
        let refreshed = await auth.refreshed
        XCTAssertEqual(refreshed, [])
        let replays = await http.count("Bearer SYNTHETIC-a2")
        XCTAssertEqual(replays, 0)
        let snapshot = await manager.snapshot
        XCTAssertEqual(snapshot.session?.pair, pair1)
    }

    /// A sign-out, or a switch away and back, while the flight waits for the lock: the
    /// refresh token is never sent.
    func testAFlightFencedWhileWaitingForTheLockSendsNoRefresh() async throws {
        let manager = self.manager
        let fences: [@Sendable () async throws -> Void] = [
            {
                try await manager.selectServer(serverB)
                try await manager.selectServer(serverA)
            },
            { _ = try await manager.signOut(remote: false) },
        ]
        for fence in fences {
            lock.onAcquire = fence
            let outcome = await send()
            XCTAssertEqual(outcome, .failure(.sessionChanged))
        }
        let refreshed = await auth.refreshed
        XCTAssertEqual(refreshed, [])
        let sent = await http.sent.count
        XCTAssertEqual(sent, 2, "only the two first requests")
    }

    /// A sign-out after the rotated pair is stored but before the replay starts: the
    /// replay is not sent.
    func testASignOutBeforeTheReplayStartsSendsNoReplay() async throws {
        let manager = self.manager
        await auth.enqueue(.success(pair2))
        lock.onRelease = { _ = try await manager.signOut() }
        let outcome = await send()
        XCTAssertEqual(outcome, .failure(.sessionChanged))
        let replays = await http.count("Bearer SYNTHETIC-a2")
        XCTAssertEqual(replays, 0)
        let loggedOut = await auth.loggedOut
        XCTAssertEqual(loggedOut, ["\(serverA) SYNTHETIC-r2"], "the stored, rotated pair is the one ended")
    }
}
