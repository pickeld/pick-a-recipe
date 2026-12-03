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
    private var attempt: Task<Void, Never>?
    private var attemptID = 0
    private var address: String?

    init(window: UIWindow, store: ServerStore = ServerStore(store: UserDefaultsKeyValueStore()),
         client: any HandshakeClient = URLSessionHandshakeClient(),
         probe: any LocalNetworkProbing = NWLocalNetworkProbe(),
         sessions: SessionManager = AppGraph.shared.sessions,
         api: any SignInAPI = AppGraph.shared.signInAPI) {
        self.window = window
        self.store = store
        self.client = client
        self.probe = probe
        self.sessions = sessions
        flow = SignInFlow(manager: sessions, api: api)
        flow.onChange = { [weak self] in self?.render($0) }
        flow.onRecheck = { [weak self] in self?.retryHandshake() }
    }

    func start() {
        guard let saved = store.read() else {
            window.rootViewController = picker(prefill: nil)
            return
        }
        // A sub-path address saved by an earlier build is refused without a request.
        if ServerURL.hasSubPath(saved) {
            window.rootViewController = picker(prefill: saved, refusedSubPath: true)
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
        window.rootViewController = ServerStatusViewController(address: address ?? "", status: status) { [weak self] in
            self?.handle($0)
        }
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
            window.rootViewController = SignInViewController(address: address ?? "", form: form) { [weak self] in
                self?.handle($0)
            }
        case let .signedIn(username):
            Self.log.info("startup: signed in")
            window.rootViewController = SignedInViewController(username: username) { [weak self] in self?.handle($0) }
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
        case .retry: flow.retry()
        case .signOut: flow.signOut()
        case .change: changeServer()
        }
    }

    /// Back to the picker. A stored pair stays until another server passes; that
    /// server's restore then ends it on the server that issued it.
    private func changeServer() {
        cancelAttempt()
        flow.stop()
        store.clear()
        window.rootViewController = picker(prefill: address)
    }

    private func picker(prefill: String?, refusedSubPath: Bool = false) -> UIViewController {
        ServerPickerViewController(prefill: prefill, refusedSubPath: refusedSubPath) { [weak self] in self?.check($0) }
    }
}
