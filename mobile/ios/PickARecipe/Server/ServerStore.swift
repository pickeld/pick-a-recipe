import Foundation

protocol KeyValueStore {
    func string(forKey key: String) -> String?
    func set(_ value: String, forKey key: String)
    func removeValue(forKey key: String)
}

struct UserDefaultsKeyValueStore: KeyValueStore {
    var defaults: UserDefaults = .standard

    func string(forKey key: String) -> String? { defaults.string(forKey: key) }
    func set(_ value: String, forKey key: String) { defaults.set(value, forKey: key) }
    func removeValue(forKey key: String) { defaults.removeObject(forKey: key) }
}

/// Which server this install talks to. Only the address: P1-6 keeps credentials in
/// the Keychain, never here.
struct ServerStore {
    static let key = "server.base_url"

    let store: any KeyValueStore

    /// The saved address, or nil when there is none or it is no longer a valid one.
    func read() -> String? {
        guard let saved = store.string(forKey: Self.key), !saved.isEmpty else { return nil }
        return ServerURL.normalise(saved)
    }

    func save(_ baseURL: String) { store.set(baseURL, forKey: Self.key) }

    func clear() { store.removeValue(forKey: Self.key) }
}
