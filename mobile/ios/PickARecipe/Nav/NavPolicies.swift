import Foundation

// MARK: - Back

/// Who takes the next back (the back button, the edge swipe, a sheet's Close or swipe).
enum BackOwner: Sendable, Equatable {
    /// The page's own overlay: a committed back sends `app/back`, a cancelled swipe nothing.
    case webOverlay
    /// The stack pops its top screen.
    case stack
    /// The sheet dismisses.
    case sheet
    /// A tab root: iOS has no system back, so nothing happens.
    case none
}

enum BackPolicy {
    /// `depth` counts the root, so a lone root screen is 1.
    static func owner(overlayOpen: Bool, depth: Int, isSheet: Bool) -> BackOwner {
        if overlayOpen { return .webOverlay }
        if depth > 1 { return .stack }
        return isSheet ? .sheet : .none
    }
}

// MARK: - Toasts

/// `toast.show` (contracts/bridge-contract.json).
struct Toast: Sendable, Equatable {
    enum Kind: String, Sendable { case error, info, success }
    let message: String
    let kind: Kind
    let key: String

    init(message: String, kind: Kind, key: String) {
        self.message = message
        self.kind = kind
        self.key = key
    }

    init?(data: [String: Any]) {
        guard let message = data["message"] as? String, !message.isEmpty,
              let kind = (data["kind"] as? String).flatMap(Kind.init(rawValue:)),
              let key = data["key"] as? String, !key.isEmpty else { return nil }
        self.init(message: message, kind: kind, key: key)
    }
}

/// Toasts arrive from every WebView, twice from one on a job page: each `key` shows
/// once across all of them within `window`. An error stays until dismissed, and later
/// toasts wait behind it, so a newer toast never erases an unread error (#157). Arrivals
/// keep their order behind any backlog; with none, a showing non-error toast is replaced
/// by the next one.
struct ToastQueue {
    static let window: Duration = .seconds(10)

    private(set) var current: Toast?
    private var waiting: [Toast] = []
    private var seen: [String: ContinuousClock.Instant] = [:]

    /// The toast to show now, or nil when it waits or is a duplicate.
    mutating func offer(_ toast: Toast, now: ContinuousClock.Instant) -> Toast? {
        seen = seen.filter { now - $0.value < Self.window }
        let held = current?.key == toast.key || waiting.contains { $0.key == toast.key }
        guard seen[toast.key] == nil, !held else { return nil }
        seen[toast.key] = now
        if current?.kind == .error || !waiting.isEmpty {
            waiting.append(toast)
            return nil
        }
        current = toast
        return toast
    }

    /// The one on screen was dismissed, or timed out; returns the next to show.
    mutating func dismiss() -> Toast? {
        current = waiting.isEmpty ? nil : waiting.removeFirst()
        return current
    }
}

// MARK: - Retention

/// Least-recently-shown retention of screen WebViews: at most `cap` stay loaded (the
/// standby counts apart). A tab root and anything protected (the visible screen) are
/// never trimmed; a trimmed screen keeps its route and scroll and reloads when shown.
struct Retention<Key: Hashable> {
    private struct Entry {
        let isRoot: Bool
        var shownAt: Int
        var loaded = true
    }

    let cap: Int
    private var entries: [Key: Entry] = [:]
    private var clock = 0

    init(cap: Int = 8) { self.cap = cap }

    var loadedCount: Int { entries.values.filter(\.loaded).count }

    /// `key` was loaded or shown: it is now the most recent.
    mutating func touch(_ key: Key, isRoot: Bool = false) {
        clock += 1
        if entries[key] == nil { entries[key] = Entry(isRoot: isRoot, shownAt: clock) }
        entries[key]?.loaded = true
        entries[key]?.shownAt = clock
    }

    mutating func remove(_ key: Key) { entries[key] = nil }

    /// The screens to unload so at most `cap` stay loaded, oldest first.
    mutating func trimCandidates(protected: Set<Key>) -> [Key] { trim(protected: protected, all: false) }

    /// Every screen that may be unloaded, for a memory warning.
    mutating func trimAll(protected: Set<Key>) -> [Key] { trim(protected: protected, all: true) }

    private mutating func trim(protected: Set<Key>, all: Bool) -> [Key] {
        let candidates = entries.filter { $0.value.loaded && !$0.value.isRoot && !protected.contains($0.key) }
            .sorted { $0.value.shownAt < $1.value.shownAt }.map(\.key)
        let trimmed = Array(candidates.prefix(all ? candidates.count : max(0, loadedCount - cap)))
        for key in trimmed { entries[key]?.loaded = false }
        return trimmed
    }
}

// MARK: - Scroll restore

/// A saved offset the page may not be tall enough for yet, such as while only its
/// skeleton shows. Retried every `interval` until within 1 pt or `cap` has passed;
/// Android ran it once, on the skeleton (#155). A touch, a new document or a later
/// `visitStarted` cancels it.
struct ScrollRestore {
    static let interval: Duration = .milliseconds(100)
    static let cap: Duration = .seconds(15)

    let target: CGFloat
    private let startedAt: ContinuousClock.Instant
    private var done = false

    init(target: CGFloat, now: ContinuousClock.Instant) {
        self.target = target
        startedAt = now
    }

    /// The offset to scroll to now, or nil when finished: call again after `interval`.
    mutating func step(current: CGFloat, now: ContinuousClock.Instant) -> CGFloat? {
        if abs(current - target) <= 1 || now - startedAt >= Self.cap { done = true }
        return done ? nil : target
    }

    mutating func cancel() { done = true }
}
