import UIKit

/// The server calls sign-in makes. `LiveSignInAPI` is the real one; tests fake it.
/// Every call throws only `CancellationError`.
protocol SignInAPI: Sendable {
    /// The password goes as typed.
    func login(server: String, username: String, password: String) async throws -> AuthResult<TokenPair>
    /// `/me` with the selected session's bearer, refreshed on a 401.
    func me(server: String) async throws -> AuthResult<MobileIdentity>
    func loginURL(server: String, challenge: String) async throws -> AuthResult<LoginURL>
    func exchange(server: String, code: String, verifier: String) async throws -> AuthResult<TokenPair>
    /// Display only; nil on any failure.
    func providerName(server: String) async -> String?
}

struct LiveSignInAPI: SignInAPI {
    let api: AuthAPI
    let client: AuthorizedClient

    func login(server: String, username: String, password: String) async throws -> AuthResult<TokenPair> {
        try await api.login(server: server, username: username, password: password)
    }

    func me(server: String) async throws -> AuthResult<MobileIdentity> {
        try await api.me(server: server, through: client)
    }

    func loginURL(server: String, challenge: String) async throws -> AuthResult<LoginURL> {
        try await api.loginURL(server: server, challenge: challenge)
    }

    func exchange(server: String, code: String, verifier: String) async throws -> AuthResult<TokenPair> {
        try await api.exchange(server: server, code: code, verifier: verifier)
    }

    func providerName(server: String) async -> String? { await api.providerName(server: server) }
}

/// Why the form shows a message. Only a 429's own text is ever shown from the server.
enum SignInProblem: Sendable, Equatable {
    case restoreFailed, invalidCredentials, ssoOnly, setupRequired, setupOpenFailed, rateLimited, unavailable, failed
    case notAuthorized, providerUnreachable, incomplete, cancelled, browserUnavailable

    /// The plan's mapping of a callback `error`. Provider codes are never shown.
    init(callbackError error: String) {
        switch error {
        case "not_authorized": self = .notAuthorized
        case "server_misconfigured": self = .unavailable
        case "token_exchange_failed", "temporarily_unavailable": self = .providerUnreachable
        case "invalid_request", "invalid_grant": self = .incomplete
        case "access_denied": self = .cancelled
        default: self = .failed
        }
    }
}

struct SignInForm: Sendable, Equatable {
    var password: Bool
    var sso: Bool
    /// From `/api/auth/status`; nil shows the generic label.
    var providerName: String?
    var problem: SignInProblem?
    /// A 429's text, shown as it is, and its Retry-After in seconds.
    var serverText: String?
    var retryAfter: Int?
    var canRetry = false
    /// A submit and its `/me` are running.
    var busy = false
    /// Submit is off until a 429's Retry-After has passed.
    var locked = false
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
    private let openURL: @MainActor (URL) async -> Bool
    private let browser: any BrowserSession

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
    private var unlock: Task<Void, Never>?
    /// Each server's 429 deadline. It outlives the form: a new handshake, Try again or
    /// a browser attempt redraws the form, and the wait still holds.
    private var cooldowns: [String: ContinuousClock.Instant] = [:]
    private var retryAction = Retry.none
    private var providerName: String?
    private var providerTask: Task<Void, Never>?

    init(manager: SessionManager, api: any SignInAPI, browser: any BrowserSession,
         openURL: @escaping @MainActor (URL) async -> Bool = { await UIApplication.shared.open($0) }) {
        self.manager = manager
        self.api = api
        self.browser = browser
        self.openURL = openURL
    }

    /// No auth traffic, and a retained pair stays, until the flags offer a method.
    func start(_ connection: ServerConnection) {
        server = connection.baseURL
        options = AuthOptions(features: connection.handshake.features)
        fetchProviderName()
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
        unlock?.cancel()
        unlock = nil
        epoch += 1
    }

    /// Ignored while a submit runs, so a double tap sends one request.
    func retry() {
        if case let .form(form) = state, form.busy { return }
        switch retryAction {
        case .none: break
        case .recheck: onRecheck?()
        case let .work(work): run(work)
        }
    }

    /// The password is never trimmed, stored or logged.
    func submitPassword(username: String, password: String) {
        guard case var .form(form) = state, form.password, !form.busy, !form.locked, cooldown == nil else { return }
        form.problem = nil
        form.serverText = nil
        form.retryAfter = nil
        form.canRetry = false
        form.busy = true
        state = .form(form)
        run { [weak self] in await self?.signIn($0, username: username, password: password) }
    }

