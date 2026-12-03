import Foundation
import os

/// One HTTP answer. The body holds at most `maxBodyBytes + 1` bytes, so an oversized
/// one is detectable without reading all of it.
struct AuthReply: Sendable, Equatable {
    let status: Int
    let retryAfter: String?
    let body: Data
}

protocol AuthHTTPClient: Sendable {
    /// Nil when nothing answered. Throws only `CancellationError`.
    func send(_ request: URLRequest, maxBodyBytes: Int) async throws -> AuthReply?
}

/// The mobile auth endpoints (ui/app.py, "Mobile (Android app) auth"), as Android's
/// auth/AuthApi.kt calls them. Every call names the server it goes to, and every
/// method throws only `CancellationError`.
struct AuthAPI: Sendable {
    static let loginPath = "/api/mobile/auth/login"
    static let loginURLPath = "/api/mobile/auth/login-url"
    static let tokenPath = "/api/mobile/auth/token"
    static let refreshPath = "/api/mobile/auth/refresh"
    static let logoutPath = "/api/mobile/auth/logout"
    static let mePath = "/api/mobile/me"
    static let statusPath = "/api/auth/status"
    static let platform = "ios"
    static let maxBodyBytes = 64 * 1024
    static let deviceLabelMax = 64
    static let serverTextMax = 200

    let userAgent: String
    let deviceLabel: String?
    var client: any AuthHTTPClient = URLSessionAuthClient()
    /// Sign-out must not hang on a server that is gone: past this the device clears anyway.
    var logoutDeadline: Duration = .seconds(5)

    /// The password is sent as typed, never trimmed.
    func login(server: String, username: String, password: String) async throws -> AuthResult<TokenPair> {
        try await send(post(server, Self.loginPath, credentials(["username": username, "password": password]))) { reply in
            switch reply.status {
            case 200:
                return Self.decode(TokenPair.self, reply)
            case 409:
                return .failure(.rejected(status: 409, setupRequired: Self.isTrue(Self.object(reply)?["setup_required"])))
            case 429:
                let text = (Self.object(reply)?["error"] as? String).flatMap { Self.clean($0, max: Self.serverTextMax) }
                let seconds = reply.retryAfter.flatMap { $0.wholeMatch(of: /[0-9]{1,6}/) == nil ? nil : Int($0) }
                return .failure(.rejected(status: 429, serverText: text, retryAfterSeconds: seconds))
            default:
                return .failure(.rejected(status: reply.status))
            }
        }
    }

    /// Opens nothing unless the server acknowledges exactly S256: an older one would put
    /// tokens in the callback's fragment.
    func loginURL(server: String, challenge: String) async throws -> AuthResult<LoginURL> {
        var components = ServerURL.url(Self.loginURLPath, under: server)
            .flatMap { URLComponents(url: $0, resolvingAgainstBaseURL: false) }
        components?.queryItems = [
            URLQueryItem(name: "redirect", value: AuthCallback.uri),
            URLQueryItem(name: "code_challenge", value: challenge),
            URLQueryItem(name: "code_challenge_method", value: "S256"),
        ]
        return try await send(components?.url.map(get)) { reply in
            guard reply.status == 200 else { return .failure(.rejected(status: reply.status)) }
            guard let body = Self.object(reply) else { return .failure(.malformed) }
            guard body["code_challenge_method"] as? String == "S256" else { return .failure(.pkceUnsupported) }
            guard let url = (body["auth_url"] as? String).flatMap(Self.browserURL),
                  let state = body["state"] as? String, !state.isEmpty else { return .failure(.malformed) }
            return .success(LoginURL(authURL: url, state: state))
        }
    }

    func exchange(server: String, code: String, verifier: String) async throws -> AuthResult<TokenPair> {
        try await send(post(server, Self.tokenPath, credentials(["code": code, "code_verifier": verifier])),
                       read: Self.tokenReply)
    }

    func refresh(server: String, refreshToken: String) async throws -> AuthResult<TokenPair> {
        try await send(post(server, Self.refreshPath, ["refresh_token": refreshToken]), read: Self.tokenReply)
    }

    /// Nil when the server ended the sign-in.
    func logout(server: String, refreshToken: String) async throws -> AuthError? {
        let request = post(server, Self.logoutPath, ["refresh_token": refreshToken])
        let deadline = logoutDeadline
        let result = try await withThrowingTaskGroup(of: AuthResult<Int>?.self, returning: AuthResult<Int>?.self) { group in
            group.addTask {
                let answer: AuthResult<Int> = try await send(request) { reply in
                    (200..<300).contains(reply.status) ? .success(reply.status) : .failure(.rejected(status: reply.status))
                }
                return answer
            }
            group.addTask {
                try await Task.sleep(for: deadline)
                return nil
            }
            defer { group.cancelAll() }
            return try await group.next() ?? nil
        }
        guard case let .failure(error) = result ?? .failure(.transport) else { return nil }
        return error
    }

