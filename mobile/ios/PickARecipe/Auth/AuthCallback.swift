import Foundation

/// The `par://auth/callback` redirect, parsed exactly as the Android app parses it
/// (auth/AuthCallback.kt), against contracts/fixtures/auth-callback.v1.json.
enum AuthCallback: Sendable, Equatable, CustomStringConvertible, CustomDebugStringConvertible, CustomReflectable {
    /// Must match the server's MOBILE_DEEP_LINK_SCHEMES and the app's URL type.
    static let uri = "par://auth/callback"
    static let invalidRequest = "invalid_request"

    /// A one-time code, worth nothing without the verifier kept on the device.
    case code(String, state: String)
    case error(String, state: String?)

    /// The nonce it answers, or nil without exactly one: such a callback matches no attempt.
    var state: String? {
        switch self {
        case let .code(_, state): state
        case let .error(_, state): state
        }
    }

    var description: String {
        switch self {
        case .code: "code(***)"
        case let .error(error, state): "error(\(error), state: \(state == nil ? "nil" : "***"))"
        }
    }

    var debugDescription: String { description }
    /// `dump()` walks associated values, so the code and state are left out here too.
    var customMirror: Mirror { Mirror(self, children: ["description": description]) }

    /// Nil unless `uri` is exactly the callback: scheme and authority compared
    /// case-insensitively, no userinfo or port, path `/callback`, and every escape valid.
    /// Anything in the fragment, which only a server without PKCE would use, is
    /// refused. Parameter names are case-sensitive.
    static func parse(_ uri: String) -> AuthCallback? {
        // What java.net.URI refuses outright: a character outside the URI grammar or a bad escape.
        guard uri.wholeMatch(of: /([A-Za-z0-9\-._~!$&'()*+,;=:@\/?#]|%[0-9A-Fa-f]{2})*/) != nil,
              let colon = uri.firstIndex(of: ":"), uri[..<colon].lowercased() == "par" else { return nil }
        let rest = uri[uri.index(after: colon)...]
        guard rest.hasPrefix("//") else { return nil }
        let hier = rest.dropFirst(2)
        let authorityEnd = hier.firstIndex { "/?#".contains($0) } ?? hier.endIndex
        let pathEnd = hier[authorityEnd...].firstIndex { "?#".contains($0) } ?? hier.endIndex
        guard hier[..<authorityEnd].lowercased() == "auth", hier[authorityEnd..<pathEnd] == "/callback" else {
            return nil
        }
        if uri.contains("#") { return .error(invalidRequest, state: nil) }

        // No fragment, so whatever follows the path is "?" and the query.
        let query = pathEnd == hier.endIndex ? "" : hier[hier.index(after: pathEnd)...]
        var params: [String: [String]] = [:]
        for field in query.split(separator: "&") {
            let name = field.prefix { $0 != "=" }
            let value = field.dropFirst(name.count + 1)
            guard let name = decode(name), let value = decode(value) else { return nil }
            params[name, default: []].append(value)
        }
        let state = single(params["state"]), code = single(params["code"]), error = single(params["error"])
        let hasCode = params["code"] != nil, hasError = params["error"] != nil
        if hasError, !hasCode, let error { return .error(error, state: state) }
        if hasCode, !hasError, let code, let state { return .code(code, state: state) }
        return .error(invalidRequest, state: state)
    }

    /// As `java.net.URLDecoder`: "+" is a space, then UTF-8 percent escapes.
    private static func decode(_ text: Substring) -> String? {
        text.replacingOccurrences(of: "+", with: " ").removingPercentEncoding
    }

    /// The value when there is exactly one and it is not empty.
    private static func single(_ values: [String]?) -> String? {
        guard let values, values.count == 1, !values[0].isEmpty else { return nil }
        return values[0]
    }
}