    /// A 409 `setup_required`: the first account is made in the web app, in Safari.
    func openSetup() {
        guard let server, let url = ServerURL.url("/setup", under: server) else { return }
        Task { [weak self] in
            guard let self, !(await self.openURL(url)), case var .form(form) = self.state else { return }
            form.problem = .setupOpenFailed
            self.state = .form(form)
        }
    }

    /// Browser sign-in, PKCE S256 only. The attempt is stored before the browser opens,
    /// and its code and verifier go once, only to the server that started it.
    func beginSSO() {
        guard case var .form(form) = state, form.sso, !form.busy else { return }
        form.problem = nil
        form.serverText = nil
        form.retryAfter = nil
        form.canRetry = false
        form.busy = true
        state = .form(form)
        run { [weak self] in await self?.browserSignIn($0) }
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
            await verify(id, generation: snapshot.generation, fresh: false)
        }
    }

    /// `/me` for the session of `generation`. A stored pair that can't be checked stays,
    /// with Try again. A `fresh` one `/me` won't vouch for is revoked and dropped, and
    /// only that one: the expected generation spares a newer sign-in.
    private func verify(_ id: Int, generation: Int, fresh: Bool) async {
        guard let server else { return }
        if !fresh { state = .verifying }
        let result = (try? await api.me(server: server)) ?? .failure(.transport)
        let now = await manager.snapshot
        guard live(id) else { return }
        if now.generation != generation || now.session == nil {
            // A refused refresh ended it during the check, or something else did meanwhile.
            return showForm(fresh ? .failed : nil)
        }
        switch result {
        case let .success(identity):
            state = .signedIn(username: identity.username)
        case .failure where fresh:
            do {
                try await manager.signOut(expected: generation)
            } catch {
                return storageFailed(id) { [weak self] in await self?.restore($0) }
            }
            if live(id) { showForm(.failed) }
        case .failure:
            showForm(.restoreFailed, retry: .work { [weak self] in
                await self?.verify($0, generation: generation, fresh: false)
            })
        }
    }

    private func signIn(_ id: Int, username: String, password: String) async {
        guard let server else { return }
        let ticket: AuthTicket
        do {
            ticket = try await manager.beginSignIn(server: server)
        } catch {
            return storageFailed(id) { [weak self] in await self?.restore($0) }
        }
        // The request runs on its own, so leaving the screen can't cancel a login the
        // server has already answered. An issued pair is installed even if this work was
        // replaced: the ticket decides, and the manager revokes a pair it can't install.
        let api = self.api
        let result = await Task {
            (try? await api.login(server: server, username: username, password: password)) ?? .failure(.transport)
        }.value
        if case let .success(pair) = result { return await acceptPair(id, ticket, pair) }
        guard live(id) else { return }
        guard case let .failure(.rejected(status, serverText, retryAfter, setupRequired)) = result else {
            return showForm(.failed)
        }
        switch status {
        case 401: showForm(.invalidCredentials)
        // Password sign-in is off: Try again rechecks the server's flags.
        case 400: showForm(.ssoOnly, retry: .recheck)
        case 409: showForm(setupRequired ? .setupRequired : .failed)
        case 429: showForm(.rateLimited, serverText: serverText, retryAfter: retryAfter)
        case 503: showForm(.unavailable)
        default: showForm(.failed)
        }
    }

    /// Installs a newly issued pair, then checks it with `/me`: the one path for every
    /// sign-in method.
    private func acceptPair(_ id: Int, _ ticket: AuthTicket, _ pair: TokenPair) async {
        let manager = self.manager
        // Also on its own: a pair the ticket can't take is revoked over the network, and
        // a cancelled task would cancel that request.
        let installed: InstallResult
        do {
            installed = try await Task { try await manager.install(ticket, pair) }.value
        } catch {
            // The manager revoked the pair it could not store; Try again restores.
            return storageFailed(id) { [weak self] in await self?.restore($0) }
        }
        guard live(id) else { return }
        switch installed {
        case .superseded: showForm(.failed)
        case let .installed(snapshot): await verify(id, generation: snapshot.generation, fresh: true)
        }
    }

    private func browserSignIn(_ id: Int) async {
        guard let server else { return }
        let verifier = PKCE.makeVerifier()
        let login: LoginURL
        do {
            let ticket = try await manager.beginSignIn(server: server)
            let reply = (try? await api.loginURL(server: server, challenge: PKCE.challenge(for: verifier)))
                ?? .failure(.transport)
            guard live(id) else { return }
            switch reply {
            case let .success(value): login = value
            case .failure(.pkceUnsupported), .failure(.rejected(503, _, _, _)): return showForm(.unavailable)
            case .failure: return showForm(.failed)
            }
            let record = PendingSignIn(server: server, state: login.state, verifier: verifier, createdAt: Date())
            // False when overtaken: the work that overtook it renders.
            guard try await manager.savePendingIfCurrent(ticket, record) else { return }
        } catch {
            return storageFailed(id) { [weak self] in await self?.restore($0) }
        }
        guard live(id) else { return }
        let outcome = await browser.signIn(at: login.authURL)
        if case let .callback(url) = outcome { return await complete(id, url.absoluteString) }
        // No callback can follow a closed session: end the attempt and its record.
        guard live(id) else { return }
        _ = try? await manager.beginSignIn(server: server)
        if live(id) { showForm(outcome == .cancelled ? .cancelled : .browserUnavailable) }
    }

    /// Claims the stored attempt the callback answers, matched by state, once. Work
    /// replaced meanwhile (a sign-out, a server change) claims nothing; the manager
    /// has already cleared its record.
    private func complete(_ id: Int, _ uri: String) async {
        guard live(id), let server else { return }
        guard let callback = AuthCallback.parse(uri), let state = callback.state else { return showForm(.incomplete) }
        let claim: ClaimedCallback?
        do {
            claim = try await manager.claimCallback(server: server, state: state)
        } catch {
            return storageFailed(id) { [weak self] in await self?.restore($0) }
        }
        guard live(id) else { return }
        guard let claim else { return showForm(.incomplete) }
        let code: String
        switch callback {
        case let .error(error, _): return showForm(SignInProblem(callbackError: error))
        case let .code(value, _): code = value
        }
        let (api, pending) = (self.api, claim.pending)
        // The code is spent once sent: the answer is seen through even if this work is replaced.
        let reply = await Task {
            (try? await api.exchange(server: pending.server, code: code, verifier: pending.verifier)) ?? .failure(.transport)
        }.value
        if case let .success(pair) = reply { return await acceptPair(id, claim.ticket, pair) }
        guard live(id) else { return }
        switch reply {
        case .failure(.rejected(503, _, _, _)): showForm(.unavailable)
        case .failure(.rejected): showForm(.incomplete)
        default: showForm(.failed)
        }
    }

    private func fetchProviderName() {
        providerTask?.cancel()
        providerName = nil
        guard options.oidc, let server else { return }
        let api = self.api
        providerTask = Task { [weak self] in
            let name = await api.providerName(server: server)
            guard let self, !Task.isCancelled, self.server == server else { return }
            self.providerName = name
            if case var .form(form) = self.state, form.sso {
                form.providerName = name
                self.state = .form(form)
            }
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

    private func showForm(_ problem: SignInProblem? = nil, serverText: String? = nil, retryAfter: Int? = nil,
                          retry: Retry = .none) {
        guard options.localAuth || options.oidc else {
            retryAction = .recheck
            state = .blocked(.noMethods)
            return
        }
        retryAction = retry
        var canRetry = true
        if case .none = retry { canRetry = false }
        if let server, problem == .rateLimited, let retryAfter, retryAfter > 0 {
            cooldowns[server] = ContinuousClock.now.advanced(by: .seconds(retryAfter))
        }
        var shown = problem
        var wait: Int?
        if let remaining = cooldown {
            // Whole seconds, rounded up, so the text never says 0 while still locked.
            wait = Int(remaining.components.seconds) + (remaining.components.attoseconds > 0 ? 1 : 0)
            if shown == nil { shown = .rateLimited }
        }
        state = .form(SignInForm(password: options.localAuth, sso: options.oidc,
                                 providerName: options.oidc ? providerName : nil, problem: shown,
                                 serverText: serverText, retryAfter: wait, canRetry: canRetry, locked: wait != nil))
        unlock?.cancel()
        guard let server, let deadline = cooldowns[server], wait != nil else { return }
        unlock = Task { [weak self] in
            try? await Task.sleep(until: deadline, clock: .continuous)
            guard !Task.isCancelled, let self, case var .form(form) = self.state else { return }
            form.locked = false
            self.state = .form(form)
        }
    }

    /// What is left of this server's 429 wait; nil once it has passed.
    private var cooldown: Duration? {
        guard let server, let deadline = cooldowns[server] else { return nil }
        let remaining = ContinuousClock.now.duration(to: deadline)
        return remaining > .zero ? remaining : nil
    }
}
