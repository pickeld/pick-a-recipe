import UIKit
import os

/// Owns startup: picker, the handshake, then sign-in through `SignInFlow`. One
/// handshake at a time; a replaced or cancelled one neither renders nor saves.
@MainActor
final class AppCoordinator {
    private static let log = Logger(subsystem: "com.pickel.pickarecipe", category: "setup")

    private let window: UIWindow
    private let store: ServerStore
    private let client: any HandshakeClient
    private let probe: any LocalNetworkProbing
    private let sessions: SessionManager
    let flow: SignInFlow
    /// Asks before a server change signs the user out. Replaced in tests.
    var confirmServerChange: @MainActor () async -> Bool = { true }
    private var attempt: Task<Void, Never>?
    private var attemptID = 0
    private var address: String?
    private var changing = false
    private var confirmation: Confirmation?

    init(window: UIWindow, store: ServerStore = ServerStore(store: UserDefaultsKeyValueStore()),
         client: any HandshakeClient = URLSessionHandshakeClient(),
         probe: any LocalNetworkProbing = NWLocalNetworkProbe(),
         sessions: SessionManager = AppGraph.shared.sessions,
         api: any SignInAPI = AppGraph.shared.signInAPI, browser: (any BrowserSession)? = nil) {
        self.window = window
        self.store = store
        self.client = client
        self.probe = probe
        self.sessions = sessions
        flow = SignInFlow(manager: sessions, api: api, browser: browser ?? WebAuthenticationBrowser(window: window))
        flow.onChange = { [weak self] in self?.render($0) }
        flow.onRecheck = { [weak self] in self?.retryHandshake() }
        confirmServerChange = { [weak self] in await self?.askToChangeServer() ?? false }
    }

    func start() {
        guard let saved = store.read() else {
            setRoot(picker(prefill: nil))
            return
        }
        // A sub-path address saved by an earlier build is refused without a request.
        if ServerURL.hasSubPath(saved) {
            setRoot(picker(prefill: saved, refusedSubPath: true))
        } else {
            check(saved)
        }
    }

    func stop() {
        cancelAttempt()
        flow.stop()
    }

    private func check(_ baseURL: String) {
        cancelAttempt()
        flow.stop()
        let id = attemptID
        address = baseURL
        show(.checking)
        let bundleVersion = Bundle.main.object(forInfoDictionaryKey: "CFBundleVersion") as? String
        let (client, probe) = (client, probe)
        attempt = Task { [weak self] in
            let verdict = await HandshakeCheck.run(baseURL: baseURL, bundleVersion: bundleVersion,
                                                   client: client, probe: probe)
            guard let self, let verdict, id == self.attemptID, !Task.isCancelled else { return }
            guard let status = ServerStatus(verdict) else {
                guard case let .ready(connection) = verdict else { return }
                self.store.save(baseURL)
                // The handshake carries through: its features choose the sign-in methods.
                return self.flow.start(connection)
            }
            self.show(status)
        }
    }

    private func retryHandshake() {
        if let address { check(address) }
    }

    private func cancelAttempt() {
        attempt?.cancel()
        attempt = nil
        attemptID += 1
    }

    private func show(_ status: ServerStatus) {
        Self.log.info("startup: \(String(describing: status), privacy: .public)")
        if let screen = window.rootViewController as? ServerStatusViewController {
            screen.render(status)
            return
        }
        setRoot(ServerStatusViewController(address: address ?? "", status: status) { [weak self] in
            self?.handle($0)
        })
    }

    private func render(_ state: SignInState) {
        switch state {
        case .verifying: show(.verifyingSession)
        case .signingOut: show(.signingOut)
        case .blocked(.mobileAuthUnavailable): show(.mobileAuthUnavailable)
        case .blocked(.noMethods): show(.noAuthMethods)
        case .blocked(.storage): show(.authStorage)
        case let .form(form):
            Self.log.info("startup: sign-in form")
            if let screen = window.rootViewController as? SignInViewController { return screen.render(form) }
            setRoot(SignInViewController(address: address ?? "", form: form) { [weak self] in
                self?.handle($0)
            })
        case let .signedIn(username):
            Self.log.info("startup: signed in")
            setRoot(SignedInViewController(username: username) { [weak self] in self?.handle($0) })
        }
    }

