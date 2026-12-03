import Foundation
import UIKit
import WebKit

/// What the shell needs of a page. `AppWebPage` is the only real one; tests use fakes, so
/// the shell's logic runs without WebKit.
@MainActor
protocol ShellPage: AnyObject {
    var overlayOpen: Bool { get }
    var title: String? { get }
    var committedRoute: String? { get }
    var pullToRefresh: Bool { get set }
    /// The view a screen attaches, and the scroll view that carries its refresh control.
    var contentView: UIView { get }
    var scrollView: UIScrollView { get }
    func load(_ request: URLRequest)
    func reply(_ reply: [String: Any])
    func emitWhenReady(_ name: String, _ data: [String: Any])
    func navigate(bridgePath: String, replace: Bool, onMissed: @escaping @MainActor () -> Void)
}

extension AppWebPage: ShellPage {
    var contentView: UIView { webView }
    var scrollView: UIScrollView { webView.scrollView }
}

/// What a screen shows changed; the screen reads the host again.
enum ScreenChange: Sendable, Equatable {
    case title
    /// `titleKey` or `pullToRefresh`, from a new visit's rule.
    case rule
    case overlay
    case refreshDone
}

/// The tab controller's half: it carries out what the host decided (TabHostController).
@MainActor
protocol ShellScreens: AnyObject {
    func select(tab: String)
    func push(_ screen: ScreenState, onTab tab: String)
    func pop(onTab tab: String)
    func popToRoot(onTab tab: String)
    func screen(_ id: UUID, changed change: ScreenChange)
}

/// Sheets. Slice 5 (WebSheetController) implements it; until then a modal route shows nothing.
@MainActor
protocol SheetPresenting: AnyObject {
    func presentSheet(route: String, rule: RouteRule)
    func dismissSheet(thenNavigatePresenter route: String?, refreshPresenter: Bool)
    /// Dismisses an open sheet without touching its presenter, before a push or a new root.
    func closeSheet()
}

extension SheetPresenting {
    func presentSheet(route: String, rule: RouteRule) {}
    func dismissSheet(thenNavigatePresenter route: String?, refreshPresenter: Bool) {}
    func closeSheet() {}
}

/// The WebView session (AGENTS.md, "WebView session"). Slice 7 implements it with
/// WebSessionGate and AuthRecovery; `next` is always the screen's last content path.
@MainActor
protocol ShellSessionDelegate: AnyObject {
    /// A `native_auth` route was proposed.
    func shell(_ host: ShellHost, nativeAuthFor screen: UUID, next: String)
}

extension ShellSessionDelegate {
    func shell(_ host: ShellHost, nativeAuthFor screen: UUID, next: String) {}
}

/// A tab root's first request. Slice 7 builds it from `WebSessionGate.firstLoad`; nil
/// leaves the root without a document.
typealias ShellFirstLoad = @MainActor (_ route: String) async -> URLRequest?

/// The `NavRouter` executor and every page's host (plan section 2, "Screens layer"). It
/// owns the pages and the selected tab; TabHostController shows what it decides. Every
/// bridge message gets its reply first, synchronously, before any side effect (#157).
@MainActor
final class ShellHost {
    /// The app events this build handles, as `component/event`.
    static let handled: Set<String> = [
        "app/visitProposed",
    ]

    let config: PathConfig
    let mount: ServerMount
    weak var screens: (any ShellScreens)?
    weak var sheets: (any SheetPresenting)?
    weak var session: (any ShellSessionDelegate)?
    private(set) var selectedTab: String
    private(set) var registry: PageRegistry<any ShellPage>
    /// Each tab's screens, bottom first: a web tab's root, then what was pushed on it.
    private(set) var stacks: [String: [UUID]] = [:]
    private var roots: [String: UUID] = [:]
    private var firstLoads: [UUID: Task<Void, Never>] = [:]
    private let firstLoad: ShellFirstLoad
    private let openExternal: @MainActor (URL) -> Void
    private let makePage: @MainActor (ShellHost) -> any ShellPage

