import Foundation
import Security

/// What a credential store found.
enum StoreRead<Value: Sendable>: Sendable {
    case found(Value)
    case empty
    /// The item could not be read back (a bad payload) and was deleted.
    case recovered
}

extension StoreRead: Equatable where Value: Equatable {}

/// The signed-in session and the browser sign-in in progress. Each call throws only
/// on a Keychain failure other than a missing or corrupt item, which the caller may retry.
protocol CredentialStore: Sendable {
    func readSession() throws -> StoreRead<Session>
    func writeSession(_ session: Session) throws
    func clearSession() throws

    func readPending() throws -> StoreRead<PendingSignIn>
    func savePending(_ pending: PendingSignIn) throws
    func clearPending() throws
    /// Removes the record only if it is the attempt with `state`.
    func clearPending(state: String) throws -> Bool
    /// Removes and returns the record if it belongs to `server` and `state` and is live
    /// at `now`. A matching expired record is removed and nil returned; any other record
    /// is left alone.
    func takePending(server: String, state: String, now: Date) throws -> PendingSignIn?
}

/// Raw items by account name. The seam the tests replace.
protocol KeychainItems: Sendable {
    func read(_ account: String) throws -> Data?
    func write(_ data: Data, _ account: String) throws
    func delete(_ account: String) throws
}

struct KeychainError: Error, Equatable {
    let status: OSStatus
}

/// Generic-password items readable after first unlock, so a background refresh works
/// while the device is locked. `accessGroup` lets the Share Extension share them once
/// both targets are signed with it.
struct SystemKeychain: KeychainItems {
    static let accessGroupKey = "PARKeychainAccessGroup"

    var service = "com.pickel.pickarecipe.auth"
    var accessGroup: String? = SystemKeychain.bundleAccessGroup()

    /// `PARKeychainAccessGroup` from Info.plist, if set: unset means the app's default group.
    static func bundleAccessGroup(_ bundle: Bundle = .main) -> String? {
        (bundle.object(forInfoDictionaryKey: accessGroupKey) as? String).flatMap { $0.isEmpty ? nil : $0 }
    }

    func read(_ account: String) throws -> Data? {
        var query = self.query(account)
        query[kSecReturnData as String] = true
        query[kSecMatchLimit as String] = kSecMatchLimitOne
        var result: CFTypeRef?
        let status = SecItemCopyMatching(query as CFDictionary, &result)
        if status == errSecItemNotFound { return nil }
        guard status == errSecSuccess else { throw KeychainError(status: status) }
        // An item without data reads as a corrupt one.
        return result as? Data ?? Data()
    }

    func write(_ data: Data, _ account: String) throws {
        let attributes: [String: Any] = [
            kSecValueData as String: data,
            kSecAttrAccessible as String: kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly,
        ]
        var status = SecItemUpdate(query(account) as CFDictionary, attributes as CFDictionary)
        if status == errSecItemNotFound {
            status = SecItemAdd(query(account).merging(attributes) { $1 } as CFDictionary, nil)
        }
        guard status == errSecSuccess else { throw KeychainError(status: status) }
    }

    func delete(_ account: String) throws {
        let status = SecItemDelete(query(account) as CFDictionary)
        guard status == errSecSuccess || status == errSecItemNotFound else { throw KeychainError(status: status) }
    }

    private func query(_ account: String) -> [String: Any] {
        var query: [String: Any] = [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrService as String: service,
            kSecAttrAccount as String: account,
        ]
        if let accessGroup { query[kSecAttrAccessGroup as String] = accessGroup }
        return query
    }
}

/// Two items, each a whole JSON record, so a verifier is never stored without the state
/// and server it belongs to. The lock is shared by every instance, since they all reach
/// the same Keychain items, so take-if-match is atomic within the process and a callback
/// can be claimed once. The Share Extension's process waits for P1-6b's file lock.
final class KeychainCredentialStore: CredentialStore {
    static let sessionAccount = "session.v1"
    static let pendingAccount = "pending-sign-in.v1"

    private let items: any KeychainItems
    private static let lock = NSLock()

    init(items: any KeychainItems = SystemKeychain()) {
        self.items = items
    }

    func readSession() throws -> StoreRead<Session> {
        try Self.lock.withLock { try load(Session.self, Self.sessionAccount) { !$0.server.isEmpty && !$0.signInID.isEmpty } }
    }

    func writeSession(_ session: Session) throws {
        try Self.lock.withLock { try items.write(JSONEncoder().encode(session), Self.sessionAccount) }
    }

    func clearSession() throws {
        try Self.lock.withLock { try items.delete(Self.sessionAccount) }
    }

    func readPending() throws -> StoreRead<PendingSignIn> {
        try Self.lock.withLock { try loadPending() }
    }

    func savePending(_ pending: PendingSignIn) throws {
        try Self.lock.withLock { try items.write(JSONEncoder().encode(pending), Self.pendingAccount) }
    }

    func clearPending() throws {
        try Self.lock.withLock { try items.delete(Self.pendingAccount) }
    }

    func clearPending(state: String) throws -> Bool {
        try Self.lock.withLock {
            guard case let .found(pending) = try loadPending(), pending.state == state else { return false }
            try items.delete(Self.pendingAccount)
            return true
        }
    }

    func takePending(server: String, state: String, now: Date) throws -> PendingSignIn? {
        try Self.lock.withLock {
            guard case let .found(pending) = try loadPending(), pending.server == server, pending.state == state else {
                return nil
            }
            try items.delete(Self.pendingAccount)
            return pending.isExpired(at: now) ? nil : pending
        }
    }

    private func loadPending() throws -> StoreRead<PendingSignIn> {
        try load(PendingSignIn.self, Self.pendingAccount) {
            !$0.server.isEmpty && !$0.state.isEmpty && !$0.verifier.isEmpty
        }
    }

    /// A payload that does not decode, or fails `isValid`, is deleted: the user signs in
    /// again rather than sees an error they cannot act on.
    private func load<T: Decodable & Sendable>(_ type: T.Type, _ account: String, isValid: (T) -> Bool) throws -> StoreRead<T> {
        guard let data = try items.read(account) else { return .empty }
        if let value = try? JSONDecoder().decode(type, from: data), isValid(value) { return .found(value) }
        try items.delete(account)
        return .recovered
    }
}