    private func handle(_ action: ServerStatusViewController.Action) {
        switch action {
        case .retry:
            let status = (window.rootViewController as? ServerStatusViewController)?.status
            // Problems found after the handshake are the flow's to retry.
            if let status, [ServerStatus.authStorage, .mobileAuthUnavailable, .noAuthMethods].contains(status) {
                flow.retry()
            } else {
                retryHandshake()
            }
        case .change:
            changeServer()
        case .openSettings:
            Task {
                let opened = await UIApplication.shared.open(URL(string: UIApplication.openSettingsURLString)!)
                if !opened, case .localNetworkDenied? = (window.rootViewController as? ServerStatusViewController)?.status {
                    show(.localNetworkDenied(settingsFailed: true))
                }
            }
        }
    }

    /// What the sign-in screens report. Internal for the tests.
    func handle(_ action: SessionAction) {
        switch action {
        case let .submit(username, password): flow.submitPassword(username: username, password: password)
        case .retry: flow.retry()
        case .openSetup: flow.openSetup()
        case .signOut: flow.signOut()
        case .change: changeServer()
        case .sso: flow.beginSSO()
        }
    }

    /// Ends the session on the server that issued it before the address goes, so no
    /// pair outlives its server. A failed clear keeps the address and shows why.
    private func changeServer() {
        guard !changing else { return }
        changing = true
        Task { [weak self] in
            guard let self else { return }
            defer { self.changing = false }
            // Read the Keychain first: before a handshake passes, memory holds no session
            // yet. An unreadable one leaves the address and the credentials as they are.
            guard let stored = try? await self.sessions.load() else {
                return Self.log.error("change server: the saved sign-in could not be read")
            }
            if stored.session != nil, !(await self.confirmServerChange()) { return }
            self.cancelAttempt()
            guard await self.flow.signOutForServerChange() else { return }
            self.store.clear()
            self.setRoot(self.picker(prefill: self.address))
        }
    }

    /// True while the server-change question is up. For the tests.
    var isAsking: Bool { confirmation != nil }
    var isChanging: Bool { changing }

    /// Replaces the screen. A server-change question still up goes with the screen it
    /// was asked over, answered as Cancel, so a change never waits on an alert that's gone.
    private func setRoot(_ controller: UIViewController) {
        if let confirmation {
            self.confirmation = nil
            window.rootViewController?.presentedViewController?.dismiss(animated: false)
            confirmation.answer(false)
        }
        window.rootViewController = controller
    }

    private func askToChangeServer() async -> Bool {
        guard let presenter = window.rootViewController else { return true }
        defer { confirmation = nil }
        return await withCheckedContinuation { continuation in
            let confirmation = Confirmation(continuation)
            self.confirmation = confirmation
            let alert = UIAlertController(title: String(localized: "Change servers?"),
                                          message: String(localized: "Changing servers signs you out of the current server."),
                                          preferredStyle: .alert)
            alert.addAction(UIAlertAction(title: String(localized: "Cancel"), style: .cancel) { _ in
                confirmation.answer(false)
            })
            alert.addAction(UIAlertAction(title: String(localized: "Change server"), style: .destructive) { _ in
                confirmation.answer(true)
            })
            presenter.present(alert, animated: true)
        }
    }

    private func picker(prefill: String?, refusedSubPath: Bool = false) -> UIViewController {
        ServerPickerViewController(prefill: prefill, refusedSubPath: refusedSubPath) { [weak self] in self?.check($0) }
    }
}

/// The server-change answer, given once: by a button, or as Cancel when the screen
/// under the alert is replaced.
private final class Confirmation: @unchecked Sendable {
    private let lock = NSLock()
    private var continuation: CheckedContinuation<Bool, Never>?

    init(_ continuation: CheckedContinuation<Bool, Never>) { self.continuation = continuation }

    func answer(_ value: Bool) {
        let waiting = lock.withLock {
            defer { continuation = nil }
            return continuation
        }
        waiting?.resume(returning: value)
    }
}
