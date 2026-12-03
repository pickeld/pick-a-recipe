import XCTest
@testable import PickARecipe

private final class MemoryKeyValues: KeyValueStore {
    var values: [String: String] = [:]
    func string(forKey key: String) -> String? { values[key] }
    func set(_ value: String, forKey key: String) { values[key] = value }
    func removeValue(forKey key: String) { values[key] = nil }
}

final class WebProfileTests: XCTestCase {
    private let signIn = "6F1C2B0A-3D4E-4F50-8A61-72839405A6B7"

    private func id(_ server: String, _ account: String?, signIn: String? = nil) -> UUID {
        WebProfile.identifier(server: server, accountID: account, signInID: signIn ?? self.signIn)
    }

    func testTheSameAccountOnTheSameServerAlwaysGetsTheSameStore() {
        XCTAssertEqual(id(serverA, "acct-1"), id(serverA, "acct-1", signIn: UUID().uuidString))
        XCTAssertNotEqual(id(serverA, "acct-1"), id(serverA, "acct-2"))
        XCTAssertNotEqual(id(serverA, "acct-1"), id(serverB, "acct-1"))
    }

    /// A server older than #204: a fresh store per sign-in.
    func testWithoutAnAccountTheSignInIDIsTheStore() throws {
        let expected = try XCTUnwrap(UUID(uuidString: signIn))
        XCTAssertEqual(id(serverA, nil), expected)
        XCTAssertEqual(id(serverA, ""), expected)
        XCTAssertNotEqual(id(serverA, nil, signIn: UUID().uuidString), expected)
        XCTAssertEqual(id(serverA, nil, signIn: "not-a-uuid"), id(serverB, nil, signIn: "not-a-uuid"))
    }

    /// Pinned, so a change to the derivation, which would orphan every account's data,
    /// fails here. Computed with Python's hashlib and uuid.
    func testKnownVectors() {
        XCTAssertEqual(id("https://example.com/recipes", "SYNTHETIC-account").uuidString,
                       "AC12729A-D1B5-565B-8827-77D0BDB92191")
        XCTAssertEqual(id(serverA, nil, signIn: "not-a-uuid").uuidString, "6FC2B403-419C-5976-9385-355720F26D74")
        let derived = id(serverA, "acct-1").uuid
        XCTAssertEqual(derived.6 >> 4, 5)
        XCTAssertEqual(derived.8 >> 6, 0b10)
    }

    func testTheLedgerSurvivesAReInit() throws {
        let suite = "WebProfileTests-\(UUID().uuidString)"
        let defaults = try XCTUnwrap(UserDefaults(suiteName: suite))
        defer { defaults.removePersistentDomain(forName: suite) }
        let a = UUID(), b = UUID()
        let ledger = StoreDeletionLedger(store: UserDefaultsKeyValueStore(defaults: defaults))
        ledger.add(a)
        ledger.add(b)
        ledger.add(a)
        let reopened = StoreDeletionLedger(store: UserDefaultsKeyValueStore(defaults: try XCTUnwrap(UserDefaults(suiteName: suite))))
        XCTAssertEqual(Set(reopened.pending()), [a, b])
        XCTAssertEqual(reopened.pending().count, 2)
        reopened.remove(a)
        XCTAssertEqual(ledger.pending(), [b])
        ledger.remove(b)
        XCTAssertEqual(ledger.pending(), [])
        XCTAssertNil(defaults.string(forKey: StoreDeletionLedger.key))
    }

    func testMalformedEntriesAreSkipped() {
        let store = MemoryKeyValues()
        let a = UUID()
        store.values[StoreDeletionLedger.key] = "soon,\(a.uuidString),,"
        XCTAssertEqual(StoreDeletionLedger(store: store).pending(), [a])
    }

    /// The ledger never blocks a sign-in: the store in use is kept, every other is retried.
    func testLaunchRetriesEveryPendingStoreButTheOneInUse() {
        let a = UUID(), b = UUID(), c = UUID()
        XCTAssertEqual(StoreDeletionLedger.idsToDelete(pending: [a, b, c], inUse: b), [a, c])
        XCTAssertEqual(StoreDeletionLedger.idsToDelete(pending: [a, b], inUse: nil), [a, b])
        XCTAssertEqual(StoreDeletionLedger.idsToDelete(pending: [a], inUse: c), [a])
        XCTAssertEqual(StoreDeletionLedger.idsToDelete(pending: [], inUse: a), [])
    }
}