    /// `firstLoad` defaults to a plain request: it never carries `X-PAR-Handoff`. `cap`
    /// is `Retention`'s.
    init(config: PathConfig, mount: ServerMount, cap: Int = 8, firstLoad: ShellFirstLoad? = nil,
         openExternal: (@MainActor (URL) -> Void)? = nil,
         makePage: @escaping @MainActor (ShellHost) -> any ShellPage) {
        self.config = config
        self.mount = mount
        selectedTab = config.tabs.first?.id ?? ""
        registry = PageRegistry(cap: cap)
        if let firstLoad {
            self.firstLoad = firstLoad
        } else {
            self.firstLoad = { route in mount.url(route: route).map { URLRequest(url: $0) } }
        }
        if let openExternal {
            self.openExternal = openExternal
        } else {
            self.openExternal = { UIApplication.shared.open($0, options: [:], completionHandler: nil) }
        }
        self.makePage = makePage
    }

    /// The selected tab's top screen; nil on a native root.
    var visibleScreen: UUID? { stacks[selectedTab]?.last }

    func screen(_ id: UUID) -> ScreenState? { registry.screen(id) }

    func page(_ id: UUID) -> (any ShellPage)? { registry.page(id) }

    // MARK: Tabs and screens (TabHostController, WebScreenViewController)

    /// A web tab's root, made and first loaded on the first call: tabs are lazy. Nil for
    /// a native root (More) or an unknown tab.
    func rootScreen(of tab: String) -> ScreenState? {
        if let id = roots[tab] { return registry.screen(id) }
        guard let route = config.root(of: tab) else { return nil }
        return makeRoot(tab, route: route)
    }

    /// The user picked a tab.
    func didSelect(tab: String) {
        selectedTab = tab
    }

    /// The selected tab was tapped again: back to its root, and the popped pages go.
    func reselect(tab: String) {
        popToRoot(tab)
    }

    /// A route the More tab opens, decided as the visible screen's own proposal.
    func openPath(_ route: String) {
        let proposal = VisitProposal(path: mount.bridgePath(route: route), action: .advance)
        run(NavRouter.decide(proposal, in: context(proposerIsVisible: true), config: config, mount: mount),
            from: visibleScreen)
    }

    // MARK: Bridge

    /// Replies first, then acts. A page the shell no longer holds still gets its reply.
    func handle(_ envelope: Envelope, from page: any ShellPage) {
        let key = envelope.component + "/" + envelope.event
        let known = Self.handled.contains(key)
        page.reply(BridgeCodec.rootReply(envelope, handled: known, v: AppBridge.levels.upperBound))
        guard known, let id = registry.id(where: { $0 === page }) else { return }
        switch key {
        case "app/visitProposed":
            guard let proposal = VisitProposal(data: envelope.data) else { return }
            let place = context(proposerIsVisible: id == visibleScreen)
            run(NavRouter.decide(proposal, in: place, config: config, mount: mount), from: id)
        default:
            break
        }
    }

    // MARK: Commands

    private func run(_ command: NavCommand, from proposer: UUID?) {
        switch command {
        case let .push(route, rule):
            push(route, rule: rule, fullscreen: false)
        case let .pushFullscreen(route, rule):
            push(route, rule: rule, fullscreen: true)
        case let .navigateInPlace(route):
            if let proposer { navigateInPlace(proposer, to: route) }
        case let .replaceRoot(tab, route):
            replaceRoot(tab, route: route)
        case let .presentSheet(route, rule):
            sheets?.presentSheet(route: route, rule: rule)
        case let .dismissSheet(route, refresh):
            sheets?.dismissSheet(thenNavigatePresenter: route, refreshPresenter: refresh)
        case .pop:
            popTop(selectedTab)
        case let .openExternal(url):
            openExternal(url)
        case .nativeAuth:
            if let proposer { session?.shell(self, nativeAuthFor: proposer, next: contentPath(proposer)) }
        case .drop:
            break
        }
    }

