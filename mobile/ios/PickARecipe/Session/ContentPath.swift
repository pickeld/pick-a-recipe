import Foundation

/// Where a URL lands on the server, read as Flask reads it. Port of Android's
/// session/ContentPath.kt; `safeNext` mirrors `_safe_next` in ui/app.py.
enum ContentPath {
    /// `ui/app.py` `_HANDOFF_BLOCKED_ROOTS`.
    static let blockedRoots: Set<String> = ["auth", "api", "socket.io", "logout"]

    enum Route: Equatable {
        /// Another origin, or outside the base path.
        case elsewhere
        /// An encoded slash or backslash, or an escape that does not decode; the path is
        /// the most a server or proxy could read into it.
        case unsafe(String)
        case path(String)
    }

    /// `raw` when the server would land a handoff on it: a same-origin content path.
    /// Anything else is "/". Stricter than the server on an escape that does not decode.
    static func safeNext(_ raw: String) -> String {
        guard raw.hasPrefix("/"), !raw.hasPrefix("//"), !hasUnsafe(raw) else { return "/" }
        let path = raw.prefix { $0 != "?" && $0 != "#" }
        guard !hasEncodedSlash(path), let decoded = path.removingPercentEncoding, !hasUnsafe(decoded) else { return "/" }
        let segments = decoded.split(separator: "/", omittingEmptySubsequences: false).dropFirst()
        if segments.contains(where: { $0 == "." || $0 == ".." }) { return "/" }
        if let first = segments.first, blockedRoots.contains(first.lowercased()) { return "/" }
        return raw
    }

    /// The path and query of `url` relative to `server`'s base path, as sent; nil when
    /// it is on another origin or outside the base path.
    static func contentPath(server: String, url: URL) -> String? {
        guard case let (base, target)? = sameOrigin(server, url) else { return nil }
        let prefix = trimmingSlashes(base.percentEncodedPath)
        let path = target.percentEncodedPath
        guard path == prefix || path.hasPrefix(prefix + "/") else { return nil }
        let rest = String(path.dropFirst(prefix.count))
        return (rest.isEmpty ? "/" : rest) + (target.percentEncodedQuery.map { "?" + $0 } ?? "")
    }

    /// `url`'s route on `server`, compared after decoding, so `/%61uth` and `//auth`
    /// both count as `/auth` (#147).
    static func routeOf(server: String, url: URL) -> Route {
        guard case let (base, target)? = sameOrigin(server, url), let prefix = routedPath(base.percentEncodedPath) else {
            return .elsewhere
        }
        guard let routed = routedPath(target.percentEncodedPath) else {
            let lenient = relative(lenientPath(base.percentEncodedPath), lenientPath(target.percentEncodedPath))
            return lenient.map(Route.unsafe) ?? .elsewhere
        }
        return relative(prefix, routed).map(Route.path) ?? .elsewhere
    }

    /// True for `route`, a decoded path from `routeOf` (the query already apart), being
    /// `path` itself or below it. Compared whole: a decoded `%3F` is part of the path,
    /// so `/logout%3Fnotes` is not `/logout`.
    static func isUnder(_ route: String, _ path: String) -> Bool {
        route == path || route.hasPrefix(path + "/")
    }

    // MARK: - Private

    private static func hasEncodedSlash(_ text: some StringProtocol) -> Bool {
        text.range(of: "%2f", options: .caseInsensitive) != nil || text.range(of: "%5c", options: .caseInsensitive) != nil
    }

    /// Python's `isspace`, a backslash, or any `C*` category, by code point.
    private static func hasUnsafe(_ text: some StringProtocol) -> Bool {
        let unsafe: Set<Unicode.GeneralCategory> = [
            .control, .format, .surrogate, .privateUse, .unassigned,
            .spaceSeparator, .lineSeparator, .paragraphSeparator,
        ]
        return text.unicodeScalars.contains {
            $0 == "\\" || $0.properties.isWhitespace || unsafe.contains($0.properties.generalCategory)
        }
    }

    /// Flask matches the path after one percent-decode, and Werkzeug merges repeated slashes.
    /// Nil, for the lenient reading, also on a dot segment: WebKit and OkHttp resolve
    /// `..` and `%2E%2E` before sending, but URLComponents keeps them.
    private static func routedPath(_ encoded: String) -> String? {
        guard !hasEncodedSlash(encoded), let decoded = encoded.removingPercentEncoding,
              !decoded.split(separator: "/").contains(where: { $0 == "." || $0 == ".." }) else { return nil }
        return decoded.replacing(/\/{2,}/, with: "/")
    }

    /// Every well-formed escape decoded as a byte, backslashes read as slashes and dot
    /// segments resolved: the most anything could read into the path.
    private static func lenientPath(_ encoded: String) -> String {
        var decoded = ""
        var scalars = Array(encoded.unicodeScalars)[...]
        while let scalar = scalars.popFirst() {
            if scalar == "%", scalars.count >= 2, scalars.prefix(2).allSatisfy(\.properties.isASCIIHexDigit),
               let byte = UInt8(String(String.UnicodeScalarView(scalars.prefix(2))), radix: 16) {
                decoded.unicodeScalars.append(Unicode.Scalar(byte))
                scalars = scalars.dropFirst(2)
            } else {
                decoded.unicodeScalars.append(scalar)
            }
        }
        var segments: [Substring] = []
        for part in decoded.replacingOccurrences(of: "\\", with: "/").split(separator: "/") where part != "." {
            if part == ".." { _ = segments.popLast() } else { segments.append(part) }
        }
        return "/" + segments.joined(separator: "/")
    }

    private static func relative(_ prefix: String, _ path: String) -> String? {
        let base = trimmingSlashes(prefix)
        guard path == base || path.hasPrefix(base + "/") else { return nil }
        let rest = String(path.dropFirst(base.count))
        return rest.isEmpty ? "/" : rest
    }

    private static func trimmingSlashes(_ path: String) -> String {
        var trimmed = path
        while trimmed.hasSuffix("/") { trimmed.removeLast() }
        return trimmed
    }

    /// Both parsed, when `url` has `server`'s scheme, host and port and no userinfo.
    private static func sameOrigin(_ server: String, _ url: URL) -> (URLComponents, URLComponents)? {
        guard let base = URLComponents(string: server),
              let target = URLComponents(url: url, resolvingAgainstBaseURL: false),
              let scheme = base.scheme?.lowercased(), target.scheme?.lowercased() == scheme,
              let host = base.host?.lowercased(), target.host?.lowercased() == host,
              target.user == nil, target.password == nil else { return nil }
        let defaultPort = scheme == "https" ? 443 : 80
        guard (base.port ?? defaultPort) == (target.port ?? defaultPort) else { return nil }
        return (base, target)
    }
}
