import CryptoKit
import Foundation

/// The WebView profile (`WKWebsiteDataStore(forIdentifier:)`) a sign-in loads in. One
/// per account, so each account keeps its own cookies and offline data (P2-11's
/// Shopping queue survives an expiry), and no account ever loads in another's store.
enum WebProfile {
    /// Deterministic per server and `account_id` (#204). From a server older than #204
    /// there is no id, and each sign-in gets a fresh store: its `signInID`, or a UUID
    /// derived from it when it is not one.
    static func identifier(server: String, accountID: String?, signInID: String) -> UUID {
        if let accountID, !accountID.isEmpty { return derived(server + "\n" + accountID) }
        return UUID(uuidString: signInID) ?? derived("sign-in\n" + signInID)
    }

    /// The first 16 bytes of SHA-256, with the RFC 4122 version (5) and variant bits set.
    static func derived(_ text: String) -> UUID {
        var b = Array(SHA256.hash(data: Data(text.utf8)).prefix(16))
        b[6] = (b[6] & 0x0F) | 0x50
        b[8] = (b[8] & 0x3F) | 0x80
        return UUID(uuid: (b[0], b[1], b[2], b[3], b[4], b[5], b[6], b[7],
                           b[8], b[9], b[10], b[11], b[12], b[13], b[14], b[15]))
    }
}

/// The profiles still to delete, kept across launches. On sign-out, a server switch or
/// a revocation the shell tears down the WebViews, adds the old id here, then deletes
/// the store best-effort; a failed or interrupted deletion is retried at launch. It
/// never blocks a sign-in.
struct StoreDeletionLedger {
    static let key = "web.stores_to_delete"

    let store: any KeyValueStore

    func add(_ id: UUID) { write(Set(pending()).union([id])) }

    func remove(_ id: UUID) { write(Set(pending()).subtracting([id])) }

    /// Sorted, so retries run in a stable order; malformed entries are skipped.
    func pending() -> [UUID] {
        let text = store.string(forKey: Self.key) ?? ""
        return text.split(separator: ",").compactMap { UUID(uuidString: String($0)) }
            .sorted { $0.uuidString < $1.uuidString }
    }

    /// At launch: every pending store except the one in use. A sign-in owns that one
    /// again, and the shell takes it off the ledger instead.
    static func idsToDelete(pending: [UUID], inUse: UUID?) -> [UUID] {
        pending.filter { $0 != inUse }
    }

    private func write(_ ids: Set<UUID>) {
        if ids.isEmpty {
            store.removeValue(forKey: Self.key)
        } else {
            store.set(ids.map(\.uuidString).sorted().joined(separator: ","), forKey: Self.key)
        }
    }
}
