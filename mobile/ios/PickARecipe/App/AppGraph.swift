import Foundation

/// The process's one session owner and the clients built on it, as Android's AppGraph:
/// every scene and screen shares them, so there is one writer and one refresh flight.
final class AppGraph: Sendable {
    static let shared = AppGraph()

    let auth: AuthAPI
    let sessions: SessionManager
    let authorized: AuthorizedClient

    init() {
        let version = Bundle.main.object(forInfoDictionaryKey: "CFBundleVersion") as? String
        // An invalid build is stopped by the handshake check before any auth call.
        auth = AuthAPI(userAgent: HandshakeCheck.userAgent(build: HandshakeCheck.appBuild(version) ?? 0),
                       deviceLabel: AuthAPI.deviceLabel())
        sessions = SessionManager(store: KeychainCredentialStore(), auth: auth)
        authorized = AuthorizedClient(manager: sessions, auth: auth)
    }

    var signInAPI: LiveSignInAPI { LiveSignInAPI(api: auth, client: authorized) }
}
