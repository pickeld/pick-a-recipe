import AuthenticationServices
import UIKit

/// How the browser sign-in came back.
enum BrowserOutcome: Sendable, Equatable {
    case callback(URL)
    /// The user closed the sheet. The session is gone, so no callback can follow.
    case cancelled
    /// The session could not be shown.
    case unavailable
}

/// The browser half of sign-in. `WebAuthenticationBrowser` is the real one; tests fake it.
@MainActor
protocol BrowserSession {
    /// Shows `url` and answers once, when the browser comes back.
    func signIn(at url: URL) async -> BrowserOutcome
}

/// `ASWebAuthenticationSession` on the `par` scheme. Not ephemeral, so the identity
/// provider's own sign-in cookie is reused and a returning user isn't asked again. The
/// callback reaches only this session's completion handler, never the app's open-URL
/// handler, so only the attempt that opened the browser can receive it.
@MainActor
final class WebAuthenticationBrowser: BrowserSession {
    static let callbackScheme = "par"

    private let anchor: WindowAnchor
    private var session: ASWebAuthenticationSession?

    init(window: UIWindow) { anchor = WindowAnchor(window: window) }

    func signIn(at url: URL) async -> BrowserOutcome {
        session?.cancel()
        let answer = OneAnswer()
        return await withCheckedContinuation { continuation in
            answer.set(continuation)
            let session = ASWebAuthenticationSession(url: url, callback: .customScheme(Self.callbackScheme)) { url, error in
                if let url {
                    answer.give(.callback(url))
                } else if (error as? ASWebAuthenticationSessionError)?.code == .canceledLogin {
                    answer.give(.cancelled)
                } else {
                    answer.give(.unavailable)
                }
            }
            session.prefersEphemeralWebBrowserSession = false
            session.presentationContextProvider = anchor
            self.session = session
            if !session.start() { answer.give(.unavailable) }
        }
    }
}

/// The window the sheet is shown over.
private final class WindowAnchor: NSObject, ASWebAuthenticationPresentationContextProviding {
    private let window: UIWindow

    init(window: UIWindow) { self.window = window }

    func presentationAnchor(for session: ASWebAuthenticationSession) -> ASPresentationAnchor { window }
}

/// Resumes its continuation once, whichever of `start()` failing and the completion
/// handler answers first.
private final class OneAnswer: @unchecked Sendable {
    private let lock = NSLock()
    private var continuation: CheckedContinuation<BrowserOutcome, Never>?

    func set(_ continuation: CheckedContinuation<BrowserOutcome, Never>) { lock.withLock { self.continuation = continuation } }

    func give(_ outcome: BrowserOutcome) {
        let waiting = lock.withLock {
            defer { continuation = nil }
            return continuation
        }
        waiting?.resume(returning: outcome)
    }
}
