import XCTest
@testable import PickARecipe

final class SessionManagerTests: XCTestCase {
    private let items = LockedItems()
    private lazy var store = KeychainCredentialStore(items: items)
    private let auth = FakeSessionAuth()
    private let now = Date(timeIntervalSince1970: 1_000_000)
    private lazy var manager = SessionManager(store: store, auth: auth) { [now] in now }

    private func pending(_ server: String = serverA, state: String = "s") -> PendingSignIn {
        PendingSignIn(server: server, state: state, verifier: "SYNTHETIC-verifier", createdAt: now)
    }

    /// Signs in to `server` with `pair` through the public path.
    private func signIn(_ server: String = serverA, _ pair: TokenPair = pair1) async throws -> SessionSnapshot {
        try await manager.selectServer(server)
        let ticket = try await manager.beginSignIn(server: server)
        guard case let .installed(snapshot) = try await manager.install(ticket, pair) else {
            XCTFail("not installed")
            return await manager.snapshot
        }
        return snapshot
    }

    func testLoadPublishesTheStoredSessionAndARecoveryClearsBoth() async throws {
        try store.writeSession(Session(server: serverA, pair: pair1))
        try store.savePending(pending(state: "live"))
        let loaded = try await manager.load()
        XCTAssertEqual(loaded.session, Session(server: serverA, pair: pair1))
        XCTAssertEqual(loaded.generation, 1)

        try items.write(Data("{".utf8), KeychainCredentialStore.pendingAccount)
        let reset = try await manager.load()
        XCTAssertNil(reset.session, "a reset publishes no session, even one that read intact")
        XCTAssertEqual(try store.readSession(), .empty)
        XCTAssertEqual(try store.readPending(), .empty)
    }

    func testInstallPublishesOnlyAfterTheWriteAndRevokesAPairItCannotStore() async throws {
        try await manager.selectServer(serverA)
        let ticket = try await manager.beginSignIn(server: serverA)
        items.failWrites(true)
        do {
            _ = try await manager.install(ticket, pair1)
            XCTFail("the write failed")
        } catch {}
        let snapshot = await manager.snapshot
        XCTAssertNil(snapshot.session)
        let loggedOut = await auth.loggedOut
        XCTAssertEqual(loggedOut, ["\(serverA) SYNTHETIC-r1"])
    }

    func testReplacingARetainedPairEndsItsFamilyFirst() async throws {
        let first = try await signIn()
        let second = try await signIn(serverA, pair2)
        XCTAssertEqual(second.generation, first.generation + 1)
        let loggedOut = await auth.loggedOut
        XCTAssertEqual(loggedOut, ["\(serverA) SYNTHETIC-r1"])
        XCTAssertEqual(try store.readSession(), .found(Session(server: serverA, pair: pair2)))
    }

    func testALateCallbackAfterSignOutClaimsNothingAndALateInstallIsRevoked() async throws {
        try await manager.selectServer(serverA)
        let ticket = try await manager.beginSignIn(server: serverA)
        let saved = try await manager.savePendingIfCurrent(ticket, pending())
        XCTAssertTrue(saved)
        try await manager.signOut()
        let claimed = try await manager.claimCallback(server: serverA, state: "s", now: now)
        XCTAssertNil(claimed)
        XCTAssertEqual(try store.readPending(), .empty)
        let result = try await manager.install(ticket, pair1)
        XCTAssertEqual(result, .superseded)
        let snapshot = await manager.snapshot
        XCTAssertNil(snapshot.session)
        let loggedOut = await auth.loggedOut
        XCTAssertEqual(loggedOut, ["\(serverA) SYNTHETIC-r1"])
    }

    func testAClaimedCallbackFinishesUnderItsOwnTicket() async throws {
        try await manager.selectServer(serverA)
        let ticket = try await manager.beginSignIn(server: serverA)
        _ = try await manager.savePendingIfCurrent(ticket, pending())
        let wrongServer = try await manager.claimCallback(server: serverB, state: "s", now: now)
        XCTAssertNil(wrongServer)
        let claimed = try await manager.claimCallback(server: serverA, state: "s", now: now)
        XCTAssertEqual(claimed?.pending, pending())
        let stale = try await manager.install(ticket, pair2)
        XCTAssertEqual(stale, .superseded, "claiming made the browser ticket stale")
        let claimedTicket = try XCTUnwrap(claimed).ticket
        let result = try await manager.install(claimedTicket, pair1)
        guard case .installed = result else { return XCTFail("\(result)") }
    }

    func testAPairFinishedAfterAServerSwitchIsDroppedUnsent() async throws {
        try await manager.selectServer(serverA)
        let ticket = try await manager.beginSignIn(server: serverA)
        try await manager.selectServer(serverB)
        let result = try await manager.install(ticket, pair1)
        XCTAssertEqual(result, .superseded)
        let loggedOut = await auth.loggedOut
        XCTAssertEqual(loggedOut, [], "never sent anywhere once the user moved to another server")
    }

    func testSignOutPostsTheCapturedTokenToItsIssuerAndClearsEvenOffline() async throws {
        let signedIn = try await signIn()
        try await manager.selectServer(serverB)
        await auth.setLogoutAnswer(.transport)
        let events = await manager.signedOutEvents()
        let stale = try await manager.signOut(expected: signedIn.generation - 1)
        XCTAssertFalse(stale)
        let done = try await manager.signOut(expected: signedIn.generation)
        XCTAssertTrue(done)
        try await manager.signOut()
        let loggedOut = await auth.loggedOut
        XCTAssertEqual(loggedOut, ["\(serverA) SYNTHETIC-r1"], "to the server that issued it, once")
        XCTAssertEqual(try store.readSession(), .empty)
        var iterator = events.makeAsyncIterator()
        let event = await iterator.next()
        XCTAssertEqual(event, SignedOut(reason: .user, generation: signedIn.generation + 1))
    }

    func testReplaceAndClearIfOnlyActOnTheSnapshotTheyExpect() async throws {
        let signedIn = try await signIn()
        let rotated = try await manager.replace(signedIn, with: pair2)
        XCTAssertEqual(rotated?.session?.pair, pair2)
        XCTAssertEqual(rotated?.generation, signedIn.generation, "a rotation keeps the generation")
        let stale = try await manager.replace(signedIn, with: pair1)
        XCTAssertNil(stale)
        let staleClear = try await manager.clearIf(signedIn)
        XCTAssertFalse(staleClear)
        items.failWrites(true)
        do {
            _ = try await manager.replace(rotated ?? signedIn, with: pair1)
            XCTFail("the write failed")
        } catch {}
        let kept = await manager.snapshot
        XCTAssertEqual(kept, rotated, "nothing is published without the write")
        let cleared = try await manager.clearIf(kept)
        XCTAssertTrue(cleared)
        XCTAssertEqual(try store.readSession(), .empty)
    }
}
