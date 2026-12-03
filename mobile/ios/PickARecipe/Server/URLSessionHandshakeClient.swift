import Foundation
import os

/// Asks exactly the address the user chose: no cookies, cache or stored credentials,
/// no redirects, and the system's normal certificate checks.
final class URLSessionHandshakeClient: HandshakeClient {
    private static let log = Logger(subsystem: "com.pickel.pickarecipe", category: "handshake")
    private let session: URLSession

    init() {
        let configuration = URLSessionConfiguration.ephemeral
        configuration.requestCachePolicy = .reloadIgnoringLocalAndRemoteCacheData
        configuration.urlCache = nil
        configuration.httpCookieStorage = nil
        configuration.httpShouldSetCookies = false
        configuration.urlCredentialStorage = nil
        configuration.waitsForConnectivity = true
        configuration.timeoutIntervalForResource = 10
        session = URLSession(configuration: configuration)
    }

    func fetch(_ url: URL, userAgent: String) async throws -> HandshakeOutcome {
        var request = URLRequest(url: url)
        request.setValue("application/json", forHTTPHeaderField: "Accept")
        request.setValue(userAgent, forHTTPHeaderField: "User-Agent")
        do {
            let (body, response) = try await session.data(for: request, delegate: RefuseRedirects())
            guard let http = response as? HTTPURLResponse else { return .notHTTP }
            Self.log.info("handshake answered \(http.statusCode)")
            return .response(status: http.statusCode, body: body)
        } catch {
            let code = (error as? URLError)?.code ?? .unknown
            if code == .cancelled || Task.isCancelled { throw CancellationError() }
            Self.log.info("handshake failed with URLError \(code.rawValue)")
            return .failed(code)
        }
    }
}

/// A redirect would mean trusting an origin, a sign-in page or an http downgrade the
/// user never chose. The 3xx itself comes back instead, and reads as not recognized.
private final class RefuseRedirects: NSObject, URLSessionTaskDelegate, Sendable {
    func urlSession(_ session: URLSession, task: URLSessionTask, willPerformHTTPRedirection response: HTTPURLResponse,
                    newRequest request: URLRequest) async -> URLRequest? {
        nil
    }
}
