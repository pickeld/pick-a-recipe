import Foundation
#if canImport(FoundationNetworking)
import FoundationNetworking
#endif

/// A server that passed the handshake, and everything later steps need from it.
struct ServerConnection: Sendable, Equatable {
    let baseURL: String
    let handshake: HandshakeResponse
    let bridgeLevel: Int
}

enum ServerVerdict: Sendable, Equatable {
    enum Unreachable: Sendable, Equatable { case network, tls }

    case ready(ServerConnection)
    case invalidAppBuild
    case serverTooOld
    case notPickARecipe
    case appTooOld
    case unreachable(Unreachable)
    case localNetworkDenied
}

/// What the handshake endpoint answered, before it is judged.
enum HandshakeOutcome: Sendable, Equatable {
    case response(status: Int, body: Data)
    case notHTTP
    case failed(URLError.Code)
}

protocol HandshakeClient: Sendable {
    /// Throws only `CancellationError`, when the attempt is cancelled.
    func fetch(_ url: URL, userAgent: String) async throws -> HandshakeOutcome
}

protocol LocalNetworkProbing: Sendable {
    /// True only on iOS's positive signal that Local Network access is off for this
    /// endpoint. Anything else, including a timeout, is false.
    func isDenied(host: String, port: Int) async -> Bool
}

enum HandshakeCheck {
    /// The bridge levels this build speaks: `api_level` in contracts/bridge-contract.json.
    static let bridgeLevels = 1...1

    /// A handshake is a few hundred bytes; Android refuses anything over 64 KiB too.
    static let maxBodyBytes = 64 * 1024

    /// The verdict for `baseURL`, or nil if the attempt was cancelled.
    static func run(baseURL: String, bundleVersion: String?, client: any HandshakeClient,
                    probe: any LocalNetworkProbing) async -> ServerVerdict? {
        guard let build = appBuild(bundleVersion) else { return .invalidAppBuild }
        guard let url = ServerURL.handshakeURL(for: baseURL) else { return .notPickARecipe }
        let userAgent = Self.userAgent(build: build)
        guard let outcome = try? await client.fetch(url, userAgent: userAgent), !Task.isCancelled else { return nil }
        switch outcome {
        case let .response(status, body):
            return verdict(status: status, body: body, baseURL: baseURL, appBuild: build)
        case .notHTTP:
            return .notPickARecipe
        case let .failed(code):
            if isTLSFailure(code) { return .unreachable(.tls) }
            guard isConnectivityFailure(code), let endpoint = ServerURL.endpoint(of: baseURL) else {
                return .unreachable(.network)
            }
            let denied = await probe.isDenied(host: endpoint.host, port: endpoint.port)
            if Task.isCancelled { return nil }
            return denied ? .localNetworkDenied : .unreachable(.network)
        }
    }

    /// The app's own product token, which the API calls send too (AGENTS.md).
    static func userAgent(build: Int) -> String {
        "PickARecipeApp/\(build) (ios; bridge \(bridgeLevels.upperBound))"
    }

    /// `CFBundleVersion` as the integer the server's `min_app_build` is compared with.
    /// Malformed packaging is reported, never replaced with a guess.
    static func appBuild(_ bundleVersion: String?) -> Int? {
        guard let text = bundleVersion, !text.isEmpty, text.allSatisfy({ $0.isASCII && $0.isNumber }),
              let value = Int(text), value > 0 else { return nil }
        return value
    }

    static func verdict(status: Int, body: Data, baseURL: String, appBuild: Int) -> ServerVerdict {
        // Servers from before the handshake answer every unknown /api path with 404.
        if status == 404 { return .serverTooOld }
        // As on Android: any other non-2xx, a refused redirect or a 503 from a server
        // whose app contract failed to load, is a server that can't be used right now.
        guard (200..<300).contains(status) else { return .unreachable(.network) }
        guard body.count <= maxBodyBytes else { return .notPickARecipe }
        // A newer schema is a breaking change this build cannot read: same verdict as Android.
        if let probe = try? JSONDecoder().decode(SchemaProbe.self, from: body), probe.schema > 1 {
            return .appTooOld
        }
        guard let response = try? JSONDecoder().decode(HandshakeResponse.self, from: body),
              response.isValid else { return .notPickARecipe }
        if response.minAppBuild.ios > appBuild { return .appTooOld }
        // AGENTS.md: a server whose highest level is below ours is too old; one whose
        // lowest level is above ours needs a newer app.
        if response.bridgeAPI.max < bridgeLevels.lowerBound { return .serverTooOld }
        guard let level = bridgeLevel(server: response.bridgeAPI) else { return .appTooOld }
        return .ready(ServerConnection(baseURL: baseURL, handshake: response, bridgeLevel: level))
    }

    private struct SchemaProbe: Decodable { let schema: Int }

    /// The highest level both sides speak.
    static func bridgeLevel(server: HandshakeResponse.Levels) -> Int? {
        let low = max(server.min, bridgeLevels.lowerBound)
        let high = min(server.max, bridgeLevels.upperBound)
        return low <= high ? high : nil
    }

    static func isTLSFailure(_ code: URLError.Code) -> Bool {
        let tls: Set<URLError.Code> = [
            .secureConnectionFailed, .serverCertificateHasBadDate, .serverCertificateUntrusted,
            .serverCertificateHasUnknownRoot, .serverCertificateNotYetValid,
            .clientCertificateRejected, .clientCertificateRequired,
        ]
        return tls.contains(code)
    }

    /// Failures a Local Network denial can look like, and so worth probing.
    static func isConnectivityFailure(_ code: URLError.Code) -> Bool {
        let connectivity: Set<URLError.Code> = [
            .timedOut, .cannotFindHost, .cannotConnectToHost, .networkConnectionLost,
            .notConnectedToInternet, .dnsLookupFailed,
        ]
        return connectivity.contains(code)
    }
}