    /// The only call that carries the bearer, and only to `server`.
    func me(server: String, accessToken: String) async throws -> AuthResult<MobileIdentity> {
        var request = ServerURL.url(Self.mePath, under: server).map(get)
        request?.setValue("Bearer \(accessToken)", forHTTPHeaderField: "Authorization")
        return try await send(request, read: Self.identityReply)
    }

    /// `/me` through `client`, which adds the selected session's bearer and refreshes
    /// it on a 401, as Android's `me(server, client)`. A session that changed, a failed
    /// refresh or no answer all come back as `.transport`: the caller compares the
    /// generation to tell an ended session apart.
    func me(server: String, through client: AuthorizedClient) async throws -> AuthResult<MobileIdentity> {
        guard let request = ServerURL.url(Self.mePath, under: server).map(get) else { return .failure(.transport) }
        do {
            return Self.identityReply(try await client.send(request, maxBodyBytes: Self.maxBodyBytes))
        } catch is SessionError {
            return .failure(.transport)
        }
    }

    /// The OIDC provider's name from `GET /api/auth/status`, cleaned like the device
    /// label. For display only: it never enables a method. Nil on any failure.
    func providerName(server: String) async -> String? {
        let result = try? await send(ServerURL.url(Self.statusPath, under: server).map(get)) { reply -> AuthResult<String> in
            guard reply.status == 200, let raw = Self.object(reply)?["sso_provider_name"] as? String,
                  let name = Self.clean(raw, max: Self.deviceLabelMax) else { return .failure(.malformed) }
            return .success(name)
        }
        return try? result?.get()
    }

    private static func identityReply(_ reply: AuthReply) -> AuthResult<MobileIdentity> {
        guard reply.status == 200 else { return .failure(.rejected(status: reply.status)) }
        return decode(MobileIdentity.self, reply).flatMap { $0.username.isEmpty ? .failure(.malformed) : .success($0) }
    }

    // MARK: - Requests

    private func get(_ url: URL) -> URLRequest {
        var request = URLRequest(url: url)
        request.setValue("application/json", forHTTPHeaderField: "Accept")
        request.setValue(userAgent, forHTTPHeaderField: "User-Agent")
        return request
    }

    private func post(_ server: String, _ path: String, _ fields: [String: String]) -> URLRequest? {
        guard let url = ServerURL.url(path, under: server),
              let body = try? JSONSerialization.data(withJSONObject: fields, options: .sortedKeys) else { return nil }
        var request = get(url)
        request.httpMethod = "POST"
        request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        request.httpBody = body
        return request
    }

    private func credentials(_ fields: [String: String]) -> [String: String] {
        var all = fields
        all["platform"] = Self.platform
        all["device_label"] = deviceLabel
        return all
    }

    /// An address that cannot be built is reported like no answer, as on Android.
    private func send<T>(_ request: URLRequest?, read: (AuthReply) -> AuthResult<T>) async throws -> AuthResult<T> {
        guard let request, let reply = try await client.send(request, maxBodyBytes: Self.maxBodyBytes) else {
            return .failure(.transport)
        }
        return read(reply)
    }

    // MARK: - Replies

    private static func tokenReply(_ reply: AuthReply) -> AuthResult<TokenPair> {
        reply.status == 200 ? decode(TokenPair.self, reply) : .failure(.rejected(status: reply.status))
    }

    private static func decode<T: Decodable>(_ type: T.Type, _ reply: AuthReply) -> AuthResult<T> {
        guard reply.body.count <= maxBodyBytes, let value = try? JSONDecoder().decode(type, from: reply.body) else {
            return .failure(.malformed)
        }
        return .success(value)
    }

    private static func object(_ reply: AuthReply) -> [String: Any]? {
        guard reply.body.count <= maxBodyBytes else { return nil }
        return (try? JSONSerialization.jsonObject(with: reply.body)) as? [String: Any]
    }

    /// A JSON `true`, not a number that bridges to one.
    private static func isTrue(_ value: Any?) -> Bool {
        guard let number = value as? NSNumber else { return false }
        return CFGetTypeID(number) == CFBooleanGetTypeID() && number.boolValue
    }

