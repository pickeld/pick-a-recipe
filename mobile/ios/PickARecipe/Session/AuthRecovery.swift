import Foundation

/// One recovery per burst of `auth.expired`, across every screen; port of Android's
/// AuthRecovery (main/ShellPolicies.kt). The first screen to report asks the gate and
/// loads its answer in itself. Screens that report meanwhile wait, and reload their own
/// route once that load lands: `didFinish` on a landing URL after a 2xx, with no
/// `didFail` (#157: success was declared before the page landed). The same screen
/// reporting again while its load is under way needs native sign-in.
///
/// Each attempt's deadline (`deadline`) is 25 s after its handoff load is issued, never
/// at the mint, so a Retry-After wait cannot expire a burst and throw away a minted code
/// unspent (Android main's 10 s timeout did, adding to the server's 5-code cap). The
/// shell calls `expire(now:)` when it passes: the burst then needs native sign-in, and
/// keeps its origin and waiters so that sign-in reloads every one of them. A late result
/// of a gate call from an expired burst is ignored by its attempt id.
///
/// A landing matches on parsed URLs: the exact origin, then path segments and query
/// items decoded one by one, the fragment ignored. WebKit may report the page encoded
/// differently from the string the load was built from.
struct AuthRecovery<Screen: Hashable> {
    static var timeout: Duration { .seconds(25) }

    enum Step: Equatable {
        /// Call the gate with `attempt`, and load its answer in this screen.
        case recover(attempt: Int)
        case wait
        case signIn
    }

    private enum State { case idle, gate, loading, signIn }

    private var state = State.idle
    private var origin: Screen?
    private var waiting: [Screen] = []
    private var landings: Set<Landing> = []
    /// When the current attempt's handoff load times out; nil unless one is loading.
    private(set) var deadline: ContinuousClock.Instant?
    private(set) var attempt = 0

    /// A report never times a burst out: only `expire(now:)` does, so a burst whose
    /// attempt failed waits for sign-in instead of starting another mint.
    mutating func report(_ screen: Screen) -> Step {
        switch state {
        case .idle:
            origin = screen
            attempt += 1
            state = .gate
            return .recover(attempt: attempt)
        case .loading where screen == origin:
            // The gate's load didn't hold: no second gate call in the same burst.
            state = .signIn
            deadline = nil
            return .signIn
        default:
            if screen != origin, !waiting.contains(screen) { waiting.append(screen) }
            return .wait
        }
    }

    /// False once a timeout or a later burst replaced `attempt`: its result changes nothing.
    func isCurrent(_ attempt: Int) -> Bool { attempt == self.attempt && state == .gate }

    /// The gate's load went into the origin; `landings` is `HandoffLoad.landings`.
    /// Returns screens to reload now when the origin is already gone.
    mutating func gateLoaded(_ attempt: Int, landings: Set<String>, now: ContinuousClock.Instant) -> [Screen] {
        guard isCurrent(attempt) else { return [] }
        if origin == nil { return finish(withOrigin: false) }
        self.landings = Set(landings.compactMap(Landing.init(string:)))
        deadline = now + Self.timeout
        state = .loading
        return []
    }

    /// The deadline passed with the load still under way: true when the caller should
    /// show native sign-in. The attempt is no longer current, so its landing is ignored.
    mutating func expire(now: ContinuousClock.Instant) -> Bool {
        guard state == .loading, let deadline, now >= deadline else { return false }
        state = .signIn
        self.deadline = nil
        landings = []
        return true
    }

    /// The gate had nothing; true when the caller should show native sign-in.
    mutating func gateEmpty(_ attempt: Int) -> Bool {
        guard isCurrent(attempt) else { return false }
        state = .signIn
        return true
    }

    /// `screen` finished loading `url`; `ok` is a 2xx with no `didFail`. Returns the
    /// screens that waited, when this is the origin landing.
    mutating func landed(_ screen: Screen, url: URL, ok: Bool) -> [Screen] {
        guard ok, state == .loading, screen == origin, let landing = Landing(url: url),
              landings.contains(landing) else { return [] }
        return finish(withOrigin: false)
    }

    /// After a real sign-in every screen of the burst reloads; otherwise none, and it waits.
    mutating func signInFinished(signedIn: Bool) -> [Screen] {
        state == .signIn && signedIn ? finish(withOrigin: true) : []
    }

    /// `screen`'s page is gone; returns the screens to reload when that ends the burst.
    mutating func removed(_ screen: Screen) -> [Screen] {
        waiting.removeAll { $0 == screen }
        guard screen == origin else { return [] }
        origin = nil
        return state == .loading ? finish(withOrigin: false) : []
    }

    private mutating func finish(withOrigin: Bool) -> [Screen] {
        var reload = withOrigin ? origin.map { [$0] } ?? [] : []
        reload += waiting.filter { !reload.contains($0) }
        waiting = []
        origin = nil
        landings = []
        deadline = nil
        state = .idle
        return reload
    }
}

/// A URL as a landing is compared: split before decoding, so an encoded `/`, `&` or `=`
/// stays data, and the fragment left out.
private struct Landing: Hashable {
    let scheme: String
    let host: String
    let port: Int?
    let segments: [String]
    /// Each item as its decoded name and, after the first `=`, its decoded value.
    let query: [[String]]?

    init?(string: String) {
        guard let url = URL(string: string) else { return nil }
        self.init(url: url)
    }

    init?(url: URL) {
        guard let parts = URLComponents(url: url, resolvingAgainstBaseURL: false),
              let scheme = parts.scheme?.lowercased(), let host = parts.percentEncodedHost?.lowercased(),
              !host.isEmpty, parts.user == nil, parts.password == nil else { return nil }
        self.scheme = scheme
        self.host = host
        port = parts.port ?? ["https": 443, "http": 80][scheme]
        func decode(_ part: Substring) -> String? { String(part).removingPercentEncoding }
        let segments = parts.percentEncodedPath.split(separator: "/", omittingEmptySubsequences: false).map(decode)
        guard !segments.contains(nil) else { return nil }
        self.segments = segments.compactMap { $0 }
        if let encoded = parts.percentEncodedQuery {
            let items = encoded.split(separator: "&", omittingEmptySubsequences: false).map {
                $0.split(separator: "=", maxSplits: 1, omittingEmptySubsequences: false).map(decode)
            }
            guard !items.contains(where: { $0.contains(nil) }) else { return nil }
            query = items.map { $0.compactMap { $0 } }
        } else {
            query = nil
        }
    }
}
