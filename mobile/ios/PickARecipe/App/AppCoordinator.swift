import UIKit
import os

/// Owns server setup: picker, checking, then a problem or the connected screen. One
/// attempt at a time; a replaced or cancelled one neither renders nor saves.
@MainActor
final class AppCoordinator {
    private static let log = Logger(subsystem: "com.pickel.pickarecipe", category: "setup")

    private let window: UIWindow
    private let store: ServerStore
    private let client: any HandshakeClient
    private let probe: any LocalNetworkProbing
    private var attempt: Task<Void, Never>?
    private var attemptID = 0
    private var address: String?
    /// The server that passed the handshake. Sign-in (P1-6) starts from here.
    private(set) var connection: ServerConnection?

    init(window: UIWindow, store: ServerStore = ServerStore(store: UserDefaultsKeyValueStore()),
         client: any HandshakeClient = URLSessionHandshakeClient(),
         probe: any LocalNetworkProbing = NWLocalNetworkProbe()) {
        self.window = window
        self.store = store
        self.client = client
        self.probe = probe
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

    func stop() { cancelAttempt() }

    private func check(_ baseURL: String) {
        cancelAttempt()
        let id = attemptID
        address = baseURL
        connection = nil
        show(.checking)
        let bundleVersion = Bundle.main.object(forInfoDictionaryKey: "CFBundleVersion") as? String
        let (client, probe) = (client, probe)
        attempt = Task { [weak self] in
            let verdict = await HandshakeCheck.run(baseURL: baseURL, bundleVersion: bundleVersion,
                                                   client: client, probe: probe)
            guard let self, let verdict, id == self.attemptID, !Task.isCancelled else { return }
            if case let .ready(connection) = verdict {
                self.store.save(baseURL)
                self.connection = connection
            }
            self.show(ServerStatus(verdict))
        }
    }

    private func cancelAttempt() {
        attempt?.cancel()
        attempt = nil
        attemptID += 1
    }

    private func show(_ status: ServerStatus) {
        Self.log.info("server setup: \(String(describing: status), privacy: .public)")
        if let screen = window.rootViewController as? ServerStatusViewController {
            screen.render(status)
            return
        }
        window.rootViewController = ServerStatusViewController(address: address ?? "", status: status) { [weak self] in
            self?.handle($0)
        }
    }

    private func handle(_ action: ServerStatusViewController.Action) {
        switch action {
        case .retry:
            if let address { check(address) }
        case .change:
            // P1-6 signs out and invalidates tokens here, before the address goes.
            cancelAttempt()
            store.clear()
            connection = nil
            window.rootViewController = picker(prefill: address)
        case .openSettings:
            Task {
                let opened = await UIApplication.shared.open(URL(string: UIApplication.openSettingsURLString)!)
                if !opened, case .localNetworkDenied? = (window.rootViewController as? ServerStatusViewController)?.status {
                    show(.localNetworkDenied(settingsFailed: true))
                }
            }
        }
    }

    private func picker(prefill: String?, refusedSubPath: Bool = false) -> UIViewController {
        ServerPickerViewController(prefill: prefill, refusedSubPath: refusedSubPath) { [weak self] in self?.check($0) }
    }
}
