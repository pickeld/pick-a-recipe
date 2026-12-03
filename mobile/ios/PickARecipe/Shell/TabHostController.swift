import UIKit

/// The shell's tab bar (plan section 2, "Screens layer"): the path configuration's tabs in
/// order, each a `UITab` whose `ShellNavigationController` is built on first selection.
/// It shows what ShellHost decides and reports what the user does; the host owns the
/// pages and the selected tab.
final class TabHostController: UITabBarController, UITabBarControllerDelegate, ShellScreens {
    struct TabItem: Sendable {
        let titleKey: String
        let symbol: String
    }

    /// The five known tab ids (`PathConfig.knownTabs`), titled as on Android.
    static let items: [String: TabItem] = [
        "extract": TabItem(titleKey: "nav.extraction", symbol: "wand.and.stars"),
        "library": TabItem(titleKey: "nav.library", symbol: "books.vertical"),
        "planner": TabItem(titleKey: "nav.planner", symbol: "calendar"),
        "shopping": TabItem(titleKey: "nav.shopping", symbol: "cart"),
        "more": TabItem(titleKey: "nav.more", symbol: "ellipsis.circle"),
    ]

    let host: ShellHost
    private var navigators: [String: ShellNavigationController] = [:]
    private var tabsByID: [String: UITab] = [:]

    init(host: ShellHost) {
        self.host = host
        super.init(nibName: nil, bundle: nil)
        host.screens = self
        delegate = self
        let made = host.config.tabs.map(makeTab)
        made.forEach { tabsByID[$0.identifier] = $0 }
        tabs = made
    }

    required init?(coder: NSCoder) { fatalError("not used") }

    override func didReceiveMemoryWarning() {
        super.didReceiveMemoryWarning()
        host.trimForMemoryWarning()
    }

    /// The tab's stack, built the first time it is asked for: a web root, or for the
    /// native root (More) a placeholder that slice 6 replaces.
    func navigator(for tab: String) -> ShellNavigationController {
        if let built = navigators[tab] { return built }
        let root: UIViewController
        if let screen = host.rootScreen(of: tab) {
            root = WebScreenViewController(screen: screen, host: host)
        } else {
            root = UIViewController()
            root.title = Self.items[tab].map { WebScreenViewController.localized($0.titleKey) }
        }
        let navigator = ShellNavigationController(tab: tab, root: root, host: host)
        navigators[tab] = navigator
        return navigator
    }

    /// Built only so far, for the tests.
    var builtTabs: Set<String> { Set(navigators.keys) }

    // MARK: UITabBarControllerDelegate

    /// Tapping the selected tab again pops it to its root through the host, which
    /// releases the popped pages; UIKit's own pop-to-root would not.
    func tabBarController(_ tabBarController: UITabBarController, shouldSelectTab tab: UITab) -> Bool {
        guard tab === selectedTab else { return true }
        host.reselect(tab: tab.identifier)
        return false
    }

    func tabBarController(_ tabBarController: UITabBarController, didSelectTab selectedTab: UITab,
                          previousTab: UITab?) {
        host.didSelect(tab: selectedTab.identifier)
    }

    // MARK: ShellScreens

    func select(tab: String) {
        guard let target = tabsByID[tab], target !== selectedTab else { return }
        selectedTab = target
    }

    func push(_ screen: ScreenState, onTab tab: String) {
        navigators[tab]?.push(screen)
    }

    func pop(onTab tab: String) {
        navigators[tab]?.popViewController(animated: true)
    }

    func popToRoot(onTab tab: String) {
        navigators[tab]?.popToRootViewController(animated: true)
    }

    func screen(_ id: UUID, changed change: ScreenChange) {
        for navigator in navigators.values {
            for case let screen as WebScreenViewController in navigator.viewControllers where screen.screen.id == id {
                screen.apply(change)
            }
        }
    }

    // MARK: Private

    private func makeTab(_ spec: TabSpec) -> UITab {
        let item = Self.items[spec.id]
        let title = item.map { WebScreenViewController.localized($0.titleKey) } ?? spec.id
        let id = spec.id
        let image = item.flatMap { UIImage(systemName: $0.symbol) }
        return UITab(title: title, image: image, identifier: id) { [weak self] _ in
            guard let self else { return UIViewController() }
            return self.navigator(for: id)
        }
    }
}
