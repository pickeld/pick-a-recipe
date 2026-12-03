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
            let (bytes, response) = try await session.bytes(for: request, delegate: RefuseRedirects())
            guard let http = response as? HTTPURLResponse else {
                bytes.task.cancel()
                return .notHTTP
            }
            Self.log.info("handshake answered \(http.statusCode)")
            // Only a 2xx body is ever read, and never more than one byte past the limit,
            // so a huge or stalled reply can't exhaust memory or turn a 404 into a timeout.
            let limit = HandshakeCheck.maxBodyBytes
            guard (200..<300).contains(http.statusCode), response.expectedContentLength <= Int64(limit) else {
                bytes.task.cancel()
                let oversized = (200..<300).contains(http.statusCode)
                return .response(status: http.statusCode, body: oversized ? Data(count: limit + 1) : Data())
            }
            var body = Data()
            for try await byte in bytes {
                body.append(byte)
                if body.count > limit { break }
            }
            if body.count > limit { bytes.task.cancel() }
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
/// user never chose. The 3xx itself comes back instead, and reads as unreachable.
private final class RefuseRedirects: NSObject, URLSessionTaskDelegate, Sendable {
    func urlSession(_ session: URLSession, task: URLSessionTask, willPerformHTTPRedirection response: HTTPURLResponse,
                    newRequest request: URLRequest) async -> URLRequest? {
        nil
    }
}
