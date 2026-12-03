import UIKit

/// What the sign-in and signed-in screens report. Which screen comes next is the
/// coordinator's decision.
enum SessionAction {
    case retry, signOut, change
}

/// The sign-in screen: its title, the server, and a problem with Try again. The
/// password form comes in the next change. Rendered in place.
final class SignInViewController: UIViewController {
    private let address: String
    private var form: SignInForm
    private let onAction: (SessionAction) -> Void
    private let message = UILabel()
    private var retry = UIButton()

    init(address: String, form: SignInForm, onAction: @escaping (SessionAction) -> Void) {
        self.address = address
        self.form = form
        self.onAction = onAction
        super.init(nibName: nil, bundle: nil)
    }

    required init?(coder: NSCoder) { fatalError("not used") }

    override func viewDidLoad() {
        super.viewDidLoad()
        let stack = installScrollingStack()
        stack.addArrangedSubview(label(String(localized: "Sign in to your server"), style: .title1))
        let server = label(address, style: .footnote, color: .secondaryLabel)
        server.semanticContentAttribute = .forceLeftToRight
        server.textAlignment = .left
        stack.addArrangedSubview(server)

        message.font = .preferredFont(forTextStyle: .footnote)
        message.adjustsFontForContentSizeCategory = true
        message.numberOfLines = 0
        message.textColor = .systemRed
        stack.addArrangedSubview(message)

        retry = actionButton(String(localized: "Try again")) { [weak self] in self?.onAction(.retry) }
        let change = actionButton(String(localized: "Change server")) { [weak self] in self?.onAction(.change) }
        for button in [retry, change] { stack.addArrangedSubview(button) }
        render(form)
    }

    func render(_ form: SignInForm) {
        let announce = form.problem != nil && form != self.form
        self.form = form
        guard isViewLoaded else { return }
        retry.isHidden = !form.canRetry
        message.text = form.problem.map(Self.text)
        message.isHidden = message.text == nil
        if announce { UIAccessibility.post(notification: .announcement, argument: message.text) }
    }

    private static func text(_ problem: SignInProblem) -> String {
        switch problem {
        case .restoreFailed: String(localized: "Could not check your session. Your sign-in is still saved.")
        }
    }
}

/// A placeholder until the tabs and WebView arrive (P1-7): who is signed in, and the
/// two ways out.
final class SignedInViewController: UIViewController {
    private let username: String
    private let onAction: (SessionAction) -> Void

    init(username: String, onAction: @escaping (SessionAction) -> Void) {
        self.username = username
        self.onAction = onAction
        super.init(nibName: nil, bundle: nil)
    }

    required init?(coder: NSCoder) { fatalError("not used") }

    override func viewDidLoad() {
        super.viewDidLoad()
        let stack = installScrollingStack()
        // Isolated, so a name in another script keeps its own direction.
        let name = "\u{2068}\(username)\u{2069}"
        stack.addArrangedSubview(label(String(localized: "Signed in as \(name)"), style: .title2))
        stack.addArrangedSubview(actionButton(String(localized: "Sign out"), prominent: true) { [weak self] in
            self?.onAction(.signOut)
        })
        stack.addArrangedSubview(actionButton(String(localized: "Change server")) { [weak self] in
            self?.onAction(.change)
        })
        UIAccessibility.post(notification: .screenChanged, argument: stack.arrangedSubviews.first)
    }
}

extension UIViewController {
    func actionButton(_ title: String, prominent: Bool = false,
                      action: @escaping @MainActor @Sendable () -> Void) -> UIButton {
        var configuration: UIButton.Configuration = prominent ? .borderedProminent() : .bordered()
        configuration.title = title
        return UIButton(configuration: configuration, primaryAction: UIAction { _ in action() })
    }
}
