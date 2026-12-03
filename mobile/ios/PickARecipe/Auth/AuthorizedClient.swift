import Foundation

/// What a refresh flight tells the callers that joined it.
enum RefreshOutcome: Sendable, Equatable {
    /// Recheck the snapshot and replay with its pair if the sign-in and selection are
    /// unchanged.
    case replay
    /// The server refused the refresh and the session was cleared.
    case expired
    /// No usable answer: the pair is kept, and the same refresh token may be tried again
    /// within the server's 60 s grace window.
    case failed
    /// The session was signed out, replaced or switched away from before the refresh
    /// was sent, so it was not sent.
    case superseded
}

/// Why an authorized request produced no answer to use.
enum SessionError: Error, Sendable, Equatable {
    /// The sign-in the request was made under ended or was replaced, or the server was
    /// switched. Not a 401: nothing was cleared, refreshed or replayed for it.
    case sessionChanged
    /// The refresh got no usable answer, or the replay was refused. The pair is kept.
    case refreshFailed
    /// The server refused the refresh: the session is cleared and signed-out emitted.
    case expired
    /// Nothing answered the request itself.
    case transport
}

extension SessionSnapshot {
    private static let defaultPorts = ["https": 443, "http": 80]

    /// True while `other` is the same sign-in under the same selection, whatever its
    /// rotations.
    func isSameSignIn(as other: SessionSnapshot) -> Bool {
        generation == other.generation && selection == other.selection
    }

    /// The session whose bearer `url` may carry: it belongs to the selected server, and
    /// `url` has that server's scheme, host, port and base path and is not a credential
    /// endpoint. Both checks run on the decoded path, and an ambiguous one gets no bearer.
    func bearer(for url: URL) -> Session? {
        guard let session, session.server == server,
              let base = URLComponents(string: session.server), let scheme = base.scheme,
              let target = URLComponents(url: url, resolvingAgainstBaseURL: false),
              target.scheme?.lowercased() == scheme, target.host?.lowercased() == base.host?.lowercased(),
              target.user == nil, target.password == nil,
              (target.port ?? Self.defaultPorts[scheme]) == (base.port ?? Self.defaultPorts[scheme]),
              let prefix = Self.canonicalPath(base.percentEncodedPath),
              let path = Self.canonicalPath(target.percentEncodedPath), path.hasPrefix(prefix + "/") else { return nil }
        var relative = String(path.dropFirst(prefix.count))
        while relative.count > 1, relative.hasSuffix("/") { relative.removeLast() }
        return AuthorizedClient.credentialPaths.contains(relative) ? nil : session
    }

    /// `encoded` decoded once, as the server reads it, or nil when a server, proxy or
    /// URLSession could read it another way: a bad escape, an encoded `/` or `\`, a
    /// backslash, or an empty, `.` or `..` segment, literal or encoded (as ServerURL
    /// refuses them in a base). "" is the root.
    static func canonicalPath(_ encoded: String) -> String? {
        guard encoded.range(of: "%2f", options: .caseInsensitive) == nil,
              encoded.range(of: "%5c", options: .caseInsensitive) == nil,
              let decoded = encoded.removingPercentEncoding, !decoded.contains("\\") else { return nil }
        if decoded.isEmpty { return "" }
        guard decoded.hasPrefix("/") else { return nil }
        let segments = decoded.dropFirst().split(separator: "/", omittingEmptySubsequences: false)
        // An empty last segment is a trailing slash, which the base normally lacks.
        guard !segments.contains(where: { $0 == "." || $0 == ".." }),
              !segments.dropLast().contains(where: \.isEmpty) else { return nil }
        return decoded
    }
}

/// Requests with the session's bearer, refreshed on a 401, as Android's
/// auth/SessionHttp.kt. Every copy shares the manager's one refresh flight. Redirects
/// are not followed (URLSessionAuthClient), so the bearer never leaves the base.
struct AuthorizedClient: Sendable {
    /// Never carry a bearer: they authenticate with what is in their body.
    static let credentialPaths: Set<String> = [
        AuthAPI.loginPath, AuthAPI.loginURLPath, AuthAPI.tokenPath, AuthAPI.refreshPath, AuthAPI.logoutPath,
    ]

    let manager: SessionManager
    let auth: any SessionAuth
    var http: any AuthHTTPClient = URLSessionAuthClient()
    var lock: any RefreshLock = FileRefreshLock()

