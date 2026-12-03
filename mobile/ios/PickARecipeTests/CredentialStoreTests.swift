import XCTest
import os
@testable import PickARecipe

/// Items in memory. Safe only behind the store's lock, which every instance shares.
private final class MemoryItems: KeychainItems, @unchecked Sendable {
    var values: [String: Data] = [:]
    var failure: OSStatus?

    func read(_ account: String) throws -> Data? {
        if let failure { throw KeychainError(status: failure) }
        return values[account]
    }

    func write(_ data: Data, _ account: String) throws { values[account] = data }
    func delete(_ account: String) throws { values[account] = nil }
}

final class CredentialStoreTests: XCTestCase {
    private let items = MemoryItems()
    private lazy var store = KeychainCredentialStore(items: items)
    private let session = Session(server: "https://example.com/recipes",
                                  pair: TokenPair(accessToken: "a", refreshToken: "r", expiresIn: 900))
    private let created = Date(timeIntervalSince1970: 1_000_000)
    private var pending: PendingSignIn {
        PendingSignIn(server: "https://example.com/recipes", state: "s", verifier: "v", createdAt: created)
    }

    func testRecordsRoundTripAndClearSeparately() throws {
        XCTAssertEqual(try store.readSession(), .empty)
        XCTAssertEqual(try store.readPending(), .empty)
        try store.writeSession(session)
        try store.savePending(pending)
        XCTAssertEqual(try store.readSession(), .found(session))
        XCTAssertEqual(try store.readPending(), .found(pending))
        try store.clearSession()
        XCTAssertEqual(try store.readSession(), .empty)
        XCTAssertEqual(try store.readPending(), .found(pending))
        try store.clearPending()
        XCTAssertEqual(try store.readPending(), .empty)
        try store.clearPending()
    }

    func testACorruptItemIsDeletedAndReportedOnce() throws {
        let bad = [Data("{".utf8), Data(), Data(#"{"server":"","pair":{"access_token":"a","refresh_token":"r","token_type":"Bearer","expires_in":1}}"#.utf8),
                   Data(#"{"server":"s","pair":{"access_token":"a","refresh_token":"r","token_type":"Bearer","expires_in":0}}"#.utf8)]
        for data in bad {
            items.values[KeychainCredentialStore.sessionAccount] = data
            XCTAssertEqual(try store.readSession(), .recovered)
            XCTAssertNil(items.values[KeychainCredentialStore.sessionAccount])
            XCTAssertEqual(try store.readSession(), .empty)
        }
        try store.savePending(PendingSignIn(server: "s", state: "s", verifier: "", createdAt: created))
        XCTAssertEqual(try store.takePending(server: "s", state: "s", now: created), nil)
        XCTAssertEqual(try store.readPending(), .empty)
    }

    func testOtherKeychainFailuresAreThrown() {
        items.failure = errSecInteractionNotAllowed
        XCTAssertThrowsError(try store.readSession()) {
            XCTAssertEqual($0 as? KeychainError, KeychainError(status: errSecInteractionNotAllowed))
        }
    }

    func testTakeOnlyAMatchingLiveAttempt() throws {
        try store.savePending(pending)
        XCTAssertNil(try store.takePending(server: "https://example.com", state: "s", now: created))
        XCTAssertNil(try store.takePending(server: pending.server, state: "other", now: created))
        XCTAssertEqual(try store.readPending(), .found(pending), "a mismatch leaves the attempt alone")
        XCTAssertEqual(try store.takePending(server: pending.server, state: "s", now: created.addingTimeInterval(599)),
                       pending)
        XCTAssertNil(try store.takePending(server: pending.server, state: "s", now: created), "taken once")

        for offset in [600.0, -1] {
            try store.savePending(pending)
            XCTAssertNil(try store.takePending(server: pending.server, state: "s", now: created.addingTimeInterval(offset)))
            XCTAssertEqual(try store.readPending(), .empty, "an expired match is removed: \(offset)")
        }
    }

    func testTwoStoresClaimACallbackOnce() throws {
        try store.savePending(pending)
        let stores = [store, KeychainCredentialStore(items: items)]
        let claims = OSAllocatedUnfairLock(initialState: 0)
        DispatchQueue.concurrentPerform(iterations: 40) { index in
            if (try? stores[index % 2].takePending(server: pending.server, state: "s", now: created)) ?? nil != nil {
                claims.withLock { $0 += 1 }
            }
        }
        XCTAssertEqual(claims.withLock { $0 }, 1)
    }

    func testClearPendingOnlyForItsState() throws {
        try store.savePending(pending)
        XCTAssertFalse(try store.clearPending(state: "other"))
        XCTAssertTrue(try store.clearPending(state: "s"))
        XCTAssertEqual(try store.readPending(), .empty)
    }

    /// The real Keychain. An unsigned simulator build may have no Keychain entitlement.
    func testSystemKeychainRoundTrip() throws {
        let keychain = SystemKeychain(service: "com.pickel.pickarecipe.tests", accessGroup: nil)
        let real = KeychainCredentialStore(items: keychain)
        do {
            try real.writeSession(session)
        } catch let error as KeychainError where error.status == errSecMissingEntitlement {
            throw XCTSkip("The Keychain needs an entitlement this unsigned build lacks (errSecMissingEntitlement, -34018)")
        }
        defer { try? real.clearSession() }
        XCTAssertEqual(try real.readSession(), .found(session))
        try real.writeSession(Session(server: "https://other.example", pair: session.pair))
        XCTAssertEqual(try real.readSession(), .found(Session(server: "https://other.example", pair: session.pair)))
        try real.clearSession()
        XCTAssertEqual(try real.readSession(), .empty)
    }
}