    /// An absolute http(s) address with a host and no userinfo or fragment, as the
    /// server sent it.
    static func browserURL(_ text: String) -> URL? {
        guard text.unicodeScalars.allSatisfy({ $0.value > 0x20 && $0.value < 0x7F }),
              let components = URLComponents(string: text),
              ["http", "https"].contains(components.scheme?.lowercased()), components.host?.isEmpty == false,
              components.user == nil, components.password == nil, components.fragment == nil else { return nil }
        return URL(string: text)
    }

    // MARK: - Device label

    /// As the server cleans `device_label` (ui/mobile_auth.py): drop control, format and
    /// surrogate characters, trim, keep `max` code points, trim again. Nil if nothing is left.
    static func clean(_ raw: String, max: Int) -> String? {
        let dropped: [Unicode.GeneralCategory] = [.control, .format, .surrogate]
        let kept = String(String.UnicodeScalarView(raw.unicodeScalars.filter {
            !dropped.contains($0.properties.generalCategory)
        })).trimmingCharacters(in: .whitespacesAndNewlines)
        let capped = String(String.UnicodeScalarView(kept.unicodeScalars.prefix(max)))
            .trimmingCharacters(in: .whitespacesAndNewlines)
        return capped.isEmpty ? nil : capped
    }

    /// "Apple iPhone17,1", the counterpart of Android's manufacturer and model. The model
    /// identifier needs no entitlement, unlike the name the user gave the device.
    static func deviceLabel(model: String? = currentModel()) -> String? {
        model.flatMap { clean("Apple " + $0, max: deviceLabelMax) }
    }

    static func currentModel() -> String? {
        if let simulated = ProcessInfo.processInfo.environment["SIMULATOR_MODEL_IDENTIFIER"] { return simulated }
        var size = 0
        guard sysctlbyname("hw.machine", nil, &size, nil, 0) == 0, size > 0 else { return nil }
        var bytes = [UInt8](repeating: 0, count: size)
        guard sysctlbyname("hw.machine", &bytes, &size, nil, 0) == 0 else { return nil }
        return String(decoding: bytes.prefix { $0 != 0 }, as: UTF8.self)
    }
}

/// Credential calls: no cookies, cache or stored credentials, no redirects, and the
/// system's normal certificate checks, like the handshake client.
final class URLSessionAuthClient: AuthHTTPClient {
    private static let log = Logger(subsystem: "com.pickel.pickarecipe", category: "auth")
    private let session: URLSession

    init() {
        let configuration = URLSessionConfiguration.ephemeral
        configuration.requestCachePolicy = .reloadIgnoringLocalAndRemoteCacheData
        configuration.urlCache = nil
        configuration.httpCookieStorage = nil
        configuration.httpShouldSetCookies = false
        configuration.urlCredentialStorage = nil
        // A sign-in the user is waiting on fails rather than waits for a network.
        configuration.waitsForConnectivity = false
        configuration.timeoutIntervalForRequest = 10
        configuration.timeoutIntervalForResource = 20
        session = URLSession(configuration: configuration)
    }

    func send(_ request: URLRequest, maxBodyBytes: Int) async throws -> AuthReply? {
        do {
            let (bytes, response) = try await session.bytes(for: request, delegate: RefuseRedirects())
            defer { bytes.task.cancel() }
            guard let http = response as? HTTPURLResponse else { return nil }
            // As the handshake client: never more than one byte past the limit is read.
            var body = Data()
            if response.expectedContentLength > Int64(maxBodyBytes) {
                body = Data(count: maxBodyBytes + 1)
            } else {
                do {
                    for try await byte in bytes {
                        body.append(byte)
                        if body.count > maxBodyBytes { break }
                    }
                } catch {
                    if (error as? URLError)?.code == .cancelled || Task.isCancelled { throw CancellationError() }
                    // A refusal is decided by its status, so a body lost mid-download must
                    // not hide a 401 as "no answer" and keep a session the server ended.
                    // A 2xx needs its body, so that one stays a transport failure.
                    guard !(200..<300).contains(http.statusCode) else { throw error }
                    body = Data()
                }
            }
            // The path only: a query may carry a PKCE challenge.
            let path = request.url?.path ?? ""
            Self.log.info("\(path, privacy: .public) answered \(http.statusCode)")
            return AuthReply(status: http.statusCode, retryAfter: http.value(forHTTPHeaderField: "Retry-After"), body: body)
        } catch {
            if (error as? URLError)?.code == .cancelled || Task.isCancelled { throw CancellationError() }
            Self.log.info("auth call failed: \((error as? URLError)?.code.rawValue ?? -1)")
            return nil
        }
    }
}