    /// Sends `request`, with the bearer only if `bearer(for:)` allows it. A request
    /// without one goes out untouched, and its 401 is returned as it is.
    func send(_ request: URLRequest, maxBodyBytes: Int = AuthAPI.maxBodyBytes) async throws -> AuthReply {
        let sent = manager.current
        guard let url = request.url, sent.bearer(for: url) != nil else {
            return try await deliver(request, maxBodyBytes)
        }
        let (first, used) = try await dispatch(request, url, under: sent, maxBodyBytes)
        guard first.status == 401 else { return first }

        let now = manager.current
        guard now.isSameSignIn(as: sent), let current = now.bearer(for: url) else { throw SessionError.sessionChanged }
        // A bearer that changed since it was sent is replayed without a refresh.
        if current.pair.accessToken == used.accessToken {
            let flight = await manager.refreshFlight(for: now) { [manager, auth, lock] in
                await Self.refresh(now, manager: manager, auth: auth, lock: lock)
            }
            switch await flight?.value {
            case .expired?: throw SessionError.expired
            case .failed?: throw SessionError.refreshFailed
            case .superseded?: throw SessionError.sessionChanged
            case .replay?, nil: break
            }
        }
        let (replay, _) = try await dispatch(request, url, under: sent, maxBodyBytes)
        // A refused replay doesn't prove the family is dead: during a rollout a replica
        // without mobile auth answers 401 to a live pair. Only a refused refresh ends it.
        if replay.status == 401 { throw SessionError.refreshFailed }
        return replay
    }

    /// The bearer is read, and the sign-in checked, synchronously right before the
    /// request starts, with no suspension between: a sign-out, replacement or switch
    /// that came first sends neither the old pair nor the new account's.
    private func dispatch(_ request: URLRequest, _ url: URL, under sent: SessionSnapshot,
                          _ maxBodyBytes: Int) async throws -> (AuthReply, TokenPair) {
        let now = manager.current
        guard now.isSameSignIn(as: sent), let session = now.bearer(for: url) else { throw SessionError.sessionChanged }
        var authorized = request
        authorized.setValue("Bearer \(session.pair.accessToken)", forHTTPHeaderField: "Authorization")
        return (try await deliver(authorized, maxBodyBytes), session.pair)
    }

    private func deliver(_ request: URLRequest, _ maxBodyBytes: Int) async throws -> AuthReply {
        guard let reply = try await http.send(request, maxBodyBytes: maxBodyBytes) else { throw SessionError.transport }
        return reply
    }

    /// The flight itself, inside the cross-process lock. The refresh token is sent only
    /// if the Keychain still holds this sign-in's pair. The rotated pair is stored before
    /// any caller replays and before another process can read it.
    private static func refresh(_ expected: SessionSnapshot, manager: SessionManager, auth: any SessionAuth,
                                lock: any RefreshLock) async -> RefreshOutcome {
        guard let session = expected.session else { return .superseded }
        do {
            return try await lock.withLock { () async throws -> RefreshOutcome in
                switch try await manager.checkStored(expected) {
                case .superseded: return .superseded
                case .adopted: return .replay
                case .current: break
                }
                switch try await auth.refresh(server: session.server, refreshToken: session.pair.refreshToken) {
                case let .success(pair):
                    if try await manager.replace(expected, with: pair) != nil { return .replay }
                    await revokeIfSignedOut(expected, late: pair, manager: manager, auth: auth)
                    return .replay
                case let .failure(.rejected(status, _, _, _)) where status == 400 || status == 401:
                    // False when the snapshot moved on: the dispatch check sorts that out.
                    return try await manager.clearIf(expected) ? .expired : .replay
                case .failure:
                    return .failed
                }
            }
        } catch {
            // A Keychain failure, a lock timeout, or a refresh call cancelled with the app.
            return .failed
        }
    }

    /// A pair that arrived after `expected` was signed out or replaced, which moves the
    /// generation, is ended on the same server in the background, and dropped unsent
    /// after a switch. A miss within the generation is never revoked: another refresh
    /// rotated it, and the grace window may have handed out this same live pair.
    private static func revokeIfSignedOut(_ expected: SessionSnapshot, late: TokenPair, manager: SessionManager,
                                          auth: any SessionAuth) async {
        let now = await manager.snapshot
        guard let server = expected.session?.server, now.generation != expected.generation, now.server == server
        else { return }
        Task { _ = try? await auth.logout(server: server, refreshToken: late.refreshToken) }
    }
}
