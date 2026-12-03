import Foundation

/// What a refresh flight tells the callers that joined it.
enum RefreshOutcome: Sendable, Equatable {
    /// Recheck the snapshot and replay with its pair if the generation is unchanged.
    case replay
    /// The server refused the refresh and the session was cleared.
    case expired
    /// No usable answer: the pair is kept, and the same refresh token may be tried again
    /// within the server's 60 s grace window.
    case failed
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

    /// The session whose bearer `url` may carry: it belongs to the selected server, and
    /// `url` has that server's scheme, host, port and base path and is not a credential
    /// endpoint.
    func bearer(for url: URL) -> Session? {
        guard let session, session.server == server,
              let base = URLComponents(string: session.server), let scheme = base.scheme,
              let target = URLComponents(url: url, resolvingAgainstBaseURL: false),
              target.scheme?.lowercased() == scheme, target.host?.lowercased() == base.host?.lowercased(),
              target.user == nil, target.password == nil,
              (target.port ?? Self.defaultPorts[scheme]) == (base.port ?? Self.defaultPorts[scheme]) else { return nil }
        let prefix = base.percentEncodedPath
        let path = target.percentEncodedPath
        guard path.hasPrefix(prefix + "/"), !AuthorizedClient.credentialPaths.contains(String(path.dropFirst(prefix.count)))
        else { return nil }
        return session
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
        let sent = await manager.snapshot
        guard let url = request.url, let session = sent.bearer(for: url) else {
            return try await deliver(request, maxBodyBytes)
        }
        let first = try await deliver(Self.authorize(request, session.pair), maxBodyBytes)
        guard first.status == 401 else { return first }

        let now = await manager.snapshot
        guard now.generation == sent.generation, let current = now.bearer(for: url) else {
            throw SessionError.sessionChanged
        }
        // A bearer that changed since it was sent is replayed without a refresh.
        if current.pair.accessToken == session.pair.accessToken {
            let flight = await manager.refreshFlight(for: now) { [manager, auth, lock] in
                await Self.refresh(now, manager: manager, auth: auth, lock: lock)
            }
            switch await flight?.value {
            case .expired?: throw SessionError.expired
            case .failed?: throw SessionError.refreshFailed
            case .replay?, nil: break
            }
        }
        // The replay guard: a sign-out, replacement or switch may have happened while the
        // refresh was out, and then neither the old pair nor the new account's is sent.
        let latest = await manager.snapshot
        guard latest.generation == sent.generation, let renewed = latest.bearer(for: url) else {
            throw SessionError.sessionChanged
        }
        let replay = try await deliver(Self.authorize(request, renewed.pair), maxBodyBytes)
        // A refused replay doesn't prove the family is dead: during a rollout a replica
        // without mobile auth answers 401 to a live pair. Only a refused refresh ends it.
        if replay.status == 401 { throw SessionError.refreshFailed }
        return replay
    }

    private func deliver(_ request: URLRequest, _ maxBodyBytes: Int) async throws -> AuthReply {
        guard let reply = try await http.send(request, maxBodyBytes: maxBodyBytes) else { throw SessionError.transport }
        return reply
    }

    private static func authorize(_ request: URLRequest, _ pair: TokenPair) -> URLRequest {
        var request = request
        request.setValue("Bearer \(pair.accessToken)", forHTTPHeaderField: "Authorization")
        return request
    }

    /// The flight itself, inside the cross-process lock. The rotated pair is in the
    /// Keychain before any caller replays and before another process can read it.
    private static func refresh(_ expected: SessionSnapshot, manager: SessionManager, auth: any SessionAuth,
                                lock: any RefreshLock) async -> RefreshOutcome {
        guard let session = expected.session else { return .replay }
        do {
            return try await lock.withLock { () async throws -> RefreshOutcome in
                if try await manager.adoptStored(over: expected) != nil { return .replay }
                switch try await auth.refresh(server: session.server, refreshToken: session.pair.refreshToken) {
                case let .success(pair):
                    if try await manager.replace(expected, with: pair) != nil { return .replay }
                    await revokeIfSignedOut(expected, late: pair, manager: manager, auth: auth)
                    return .replay
                case let .failure(.rejected(status, _, _, _)) where status == 400 || status == 401:
                    // False when the snapshot moved on: the replay guard sorts that out.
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
