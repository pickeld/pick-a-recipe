import Foundation

/// Serializes refreshes across processes: the app and the Share Extension (P2-5) hold
/// the same Keychain items, and one of them would otherwise spend a refresh token the
/// other still holds.
protocol RefreshLock: Sendable {
    /// Runs `body` while holding the lock. Throws `RefreshLockTimeout` if it can't be had.
    func withLock<T: Sendable>(_ body: @Sendable () async throws -> T) async throws -> T
}

struct RefreshLockTimeout: Error, Equatable {}

/// An advisory `flock` on a file in the App Group container, which every process of
/// the app can open. Without `PARAppGroup` in Info.plist, as on an unsigned simulator
/// build, the file is in the temporary directory and only this process sees it.
///
/// Sign-out never takes this lock, so the lock never delays it; the session manager
/// rechecks what it expects before it writes.
struct FileRefreshLock: RefreshLock {
    static let appGroupKey = "PARAppGroup"
    static let fileName = "com.pickel.pickarecipe.refresh.lock"
    /// The wait runs here, never on the cooperative pool, which a blocked thread would
    /// starve.
    private static let queue = DispatchQueue(label: "com.pickel.pickarecipe.refresh-lock", attributes: .concurrent)

    var url: URL = FileRefreshLock.defaultURL()
    /// Longer than one refresh call (URLSessionAuthClient: 20 s), which the holder makes
    /// inside the lock.
    var timeout: Duration = .seconds(30)

    static func defaultURL(_ bundle: Bundle = .main, files: FileManager = .default) -> URL {
        if let group = bundle.object(forInfoDictionaryKey: appGroupKey) as? String, !group.isEmpty,
           let container = files.containerURL(forSecurityApplicationGroupIdentifier: group) {
            return container.appending(path: fileName)
        }
        return files.temporaryDirectory.appending(path: fileName)
    }

    func withLock<T: Sendable>(_ body: @Sendable () async throws -> T) async throws -> T {
        let descriptor = try await acquire()
        // flock is per open file, so each acquire also excludes the others in this process.
        defer {
            flock(descriptor, LOCK_UN)
            close(descriptor)
        }
        return try await body()
    }

    /// Polls a non-blocking `flock` until `timeout`, so a holder that died with the
    /// lock (the kernel releases it) or hangs can't stall the caller for ever.
    private func acquire() async throws -> Int32 {
        let path = url.path(percentEncoded: false)
        let deadline = DispatchTime.now().advanced(by: .nanoseconds(Int(timeout / .nanoseconds(1))))
        return try await withCheckedThrowingContinuation { continuation in
            Self.queue.async {
                let descriptor = open(path, O_RDWR | O_CREAT | O_CLOEXEC, 0o600)
                guard descriptor >= 0 else {
                    return continuation.resume(throwing: POSIXError(POSIXErrorCode(rawValue: errno) ?? .EIO))
                }
                while flock(descriptor, LOCK_EX | LOCK_NB) != 0 {
                    let code = errno
                    guard code == EWOULDBLOCK || code == EINTR, DispatchTime.now() < deadline else {
                        close(descriptor)
                        return continuation.resume(throwing: code == EWOULDBLOCK || code == EINTR
                            ? RefreshLockTimeout() : POSIXError(POSIXErrorCode(rawValue: code) ?? .EIO))
                    }
                    usleep(10_000)
                }
                continuation.resume(returning: descriptor)
            }
        }
    }
}
