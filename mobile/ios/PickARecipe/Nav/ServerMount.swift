import Foundation

/// The server's origin and the path it is mounted at: `https://host:8443/recipes` has
/// the prefix `/recipes`. Routes (the path configuration's, `base + route`) are under
/// the mount; bridge paths (`visitProposed`, `navigate`, `visitStarted`) are the
/// document's own, origin-relative. Each crosses to the other here, exactly once.
/// Port of Android's web/ServerMount.kt, with its tests.
///
/// A path is not a security boundary: every document on the origin shares the cookies,
/// the storage and the bridge's origin check. The mount only decides what the shell
/// keeps; anything outside it opens externally.
struct ServerMount: Sendable, Equatable {
    /// `scheme://host[:port]`, as ServerURL spells it: lowercase, default port dropped.
    let origin: String
    let prefix: String

    /// `server` is a canonical base URL (`ServerURL.normalise`).
    init?(server: String) {
        guard let separator = server.range(of: "://") else { return nil }
        let scheme = server[..<separator.lowerBound]
        guard scheme == "https" || scheme == "http" else { return nil }
        let rest = server[separator.upperBound...]
        let authorityEnd = rest.firstIndex { "/?#".contains($0) } ?? rest.endIndex
        guard authorityEnd > rest.startIndex else { return nil }
        origin = String(server[..<authorityEnd])
        let resolved = Self.normalise(String(rest[authorityEnd...])) ?? ""
        var path = String(resolved.prefix { $0 != "?" && $0 != "#" })
        while path.hasSuffix("/") { path.removeLast() }
        prefix = path
    }

    /// The route for an origin-relative `bridgePath`, or nil when it is outside the
    /// mount or not a plain path.
    func route(bridgePath: String) -> String? {
        guard let clean = Self.normalise(bridgePath), clean.hasPrefix(prefix) else { return nil }
        let rest = clean.dropFirst(prefix.count)
        switch rest.first {
        case nil: return "/"
        case "/": return String(rest)
        case "?", "#": return "/" + rest
        default: return nil
        }
    }

    /// The route of an absolute `url` on the origin, without its fragment; nil anywhere else.
    func route(of url: URL) -> String? {
        let text = url.absoluteString
        guard let separator = text.range(of: "://") else { return nil }
        let rest = text[separator.upperBound...]
        let authorityEnd = rest.firstIndex { "/?#".contains($0) } ?? rest.endIndex
        guard Self.origin(scheme: text[..<separator.lowerBound], authority: rest[..<authorityEnd]) == origin,
              let route = route(bridgePath: String(rest[authorityEnd...])) else { return nil }
        return String(route.prefix { $0 != "#" })
    }

    func contains(_ url: URL) -> Bool { route(of: url) != nil }

    func bridgePath(route: String) -> String { prefix + route }

    /// Nil unless the route, its dot segments resolved, is still under the mount:
    /// `/../help` under `/recipes` would otherwise load outside it.
    func url(route: String) -> URL? {
        guard let path = Self.normalise(bridgePath(route: route)), self.route(bridgePath: path) != nil else {
            return nil
        }
        return URL(string: origin + path)
    }

    /// Dot segments resolved, `%2e` included, as a browser resolves them; nil for a
    /// protocol-relative path or one with a backslash or a control character.
    static func normalise(_ raw: String) -> String? {
        let path = raw.isEmpty || raw.hasPrefix("?") || raw.hasPrefix("#") ? "/" + raw : raw
        guard path.hasPrefix("/"),
              !path.unicodeScalars.contains(where: { $0 == "\\" || $0.value <= 0x20 || $0.value == 0x7F }) else {
            return nil
        }
        let end = path.firstIndex { $0 == "?" || $0 == "#" } ?? path.endIndex
        let parts = path[path.index(after: path.startIndex)..<end].split(separator: "/", omittingEmptySubsequences: false)
        var segments: [Substring] = []
        for (index, part) in parts.enumerated() {
            let isLast = index == parts.count - 1
            switch part.replacingOccurrences(of: "%2e", with: ".", options: .caseInsensitive) {
            case ".":
                if isLast { segments.append("") }
            case "..":
                _ = segments.popLast()
                if isLast { segments.append("") }
            default:
                segments.append(part)
            }
        }
        let resolved = "/" + segments.joined(separator: "/")
        return resolved.hasPrefix("//") ? nil : resolved + path[end...]
    }

    /// The same visit: equal paths and queries once both are decoded; fragments don't count.
    /// Split before decoding, so an encoded `/`, `&` or `=` stays data.
    static func sameVisit(_ a: String, _ b: String) -> Bool { Visit(a) == Visit(b) }

    private struct Visit: Equatable {
        let segments: [String]
        /// Each item as its decoded name and, after the first `=`, its decoded value.
        let query: [[String]]?

        init(_ path: String) {
            let bare = path.prefix { $0 != "#" }
            let mark = bare.firstIndex(of: "?")
            segments = bare[..<(mark ?? bare.endIndex)].split(separator: "/", omittingEmptySubsequences: false)
                .map(ServerMount.decode)
            query = mark.map { mark in
                bare[bare.index(after: mark)...].split(separator: "&", omittingEmptySubsequences: false).map {
                    $0.split(separator: "=", maxSplits: 1, omittingEmptySubsequences: false).map(ServerMount.decode)
                }
            }
        }
    }

    private static func decode(_ part: Substring) -> String { part.removingPercentEncoding ?? String(part) }

    /// The origin ServerURL would write for this scheme and authority, or nil when it
    /// carries userinfo or is not http(s).
    private static func origin(scheme rawScheme: Substring, authority: Substring) -> String? {
        let scheme = rawScheme.lowercased()
        guard let defaultPort = ["https": "443", "http": "80"][scheme], !authority.contains("@") else { return nil }
        var host = authority.lowercased()
        var port = ""
        let portStart = host.hasPrefix("[") ? host.firstIndex(of: "]").map(host.index(after:)) : host.firstIndex(of: ":")
        if let portStart, portStart < host.endIndex, host[portStart] == ":" {
            port = String(host[host.index(after: portStart)...])
            host = String(host[..<portStart])
        }
        while port.count > 1, port.hasPrefix("0") { port.removeFirst() }
        return port.isEmpty || port == defaultPort ? "\(scheme)://\(host)" : "\(scheme)://\(host):\(port)"
    }
}
