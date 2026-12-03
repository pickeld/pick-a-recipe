import Foundation

/// Scheme, host and port, compared exactly, as the bridge's sender check needs
/// (AGENTS.md wire rules). The host is lowercased and IPv6 brackets dropped; a missing
/// or 0 port is the scheme's default.
struct Origin: Sendable, Hashable {
    let scheme: String
    let host: String
    let port: Int

    private static let defaultPorts = ["https": 443, "http": 80]

    /// Only http(s) with a host. `WKSecurityOrigin` reports port 0 for the default.
    init?(scheme: String, host: String, port: Int?) {
        let scheme = scheme.lowercased()
        guard let defaultPort = Self.defaultPorts[scheme] else { return nil }
        var host = host.lowercased()
        if host.hasPrefix("["), host.hasSuffix("]") { host = String(host.dropFirst().dropLast()) }
        guard !host.isEmpty, (0...65535).contains(port ?? 0) else { return nil }
        self.scheme = scheme
        self.host = host
        self.port = port.flatMap { $0 == 0 ? nil : $0 } ?? defaultPort
    }

    /// Nil for a URL with userinfo, which no server address carries, or an explicit
    /// `:0`: only WKSecurityOrigin uses 0 to mean the default port.
    init?(url: URL) {
        guard let components = URLComponents(url: url, resolvingAgainstBaseURL: false),
              components.user == nil, components.password == nil, components.port != 0,
              let scheme = components.scheme, let host = components.host else { return nil }
        self.init(scheme: scheme, host: host, port: components.port)
    }

    init?(string: String) {
        guard let url = URL(string: string) else { return nil }
        self.init(url: url)
    }
}
