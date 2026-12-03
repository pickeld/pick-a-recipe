import UIKit

/// What the status screen shows. Carries no address, so it is safe to log.
enum ServerStatus: Equatable {
    case checking, serverTooOld, appTooOld, notRecognized
    case unreachable, certificate, invalidAppBuild
    case localNetworkDenied(settingsFailed: Bool)
    /// After the handshake, from `SignInFlow`.
    case verifyingSession, signingOut, mobileAuthUnavailable, noAuthMethods, authStorage

    /// Nil for a server that passed: sign-in takes over from there.
    init?(_ verdict: ServerVerdict) {
        switch verdict {
        case .ready: return nil
        case .invalidAppBuild: self = .invalidAppBuild
        case .serverTooOld: self = .serverTooOld
        case .notPickARecipe: self = .notRecognized
        case .appTooOld: self = .appTooOld
        case .unreachable(.network): self = .unreachable
        case .unreachable(.tls): self = .certificate
        case .localNetworkDenied: self = .localNetworkDenied(settingsFailed: false)
        }
    }
}

/// Checking, a problem, or connected: renders one `ServerStatus` and reports taps.
/// Which screen comes next is the coordinator's decision.
final class ServerStatusViewController: UIViewController {
    enum Action { case retry, change, openSettings }

    private let address: String
    private let onAction: (Action) -> Void
    private var stack = UIStackView()
    private(set) var status: ServerStatus

    init(address: String, status: ServerStatus, onAction: @escaping (Action) -> Void) {
        self.address = address
        self.status = status
        self.onAction = onAction
        super.init(nibName: nil, bundle: nil)
    }

    required init?(coder: NSCoder) { fatalError("not used") }

    override func viewDidLoad() {
        super.viewDidLoad()
        stack = installScrollingStack()
        render(status)
    }

    func render(_ status: ServerStatus) {
        self.status = status
        guard isViewLoaded else { return }
        stack.arrangedSubviews.forEach { $0.removeFromSuperview() }
        let (title, messages, actions) = content(for: status)
        if [.checking, .verifyingSession, .signingOut].contains(status) {
            let spinner = UIActivityIndicatorView(style: .large)
            spinner.startAnimating()
            stack.addArrangedSubview(spinner)
        }
        stack.addArrangedSubview(label(title, style: .title2))
        messages.forEach { stack.addArrangedSubview(label($0, style: .body)) }
        let server = label(address, style: .footnote, color: .secondaryLabel)
        server.semanticContentAttribute = .forceLeftToRight
        server.textAlignment = .left
        stack.addArrangedSubview(server)
        for (index, action) in actions.enumerated() {
            stack.addArrangedSubview(button(action, prominent: index == 0 && actions.count > 1))
        }
        UIAccessibility.post(notification: .screenChanged, argument: stack.arrangedSubviews.first)
    }

    private func content(for status: ServerStatus) -> (String, [String], [Action]) {
        switch status {
        case .checking:
            return (String(localized: "Checking server…"), [], [.change])
        case .verifyingSession:
            return (String(localized: "Checking your session…"), [], [.change])
        case .signingOut:
            return (String(localized: "Signing out…"), [], [])
        case .mobileAuthUnavailable:
            return (String(localized: "Mobile sign-in unavailable"), [String(localized:
                "Mobile sign-in is not configured on this server. Contact your server administrator.")], [.retry, .change])
        case .noAuthMethods:
            return (String(localized: "Mobile sign-in unavailable"),
                    [String(localized: "This server does not offer a sign-in method the app can use.")], [.retry, .change])
        case .authStorage:
            return (String(localized: "Could not access saved sign-in"),
                    [String(localized: "The app could not read or update its saved sign-in. Try again.")], [.retry, .change])
        case .serverTooOld:
            return (String(localized: "Server update needed"),
                    [String(localized: "Update the Pick-a-Recipe server, then try again.")], [.retry, .change])
        case .appTooOld:
            return (String(localized: "App update needed"),
                    [String(localized: "This server needs a newer build of Pick-a-Recipe.")], [.retry, .change])
        case .notRecognized:
            return (String(localized: "Server not recognized"), [String(localized:
                "The address didn't return a compatible Pick-a-Recipe response. Check the address and try again.")],
                    [.retry, .change])
        case .unreachable:
            return (String(localized: "Couldn't reach the server"),
                    [String(localized: "Check your network connection and the server address, then try again.")],
                    [.retry, .change])
        case .certificate:
            return (String(localized: "Couldn't reach the server"), [String(localized:
                "The secure connection failed. Check that the server uses a certificate trusted by this iPhone.")],
                    [.retry, .change])
        case let .localNetworkDenied(settingsFailed):
            var messages = [String(localized: "In Settings, allow Pick-a-Recipe to access the local network, then try again.")]
            if settingsFailed { messages.append(String(localized: "Couldn't open Settings. Open it manually, then try again.")) }
            return (String(localized: "Local network access is off"), messages, [.openSettings, .retry, .change])
        case .invalidAppBuild:
            return (String(localized: "Invalid app build"),
                    [String(localized: "Rebuild Pick-a-Recipe with a valid build number.")], [.change])
        }
    }

    private func button(_ action: Action, prominent: Bool) -> UIButton {
        var configuration: UIButton.Configuration = prominent ? .borderedProminent() : .bordered()
        switch action {
        case .retry: configuration.title = String(localized: "Try again")
        case .change: configuration.title = String(localized: "Change server")
        case .openSettings: configuration.title = String(localized: "Open Settings")
        }
        return UIButton(configuration: configuration, primaryAction: UIAction { [weak self] _ in self?.onAction(action) })
    }
}

extension UIViewController {
    /// A vertical stack in a scroll view, so the largest Dynamic Type sizes still fit.
    func installScrollingStack() -> UIStackView {
        view.backgroundColor = .systemBackground
        let scroll = UIScrollView()
        let stack = UIStackView()
        stack.axis = .vertical
        stack.spacing = 16
        scroll.translatesAutoresizingMaskIntoConstraints = false
        stack.translatesAutoresizingMaskIntoConstraints = false
        view.addSubview(scroll)
        scroll.addSubview(stack)
        let margins = view.layoutMarginsGuide
        NSLayoutConstraint.activate([
            scroll.topAnchor.constraint(equalTo: view.safeAreaLayoutGuide.topAnchor),
            scroll.bottomAnchor.constraint(equalTo: view.keyboardLayoutGuide.topAnchor),
            scroll.leadingAnchor.constraint(equalTo: view.leadingAnchor),
            scroll.trailingAnchor.constraint(equalTo: view.trailingAnchor),
            scroll.contentLayoutGuide.widthAnchor.constraint(equalTo: scroll.frameLayoutGuide.widthAnchor),
            stack.topAnchor.constraint(equalTo: scroll.contentLayoutGuide.topAnchor, constant: 32),
            stack.bottomAnchor.constraint(equalTo: scroll.contentLayoutGuide.bottomAnchor, constant: -16),
            stack.leadingAnchor.constraint(equalTo: margins.leadingAnchor),
            stack.trailingAnchor.constraint(equalTo: margins.trailingAnchor),
        ])
        return stack
    }

    func label(_ text: String, style: UIFont.TextStyle, color: UIColor = .label) -> UILabel {
        let label = UILabel()
        label.text = text
        label.font = .preferredFont(forTextStyle: style)
        label.adjustsFontForContentSizeCategory = true
        label.numberOfLines = 0
        label.textColor = color
        return label
    }
}
