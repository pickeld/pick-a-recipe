import Foundation

/// The server address a user types, in the one spelling every request is built from.
///
/// Parsed by hand rather than with `URLComponents`, which keeps the host's case and
/// a default port as typed. The Android app (P1-1) follows the same rules, listed in
/// docs/plans/p1-5-ios-skeleton.md, so one address means one server on both.
enum ServerURL {
    /// The canonical base URL for `input`, or nil if it cannot be one.
    ///
    /// No scheme means https: defaulting to http would put a password on the wire in
    /// clear. Userinfo, query and fragment are dropped, since a base URL cannot carry
    /// them and credentials belong in the sign-in form.
    static func normalise(_ input: String) -> String? {
        var text = input.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !text.isEmpty, text.unicodeScalars.allSatisfy({ $0.value > 0x20 && $0.value < 0x7F }) else {
            return nil
        }
        if !text.contains("://") { text = "https://" + text }
        guard let separator = text.range(of: "://") else { return nil }
        let scheme = text[..<separator.lowerBound].lowercased()
        guard let defaultPort = ["https": 443, "http": 80][scheme] else { return nil }

        let rest = text[separator.upperBound...]
        let authorityEnd = rest.firstIndex(where: { "/?#".contains($0) }) ?? rest.endIndex
        let pathEnd = rest[authorityEnd...].firstIndex(where: { "?#".contains($0) }) ?? rest.endIndex
        var authority = rest[..<authorityEnd]
        if let at = authority.lastIndex(of: "@") { authority = authority[authority.index(after: at)...] }

        let host: String
        var portText: Substring = ""
        if authority.hasPrefix("[") {
            guard let close = authority.firstIndex(of: "]") else { return nil }
            let literal = authority[authority.index(after: authority.startIndex)..<close].lowercased()
            guard isIPv6(literal) else { return nil }
            host = "[\(literal)]"
            let after = authority[authority.index(after: close)...]
            guard after.isEmpty || after.hasPrefix(":") else { return nil }
            portText = after.dropFirst()
        } else {
            let parts = authority.split(separator: ":", maxSplits: 1, omittingEmptySubsequences: false)
            host = parts[0].lowercased()
            guard host.wholeMatch(of: /[a-z0-9]([a-z0-9.\-]*[a-z0-9])?/) != nil else { return nil }
            if parts.count == 2 { portText = parts[1] }
        }

        var port = ""
        if !portText.isEmpty {
            guard portText.allSatisfy(\.isASCIIDigit), let value = Int(portText), (1...65535).contains(value) else {
                return nil
            }
            if value != defaultPort { port = ":\(value)" }
        }

        let rawPath = rest[authorityEnd..<pathEnd]
        guard rawPath.wholeMatch(of: /([A-Za-z0-9\-._~!$&'()*+,;=:@\/]|%[0-9A-Fa-f]{2})*/) != nil else { return nil }
        var path = removingDotSegments(String(rawPath))
        while path.hasSuffix("/") { path.removeLast() }
        return "\(scheme)://\(host)\(port)\(path)"
    }

    /// True for an address whose traffic is readable in transit. Warned about, not blocked.
    static func isInsecure(_ baseURL: String) -> Bool { baseURL.hasPrefix("http://") }

    /// The handshake endpoint under `baseURL`, keeping any subpath such as `/recipes`.
    static func handshakeURL(for baseURL: String) -> URL? { URL(string: baseURL + "/api/app/handshake") }

    /// RFC 3986 section 5.2.4, on a path that is empty or starts with "/".
    private static func removingDotSegments(_ path: String) -> String {
        var output: [Substring] = []
        let segments = path.split(separator: "/", omittingEmptySubsequences: false).dropFirst()
        for (index, segment) in segments.enumerated() {
            let isLast = index == segments.count - 1
            switch segment {
            case ".": if isLast { output.append("") }
            case "..":
                _ = output.popLast()
                if isLast { output.append("") }
            default: output.append(segment)
            }
        }
        return output.map { "/" + $0 }.joined()
    }

    private static func isIPv6(_ literal: String) -> Bool {
        let halves = literal.split(separator: "::", omittingEmptySubsequences: false)
        guard halves.count <= 2 else { return false }
        var groups = 0
        for (halfIndex, half) in halves.enumerated() where !half.isEmpty {
            let parts = half.split(separator: ":", omittingEmptySubsequences: false)
            for (index, part) in parts.enumerated() {
                if halfIndex == halves.count - 1, index == parts.count - 1, part.contains(".") {
                    let octets = part.split(separator: ".", omittingEmptySubsequences: false)
                    guard octets.count == 4, octets.allSatisfy({ octet in
                        (1...3).contains(octet.count) && octet.allSatisfy(\.isASCIIDigit) && Int(octet)! <= 255
                    }) else { return false }
                    groups += 2
                } else {
                    guard (1...4).contains(part.count), part.allSatisfy(\.isHexDigit) else { return false }
                    groups += 1
                }
            }
        }
        return halves.count == 2 ? groups <= 7 : groups == 8
    }
}

private extension Character {
    var isASCIIDigit: Bool { isASCII && isNumber }
}
