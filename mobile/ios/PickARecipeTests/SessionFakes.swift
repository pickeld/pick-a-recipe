import Foundation
import XCTest
@testable import PickARecipe

let serverA = "https://example.com/recipes"
let serverB = "https://other.example"
/// A server without a sub-path, which the app accepts on start (subpaths are refused).
let rootServer = "https://recipes.example"
let pair1 = TokenPair(accessToken: "SYNTHETIC-a1", refreshToken: "SYNTHETIC-r1", expiresIn: 900)
let pair2 = TokenPair(accessToken: "SYNTHETIC-a2", refreshToken: "SYNTHETIC-r2", expiresIn: 900)

/// Keychain items in memory, safe across threads, with writes that can be made to fail.
final class LockedItems: KeychainItems, @unchecked Sendable {
    private let lock = NSLock()
    private var values: [String: Data] = [:]
    private var failing = false
    private var failingDeletes = false

    func failWrites(_ fail: Bool) { lock.withLock { failing = fail } }
    func failDeletes(_ fail: Bool) { lock.withLock { failingDeletes = fail } }
    func read(_ account: String) throws -> Data? { lock.withLock { values[account] } }
    func delete(_ account: String) throws {
        try lock.withLock {
            if failingDeletes { throw KeychainError(status: errSecInteractionNotAllowed) }
            values[account] = nil
        }
    }
    func write(_ data: Data, _ account: String) throws {
        try lock.withLock {
            if failing { throw KeychainError(status: errSecInteractionNotAllowed) }
            values[account] = data
        }
    }
}

/// Refresh answers from a queue, optionally held until `release()`; logouts recorded
/// as "server token" on arrival, optionally held until `releaseLogout()`.
actor FakeSessionAuth: SessionAuth {
    private var replies: [AuthResult<TokenPair>] = []
    private(set) var refreshed: [String] = []
    private(set) var loggedOut: [String] = []
    private var holding = false
    private var waiters: [CheckedContinuation<Void, Never>] = []
    private var holdingLogout = false
    private var logoutWaiters: [CheckedContinuation<Void, Never>] = []
    var logoutAnswer: AuthError?

    func enqueue(_ reply: AuthResult<TokenPair>) { replies.append(reply) }
    func hold() { holding = true }
    func holdLogout() { holdingLogout = true }

    func releaseLogout() {
        holdingLogout = false
        logoutWaiters.forEach { $0.resume() }
        logoutWaiters = []
    }
    func setLogoutAnswer(_ answer: AuthError?) { logoutAnswer = answer }

    func release() {
        holding = false
        waiters.forEach { $0.resume() }
        waiters = []
    }

    func refresh(server: String, refreshToken: String) async throws -> AuthResult<TokenPair> {
        refreshed.append(refreshToken)
        if holding { await withCheckedContinuation { waiters.append($0) } }
        return replies.isEmpty ? .failure(.transport) : replies.removeFirst()
    }

    func logout(server: String, refreshToken: String) async throws -> AuthError? {
        loggedOut.append("\(server) \(refreshToken)")
        if holdingLogout { await withCheckedContinuation { logoutWaiters.append($0) } }
        return logoutAnswer
    }
}

/// Polls until `condition` holds, for a state another task reaches.
func eventually(_ condition: @Sendable () async -> Bool, file: StaticString = #filePath, line: UInt = #line) async {
    for _ in 0..<2_500 {
        if await condition() { return }
        try? await Task.sleep(for: .milliseconds(2))
    }
    XCTFail("condition not reached", file: file, line: line)
}
