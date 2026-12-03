import UIKit

/// Asks for the server address. Only a normalised address leaves this screen, and an
/// http one is warned about before Connect, never upgraded or refused. An address under
/// a sub-path is refused: the web app cannot be served from one yet.
final class ServerPickerViewController: UIViewController, UITextFieldDelegate {
    private let prefill: String?
    private let refusedSubPath: Bool
    private let onSubmit: (String) -> Void
    private let field = UITextField()
    private let message = UILabel()

    /// `refusedSubPath` opens with the sub-path error, for a saved address refused on start.
    init(prefill: String?, refusedSubPath: Bool = false, onSubmit: @escaping (String) -> Void) {
        self.prefill = prefill
        self.refusedSubPath = refusedSubPath
        self.onSubmit = onSubmit
        super.init(nibName: nil, bundle: nil)
    }

    required init?(coder: NSCoder) { fatalError("not used") }

    override func viewDidLoad() {
        super.viewDidLoad()
        let stack = installScrollingStack()
        stack.addArrangedSubview(label(String(localized: "Choose your server"), style: .title1))
        stack.addArrangedSubview(label(String(localized: "Server address"), style: .headline))

        field.text = prefill
        field.placeholder = "recipes.example.com"
        field.accessibilityLabel = String(localized: "Server address")
        field.font = .preferredFont(forTextStyle: .body)
        field.adjustsFontForContentSizeCategory = true
        field.borderStyle = .roundedRect
        field.keyboardType = .URL
        field.textContentType = .URL
        field.autocapitalizationType = .none
        field.autocorrectionType = .no
        field.spellCheckingType = .no
        field.returnKeyType = .go
        // Addresses read left to right in Hebrew too.
        field.semanticContentAttribute = .forceLeftToRight
        field.textAlignment = .left
        field.delegate = self
        field.addAction(UIAction { [weak self] _ in self?.showWarning() }, for: .editingChanged)
        stack.addArrangedSubview(field)

        message.font = .preferredFont(forTextStyle: .footnote)
        message.adjustsFontForContentSizeCategory = true
        message.numberOfLines = 0
        stack.addArrangedSubview(message)

        var connect = UIButton.Configuration.borderedProminent()
        connect.title = String(localized: "Connect")
        stack.addArrangedSubview(UIButton(configuration: connect, primaryAction: UIAction { [weak self] _ in
            self?.submit()
        }))
        if refusedSubPath { refuse(Self.subPathMessage) } else { showWarning() }
    }

    static var subPathMessage: String { String(localized: "Servers under a sub-path aren't supported yet.") }

    func textFieldShouldReturn(_ textField: UITextField) -> Bool {
        submit()
        return false
    }

    private func showWarning() {
        let insecure = ServerURL.normalise(field.text ?? "").map(ServerURL.isInsecure) ?? false
        setMessage(insecure ? String(localized: "HTTP is not encrypted. Anyone on the network may be able to read your traffic.") : nil,
             color: .secondaryLabel)
    }

    private func submit() {
        guard let address = ServerURL.normalise(field.text ?? "") else {
            refuse(String(localized: "Enter a valid HTTP or HTTPS server address."))
            return
        }
        guard !ServerURL.hasSubPath(address) else {
            refuse(Self.subPathMessage)
            return
        }
        field.resignFirstResponder()
        onSubmit(address)
    }

    private func refuse(_ text: String) {
        setMessage(text, color: .systemRed)
        UIAccessibility.post(notification: .announcement, argument: text)
    }

    private func setMessage(_ text: String?, color: UIColor) {
        message.text = text
        message.textColor = color
        message.isHidden = text == nil
    }
}
