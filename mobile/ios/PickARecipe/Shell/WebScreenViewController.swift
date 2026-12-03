import UIKit

/// One web screen (plan section 2, "Screens layer"). It holds only its `ScreenState`:
/// the page is ShellHost's, attached while the screen is on screen and detached when it
/// leaves, so a hidden screen's document reports `visibilityState === 'hidden'`.
/// ShellHost may trim a hidden screen's page and reloads it when the screen shows again.
final class WebScreenViewController: UIViewController {
    /// How long the spinner waits for `refreshDone`.
    var refreshTimeout: Duration = .seconds(10)
    private(set) var screen: ScreenState
    private(set) var isRefreshing = false
    private weak var host: ShellHost?
    private weak var attached: UIView?
    private weak var scroll: UIScrollView?
    private let refreshControl = UIRefreshControl()
    private var refreshTimer: Task<Void, Never>?

    init(screen: ScreenState, host: ShellHost) {
        self.screen = screen
        self.host = host
        super.init(nibName: nil, bundle: nil)
        hidesBottomBarWhenPushed = screen.fullscreen
        refreshControl.addTarget(self, action: #selector(pulled), for: .valueChanged)
        updateTitle()
    }

    required init?(coder: NSCoder) { fatalError("not used") }

    /// A `title_key` in the app's catalog (Localizable.xcstrings, English and Hebrew).
    static func localized(_ key: String) -> String {
        Bundle(for: WebScreenViewController.self).localizedString(forKey: key, value: nil, table: nil)
    }

    override func viewDidLoad() {
        super.viewDidLoad()
        view.backgroundColor = .systemBackground
    }

    override func viewWillAppear(_ animated: Bool) {
        super.viewWillAppear(animated)
        // Again on a cancelled swipe back, when `willShow` already showed the bar for the
        // screen below.
        (navigationController as? ShellNavigationController)?.applyBarVisibility(for: self, animated: animated)
        guard let page = host?.show(screen.id) else { return }
        attach(page)
    }

    override func viewDidDisappear(_ animated: Bool) {
        super.viewDidDisappear(animated)
        endRefreshing()
        scroll?.refreshControl = nil
        if let attached, attached.superview === view { attached.removeFromSuperview() }
        attached = nil
        scroll = nil
        // Really removed, not covered: the page goes with it.
        if isMovingFromParent { host?.screenRemoved(screen.id) }
    }

    /// ShellHost saw something about this screen's page.
    func apply(_ change: ScreenChange) {
        if let state = host?.screen(screen.id) { screen = state }
        switch change {
        case .title:
            updateTitle()
        case .rule:
            updateTitle()
            scroll?.refreshControl = screen.pullToRefresh ? refreshControl : nil
        case .refreshDone:
            endRefreshing()
        case .overlay:
            break
        }
    }

    /// What a pull does: `refresh` to the page, and the spinner until `refreshDone` or the timeout.
    func pullToRefresh() {
        isRefreshing = true
        host?.refresh(screen.id)
        refreshTimer?.cancel()
        let timeout = refreshTimeout
        refreshTimer = Task { [weak self] in
            try? await Task.sleep(for: timeout)
            guard !Task.isCancelled else { return }
            self?.endRefreshing()
        }
    }

    // MARK: Private

    /// Pinned to the view's edges, not the safe area: the scroll view keeps its automatic
    /// inset adjustment, so the page scrolls under the bars and its content respects them.
    private func attach(_ page: any ShellPage) {
        let content = page.contentView
        if content.superview !== view {
            content.removeFromSuperview()
            content.translatesAutoresizingMaskIntoConstraints = false
            view.addSubview(content)
            NSLayoutConstraint.activate([
                content.topAnchor.constraint(equalTo: view.topAnchor),
                content.bottomAnchor.constraint(equalTo: view.bottomAnchor),
                content.leadingAnchor.constraint(equalTo: view.leadingAnchor),
                content.trailingAnchor.constraint(equalTo: view.trailingAnchor),
            ])
        }
        attached = content
        scroll = page.scrollView
        page.scrollView.refreshControl = screen.pullToRefresh ? refreshControl : nil
        updateTitle()
    }

    /// The page's own title once one has arrived, else the rule's `title_key`.
    private func updateTitle() {
        if let title = host?.page(screen.id)?.title, !title.isEmpty {
            self.title = title
        } else {
            title = screen.titleKey.map(Self.localized)
        }
    }

    @objc private func pulled() {
        pullToRefresh()
    }

    private func endRefreshing() {
        refreshTimer?.cancel()
        refreshTimer = nil
        isRefreshing = false
        if refreshControl.isRefreshing { refreshControl.endRefreshing() }
    }
}
