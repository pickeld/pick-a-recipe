import UIKit

/// The server calls sign-in makes. `LiveSignInAPI` is the real one; tests fake it.
/// Every call throws only `CancellationError`.
protocol SignInAPI: Sendable {
    /// `/me` with the selected session's bearer, refreshed on a 401.
    func me(server: String) async throws -> AuthResult<MobileIdentity>
}

struct LiveSignInAPI: SignInAPI {
    let api: AuthAPI
    let client: AuthorizedClient

    func me(server: String) async throws -> AuthResult<MobileIdentity> {
        try await api.me(server: server, through: client)
    }
}

/// Why the sign-in screen shows a message. Never the server's own text.
enum SignInProblem: Sendable, Equatable {
    case restoreFailed
}

/// The sign-in screen. The password form arrives in the next change; until then the
/// screen offers only Try again and Change server.
struct SignInForm: Sendable, Equatable {
    var password: Bool
    var sso: Bool
    var problem: SignInProblem?
    var canRetry = false
}

enum SignInBlock: Sendable, Equatable { case mobileAuthUnavailable, noMethods, storage }

/// What the sign-in screens show. Carries no address or credential, so it is safe to log.
enum SignInState: Sendable, Equatable {
    /// Checking a stored session with `/me`.
    case verifying
    case signingOut
    case blocked(SignInBlock)
    case form(SignInForm)
    case signedIn(username: String)
}

/// Sign-in for a server that passed the handshake, as Android's LaunchViewModel after
/// its WebView gate: restore the stored session, or show the methods the flags allow.
/// One piece of work at a time; replacing or stopping it means nothing it finishes
/// later renders. `SessionManager` stays the only writer of credentials.
@MainActor
final class SignInFlow {
    typealias Work = @MainActor @Sendable (Int) async -> Void

    private enum Retry {
        case none
        /// Only a fresh handshake can clear it: the coordinator's `onRecheck`.
        case recheck
        case work(Work)
    }

    private let manager: SessionManager
    private let api: any SignInAPI

    var onChange: (@MainActor (SignInState) -> Void)?
    var onRecheck: (@MainActor () -> Void)?
    private(set) var state = SignInState.verifying {
        // Every state is rendered, a repeated one too: after Try again the screen shows
        // "Checking server…", and the same answer must replace it.
        didSet { onChange?(state) }
    }

    private var server: String?
    private(set) var options = AuthOptions(mobileAuth: false, localAuth: false, oidc: false)
    private var epoch = 0
    private var task: Task<Void, Never>?
    private var retryAction = Retry.none

    init(manager: SessionManager, api: any SignInAPI) {
        self.manager = manager
        self.api = api
    }

    /// No auth traffic, and a retained pair stays, until the flags offer a method.
    func start(_ connection: ServerConnection) {
        server = connection.baseURL
        options = AuthOptions(features: connection.handshake.features)
        if !options.mobileAuth || !(options.localAuth || options.oidc) {
            stop()
            retryAction = .recheck
            state = .blocked(options.mobileAuth ? .noMethods : .mobileAuthUnavailable)
            return
        }
        run { [weak self] in await self?.restore($0) }
    }

    /// Stops the running work, so nothing it finishes later renders.
    func stop() {
        task?.cancel()
        task = nil
        epoch += 1
    }

    /// Ignored while a restore runs: the screen showing it has no Try again.
    func retry() {
        switch retryAction {
        case .none: break
        case .recheck: onRecheck?()
        case let .work(work): run(work)
        }
    }

    /// The signed-in screen's Sign out: ends the session on its server, and clears the
    /// device even offline.
    func signOut() {
        run { [weak self] id in
            guard let self, await self.endSession(id), self.live(id) else { return }
            self.showForm()
        }
    }

    /// Before the address changes. False, showing the storage problem, if the device
    /// could not be cleared: the address must then stay.
    func signOutForServerChange() async -> Bool {
        stop()
        return await endSession(epoch)
    }

    // MARK: - Work

    private func run(_ work: @escaping Work) {
        stop()
        let id = epoch
        task = Task { await work(id) }
    }

    private func live(_ id: Int) -> Bool { id == epoch }

    private func restore(_ id: Int) async {
        guard let server else { return }
        state = .verifying
        var snapshot: SessionSnapshot
        do {
            try await manager.selectServer(server)
            snapshot = try await manager.load()
            // Another server's pair is ended on that server, never sent to this one.
            if let session = snapshot.session, session.server != server {
                if live(id) { state = .signingOut }
                try await manager.signOut()
                snapshot = await manager.snapshot
            }
        } catch {
            return storageFailed(id) { [weak self] in await self?.restore($0) }
        }
        guard live(id) else { return }
        if snapshot.session == nil {
            showForm()
        } else {
            await verify(id, generation: snapshot.generation)
        }
    }

    /// `/me` for the stored session of `generation`. A pair that can't be checked stays,
    /// with Try again.
    private func verify(_ id: Int, generation: Int) async {
        guard let server else { return }
        state = .verifying
        let result = (try? await api.me(server: server)) ?? .failure(.transport)
        let now = await manager.snapshot
        guard live(id) else { return }
        // A refused refresh ended it during the check, or something else did meanwhile.
        if now.generation != generation || now.session == nil { return showForm() }
        switch result {
        case let .success(identity):
            state = .signedIn(username: identity.username)
        case .failure:
            showForm(.restoreFailed, retry: .work { [weak self] in await self?.verify($0, generation: generation) })
        }
    }

    private func endSession(_ id: Int) async -> Bool {
        state = .signingOut
        do {
            // Read first, so a pair this launch hasn't loaded is still revoked on its server.
            try await manager.load()
            try await manager.signOut()
            return true
        } catch {
            storageFailed(id) { [weak self] in await self?.restore($0) }
            return false
        }
    }

    private func storageFailed(_ id: Int, retry: @escaping Work) {
        guard live(id) else { return }
        retryAction = .work(retry)
        state = .blocked(.storage)
    }

    private func showForm(_ problem: SignInProblem? = nil, retry: Retry = .none) {
        // Until browser sign-in lands, an OIDC-only server has nothing to offer here.
        guard options.localAuth else {
            retryAction = .recheck
            state = .blocked(.noMethods)
            return
        }
        retryAction = retry
        var canRetry = true
        if case .none = retry { canRetry = false }
        state = .form(SignInForm(password: options.localAuth, sso: false, problem: problem, canRetry: canRetry))
    }
}
