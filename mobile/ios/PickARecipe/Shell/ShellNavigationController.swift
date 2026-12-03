import UIKit

/// One tab's stack (plan section 5, "Back and the interactive pop"). While the visible
/// page's overlay is open, the back button sends `app/back` instead of popping and neither
/// the edge swipe nor, on iOS 26, the content swipe begins, so a cancelled swipe never
/// sends anything. It is both swipes' delegate itself, which also keeps them on a
/// fullscreen screen whose nav bar is hidden.
final class ShellNavigationController: UINavigationController, UINavigationControllerDelegate,
    UIGestureRecognizerDelegate {
    /// Not `tab`: iOS 18's `UIViewController.tab` is the `UITab` that holds a controller.
    let tabID: String
    private weak var host: ShellHost?

    init(tab: String, root: UIViewController, host: ShellHost) {
        self.tabID = tab
        self.host = host
        super.init(rootViewController: root)
    }

    required init?(coder: NSCoder) { fatalError("not used") }

    override func viewDidLoad() {
        super.viewDidLoad()
        delegate = self
        interactivePopGestureRecognizer?.delegate = self
        if #available(iOS 26.0, *) { interactiveContentPopGestureRecognizer?.delegate = self }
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
        guard isPop(gestureRecognizer) else { return true }
        guard viewControllers.count > 1 else { return false }
        guard let top = visibleScreen, let host else { return true }
        return !host.overlayOpen(top.screen.id)
    }

    /// The edge swipe, or iOS 26's full-width content swipe.
    private func isPop(_ recognizer: UIGestureRecognizer) -> Bool {
        if recognizer === interactivePopGestureRecognizer { return true }
        if #available(iOS 26.0, *) { return recognizer === interactiveContentPopGestureRecognizer }
        return false
    }

    /// Shows or hides the nav bar for `viewController`. WebScreenViewController also calls
    /// it from `viewWillAppear`, which runs again when a swipe back is cancelled.
    func applyBarVisibility(for viewController: UIViewController, animated: Bool) {
        let fullscreen = (viewController as? WebScreenViewController)?.screen.fullscreen ?? false
        if isNavigationBarHidden != fullscreen { setNavigationBarHidden(fullscreen, animated: animated) }
    }

    // MARK: UINavigationControllerDelegate

    func navigationController(_ navigationController: UINavigationController, willShow viewController: UIViewController,
                              animated: Bool) {
        applyBarVisibility(for: viewController, animated: animated)
    }

    /// Catches every way screens leave, the back button's long-press menu included,
    /// which removes the screens in between without their own `viewDidDisappear`.
    func navigationController(_ navigationController: UINavigationController, didShow viewController: UIViewController,
                              animated: Bool) {
        host?.stackChanged(tab: tabID, to: viewControllers.compactMap { ($0 as? WebScreenViewController)?.screen.id })
    }
}
