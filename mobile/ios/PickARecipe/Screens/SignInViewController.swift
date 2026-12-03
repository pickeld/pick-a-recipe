import UIKit

/// What the sign-in and signed-in screens report. Which screen comes next is the
/// coordinator's decision.
enum SessionAction {
    case submit(username: String, password: String)
    case retry, openSetup, signOut, change, sso
}

/// The sign-in form. The fields carry `.username` and `.password`, so AutoFill offers
/// saved passwords, and iOS offers to save a new one when the fields leave the screen
/// after a submit, which happens only once `/me` has vouched for the pair. Rendered in
/// place, so typed text survives a failed attempt.
final class SignInViewController: UIViewController, UITextFieldDelegate {
    private let address: String
    private var form: SignInForm
    private let onAction: (SessionAction) -> Void
    private let username = UITextField()
    private let password = UITextField()
    private let message = UILabel()
    private let spinner = UIActivityIndicatorView(style: .medium)
    private var submit = UIButton()
    private var retry = UIButton()
    private var setup = UIButton()
    private var sso = UIButton()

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

        configure(username, String(localized: "Username"), content: .username, returnKey: .next)
        configure(password, String(localized: "Password"), content: .password, returnKey: .go)
        password.isSecureTextEntry = true
        stack.addArrangedSubview(username)
        stack.addArrangedSubview(password)

        message.font = .preferredFont(forTextStyle: .footnote)
        message.adjustsFontForContentSizeCategory = true
        message.numberOfLines = 0
        message.textColor = .systemRed
        stack.addArrangedSubview(message)
        stack.addArrangedSubview(spinner)

        submit = actionButton(String(localized: "Sign in"), prominent: true) { [weak self] in self?.submitForm() }
        retry = actionButton(String(localized: "Try again")) { [weak self] in self?.onAction(.retry) }
        setup = actionButton(String(localized: "Open setup in browser")) { [weak self] in self?.onAction(.openSetup) }
        sso = actionButton(Self.ssoTitle(form.providerName), prominent: !form.password) { [weak self] in
            self?.onAction(.sso)
        }
        let change = actionButton(String(localized: "Change server")) { [weak self] in self?.onAction(.change) }
        for button in [submit, sso, retry, setup, change] { stack.addArrangedSubview(button) }
        render(form)
    }

    func render(_ form: SignInForm) {
        let announce = form.problem != nil && form != self.form
        self.form = form
        guard isViewLoaded else { return }
        username.isHidden = !form.password
        password.isHidden = !form.password
        submit.isHidden = !form.password
        submit.isEnabled = !form.busy && !form.locked
        sso.isHidden = !form.sso
        sso.isEnabled = !form.busy
        sso.configuration?.title = Self.ssoTitle(form.providerName)
        if form.busy { spinner.startAnimating() } else { spinner.stopAnimating() }
        retry.isHidden = !form.canRetry
        setup.isHidden = form.problem != .setupRequired && form.problem != .setupOpenFailed
        message.text = Self.lines(form).joined(separator: "\n")
        message.isHidden = message.text?.isEmpty ?? true
        if announce { UIAccessibility.post(notification: .announcement, argument: message.text) }
    }

    func textFieldShouldReturn(_ textField: UITextField) -> Bool {
        if textField === username { password.becomeFirstResponder() } else { submitForm() }
        return false
    }

    /// The password exactly as typed: never trimmed.
    private func submitForm() {
        guard form.password, !form.busy, !form.locked else { return }
        onAction(.submit(username: username.text ?? "", password: password.text ?? ""))
    }

    private func configure(_ field: UITextField, _ name: String, content: UITextContentType, returnKey: UIReturnKeyType) {
        field.placeholder = name
        field.accessibilityLabel = name
        field.textContentType = content
        field.font = .preferredFont(forTextStyle: .body)
        field.adjustsFontForContentSizeCategory = true
        field.borderStyle = .roundedRect
        field.autocapitalizationType = .none
        field.autocorrectionType = .no
        field.spellCheckingType = .no
        field.returnKeyType = returnKey
        field.delegate = self
    }

    /// The provider's name is shown as text, isolated so its script keeps its direction.
    static func ssoTitle(_ providerName: String?) -> String {
        guard let providerName else { return String(localized: "Sign in with single sign-on") }
        let name = "\u{2068}\(providerName)\u{2069}"
        return String(localized: "Sign in with \(name)")
    }

    /// A 429's own text replaces the generic copy; nothing else from the server is shown.
    static func lines(_ form: SignInForm) -> [String] {
        guard let problem = form.problem else { return [] }
        if problem == .rateLimited {
            var lines = [form.serverText ?? String(localized: "Too many attempts. Try again later.")]
            if form.locked, let seconds = form.retryAfter {
                let wait = Duration.seconds(seconds).formatted(.units(allowed: [.hours, .minutes, .seconds], width: .wide))
                lines.append(String(localized: "You can try again in \(wait)."))
            }
            return lines
        }
        return [text(problem)]
    }

    private static func text(_ problem: SignInProblem) -> String {
        switch problem {
        case .restoreFailed: String(localized: "Could not check your session. Your sign-in is still saved.")
        case .invalidCredentials: String(localized: "Invalid username or password.")
        case .ssoOnly:
            String(localized: "This server uses single sign-on. Check the server’s sign-in options and try again.")
        case .setupRequired: String(localized: "This server has no account yet. Finish setup in a browser first.")
        case .setupOpenFailed: String(localized: "Could not open server setup in a browser.")
        case .rateLimited: String(localized: "Too many attempts. Try again later.")
        case .unavailable:
            String(localized: "Mobile sign-in is not configured on this server. Contact your server administrator.")
        case .failed: String(localized: "Sign-in failed. Please try again.")
        case .notAuthorized:
            String(localized: "Your account is not authorized to use Pick-a-Recipe. Contact your administrator.")
        case .providerUnreachable: String(localized: "Could not reach the identity provider. Please try again.")
        case .incomplete: String(localized: "Sign-in did not complete. Please start again.")
        case .cancelled: String(localized: "Browser sign-in was cancelled.")
        case .browserUnavailable: String(localized: "No compatible browser is available to complete sign-in.")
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
