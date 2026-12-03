import UIKit

/// One tab's stack (plan section 5, "Back and the interactive pop"). While the visible
/// page's overlay is open, the back button sends `app/back` instead of popping and the
/// edge swipe does not begin, so a cancelled swipe never sends anything. It is the
/// swipe's delegate itself, which also keeps the swipe on a fullscreen screen whose nav
/// bar is hidden.
final class ShellNavigationController: UINavigationController, UINavigationControllerDelegate,
    UIGestureRecognizerDelegate {
    let tab: String
    private weak var host: ShellHost?

    init(tab: String, root: UIViewController, host: ShellHost) {
        self.tab = tab
        self.host = host
        super.init(rootViewController: root)
    }

    required init?(coder: NSCoder) { fatalError("not used") }

    override func viewDidLoad() {
        super.viewDidLoad()
        delegate = self
        interactivePopGestureRecognizer?.delegate = self
    }

    func push(_ screen: ScreenState) {
        guard let host else { return }
        pushViewController(WebScreenViewController(screen: screen, host: host), animated: true)
    }

    private var visibleScreen: WebScreenViewController? { topViewController as? WebScreenViewController }

    // MARK: UINavigationBarDelegate

    /// The back button. With the overlay open the page takes it and nothing pops.
    @objc func navigationBar(_ navigationBar: UINavigationBar, shouldPop item: UINavigationItem) -> Bool {
        guard let top = visibleScreen, top.navigationItem === item, let host else { return true }
        return !host.back(top.screen.id)
    }

    // MARK: UIGestureRecognizerDelegate

    func gestureRecognizerShouldBegin(_ gestureRecognizer: UIGestureRecognizer) -> Bool {
        guard gestureRecognizer === interactivePopGestureRecognizer else { return true }
        guard viewControllers.count > 1 else { return false }
        guard let top = visibleScreen, let host else { return true }
        return !host.overlayOpen(top.screen.id)
    }

    // MARK: UINavigationControllerDelegate

    func navigationController(_ navigationController: UINavigationController, willShow viewController: UIViewController,
                              animated: Bool) {
        let fullscreen = (viewController as? WebScreenViewController)?.screen.fullscreen ?? false
        if isNavigationBarHidden != fullscreen { setNavigationBarHidden(fullscreen, animated: animated) }
    }

    /// Catches every way screens leave, the back button's long-press menu included,
    /// which removes the screens in between without their own `viewDidDisappear`.
    func navigationController(_ navigationController: UINavigationController, didShow viewController: UIViewController,
                              animated: Bool) {
        host?.stackChanged(tab: tab, to: viewControllers.compactMap { ($0 as? WebScreenViewController)?.screen.id })
    }
}