    private func push(_ route: String, rule: RouteRule, fullscreen: Bool) {
        guard let url = mount.url(route: route) else { return }
        sheets?.closeSheet()
        let screen = ScreenState(route: route, rule: rule, isRoot: false, fullscreen: fullscreen)
        let page = newPage(screen)
        page.load(URLRequest(url: url))
        registry.register(screen, page: page)
        stacks[selectedTab, default: []].append(screen.id)
        screens?.push(screen, onTab: selectedTab)
    }

    /// `navigate(replace)`, else a cold load of the route.
    private func navigateInPlace(_ id: UUID, to route: String) {
        guard let page = registry.page(id) else { return }
        registry.update(id) { $0.route = route }
        page.navigate(bridgePath: mount.bridgePath(route: route), replace: true) { [weak self, weak page] in
            guard let self, let page, let url = self.mount.url(route: route) else { return }
            page.load(URLRequest(url: url))
        }
    }

    /// #157: a root with no document yet takes the route as its (new) first load, so the
    /// target is never dropped; replace_root to More only selects it.
    private func replaceRoot(_ tab: String, route: String?) {
        sheets?.closeSheet()
        let existing = roots[tab]
        if existing == nil, let route, config.root(of: tab) != nil { _ = makeRoot(tab, route: route) }
        selectedTab = tab
        screens?.select(tab: tab)
        popToRoot(tab)
        guard let route, let id = existing, let page = registry.page(id) else { return }
        guard page.committedRoute != nil else {
            registry.update(id) { $0.route = route }
            return loadFirst(id)
        }
        navigateInPlace(id, to: route)
    }

    private func popTop(_ tab: String) {
        guard let top = stacks[tab]?.last, top != roots[tab] else { return }
        stacks[tab]?.removeLast()
        release(top)
        screens?.pop(onTab: tab)
    }

    private func popToRoot(_ tab: String) {
        guard let stack = stacks[tab] else { return }
        let keep = roots[tab] == nil ? 0 : 1
        guard stack.count > keep else { return }
        stack.dropFirst(keep).forEach(release)
        stacks[tab] = Array(stack.prefix(keep))
        screens?.popToRoot(onTab: tab)
    }

    // MARK: Private

    private func makeRoot(_ tab: String, route: String) -> ScreenState {
        let screen = ScreenState(route: route, rule: config.rule(for: route), isRoot: true)
        registry.register(screen, page: newPage(screen))
        roots[tab] = screen.id
        stacks[tab, default: []].insert(screen.id, at: 0)
        loadFirst(screen.id)
        return screen
    }

    /// The screen's route as it is when the load runs, so the latest route wins; a
    /// released screen's never loads. A first load already running is never cancelled for
    /// a new route: that would cancel slice 7's shared mint and fail the joiner carrying the
    /// route (#157). It finishes, and when the route changed meanwhile its request is
    /// dropped and a first load of the newer route follows.
    private func loadFirst(_ id: UUID) {
        guard firstLoads[id] == nil else { return }
        firstLoads[id] = Task { [weak self] in
            guard let self, !Task.isCancelled, var route = self.registry.screen(id)?.route else { return }
            while true {
                let request = await self.firstLoad(route)
                guard !Task.isCancelled else { return }
                guard let latest = self.registry.screen(id)?.route else { break }
                if latest != route {
                    route = latest
                    continue
                }
                if let request, let page = self.registry.page(id) { page.load(request) }
                break
            }
            self.firstLoads[id] = nil
        }
    }

    private func newPage(_ screen: ScreenState) -> any ShellPage {
        let page = makePage(self)
        page.pullToRefresh = screen.pullToRefresh
        return page
    }

    private func release(_ id: UUID) {
        firstLoads.removeValue(forKey: id)?.cancel()
        registry.release(id)
    }

    private func context(proposerIsVisible: Bool) -> NavContext {
        let native = config.root(of: selectedTab) == nil ? 1 : 0
        return NavContext(selectedTab: selectedTab, stackDepth: (stacks[selectedTab]?.count ?? 0) + native,
                          proposerIsVisible: proposerIsVisible)
    }

    /// Where a new code lands the screen (AGENTS.md: the last content path).
    private func contentPath(_ id: UUID) -> String {
        registry.page(id)?.committedRoute ?? registry.screen(id)?.route ?? "/"
    }
}
