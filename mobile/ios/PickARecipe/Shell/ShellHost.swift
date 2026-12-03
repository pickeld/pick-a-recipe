import Foundation
import UIKit
import WebKit
import os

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

/// `toast.show`. Slice 5 (ToastQueue in ToastWindow) implements it.
@MainActor
protocol ToastSink: AnyObject {
    func show(_ toast: Toast)
}

extension ToastSink {
    func show(_ toast: Toast) {}
}

/// The WebView session (AGENTS.md, "WebView session"). Slice 7 implements it with
/// WebSessionGate and AuthRecovery; `next` is always the screen's last content path.
@MainActor
protocol ShellSessionDelegate: AnyObject {
    /// A main-frame navigation inside the mount (`WebSessionGate.classify`).
    func shell(_ host: ShellHost, classify url: URL) async -> WebNavigationDecision
    /// A `native_auth` route was proposed.
    func shell(_ host: ShellHost, nativeAuthFor screen: UUID, next: String)
    func shell(_ host: ShellHost, authExpiredOn screen: UUID, next: String)
    /// A navigation to `/login` was cancelled.
    func shell(_ host: ShellHost, rehandoff screen: UUID, next: String)
    /// A navigation to `/logout` was cancelled.
    func shellSignOut(_ host: ShellHost)
    func shell(_ host: ShellHost, screen: UUID, responded url: URL?, ok: Bool)
    func shell(_ host: ShellHost, screen: UUID, finished url: URL?)
}

extension ShellSessionDelegate {
    func shell(_ host: ShellHost, classify url: URL) async -> WebNavigationDecision { .allow }
    func shell(_ host: ShellHost, nativeAuthFor screen: UUID, next: String) {}
    func shell(_ host: ShellHost, authExpiredOn screen: UUID, next: String) {}
    func shell(_ host: ShellHost, rehandoff screen: UUID, next: String) {}
    func shellSignOut(_ host: ShellHost) {}
    func shell(_ host: ShellHost, screen: UUID, responded url: URL?, ok: Bool) {}
    func shell(_ host: ShellHost, screen: UUID, finished url: URL?) {}
}

/// A tab root's first request. Slice 7 builds it from `WebSessionGate.firstLoad`; nil
/// leaves the root without a document.
typealias ShellFirstLoad = @MainActor (_ route: String) async -> URLRequest?

/// The `NavRouter` executor and every page's host (plan section 2, "Screens layer"). It
/// owns the pages and the selected tab; TabHostController shows what it decides. Every
/// bridge message gets its reply first, synchronously, before any side effect (#157).
@MainActor
final class ShellHost {
    private static let log = Logger(subsystem: "com.pickel.pickarecipe", category: "shell")
    /// The app events this build handles, as `component/event`.
    static let handled: Set<String> = [
        "app/visitProposed", "app/visitStarted", "app/visitRendered", "app/visitCompleted", "app/overlayState",
        "app/refreshDone", "app/auth.expired", "page/title", "toast/show",
    ]

    let config: PathConfig
    let mount: ServerMount
    weak var screens: (any ShellScreens)?
    weak var sheets: (any SheetPresenting)?
    weak var toasts: (any ToastSink)?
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

    convenience init(factory: WebViewFactory, config: PathConfig, firstLoad: ShellFirstLoad? = nil) {
        self.init(config: config, mount: factory.mount, firstLoad: firstLoad) { AppWebPage(factory: factory, host: $0) }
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

    /// The screen is appearing: its page, reloaded cold from its route if it was trimmed.
    /// Showing it may trim the least recently shown others.
    func show(_ id: UUID) -> (any ShellPage)? {
        guard let screen = registry.screen(id) else { return nil }
        if registry.page(id) == nil {
            let page = newPage(screen)
            if let url = mount.url(route: screen.route) { page.load(URLRequest(url: url)) }
            registry.attach(page, to: id)
        }
        let trimmed = registry.shown(id, protected: Set([visibleScreen].compactMap { $0 }))
        if !trimmed.isEmpty { Self.log.info("shell: trimmed \(trimmed.count) screen(s)") }
        return registry.page(id)
    }

    /// The screen left its stack (a pop, a swipe, the back menu). Releasing twice is harmless.
    func screenRemoved(_ id: UUID) {
        guard !roots.values.contains(id) else { return }
        for (tab, stack) in stacks where stack.contains(id) { stacks[tab] = stack.filter { $0 != id } }
        release(id)
    }

    /// The tab's stack now holds exactly `ids`; any other screen of the tab was removed.
    func stackChanged(tab: String, to ids: [UUID]) {
        let kept = Set(ids)
        stacks[tab]?.filter { !kept.contains($0) && $0 != roots[tab] }.forEach(screenRemoved)
    }

    func trimForMemoryWarning() {
        _ = registry.trimAll(protected: Set([visibleScreen].compactMap { $0 }))
    }

    func overlayOpen(_ id: UUID) -> Bool { registry.page(id)?.overlayOpen ?? false }

    /// A back while the page's overlay is open is the page's (`BackPolicy`): it gets
    /// `app/back` and nothing pops. True when sent.
    func back(_ id: UUID) -> Bool {
        guard let page = registry.page(id), page.overlayOpen else { return false }
        page.emitWhenReady("back", [:])
        return true
    }

    /// Pull-to-refresh; the page answers `refreshDone`.
    func refresh(_ id: UUID) {
        registry.page(id)?.emitWhenReady("refresh", [:])
    }

    /// Back in the foreground: every loaded page hears it once its document is ready.
    /// Slice 7 calls it from `sceneWillEnterForeground`.
    func appResumed() {
        registry.loadedPages.forEach { $0.emitWhenReady("appResumed", [:]) }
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
        case "app/visitStarted":
            guard let path = envelope.string("path"), let route = mount.route(bridgePath: path) else { return }
            let rule = config.rule(for: route)
            registry.update(id) {
                $0.titleKey = rule.titleKey
                $0.pullToRefresh = rule.pullToRefresh
            }
            page.pullToRefresh = rule.pullToRefresh
            screens?.screen(id, changed: .rule)
        case "app/visitRendered":
            if let route = page.committedRoute { registry.update(id) { $0.route = route } }
        case "page/title":
            screens?.screen(id, changed: .title)
        case "app/overlayState":
            screens?.screen(id, changed: .overlay)
        case "app/refreshDone":
            screens?.screen(id, changed: .refreshDone)
        case "toast/show":
            if let toast = Toast(data: envelope.data) { toasts?.show(toast) }
        case "app/auth.expired":
            session?.shell(self, authExpiredOn: id, next: contentPath(id))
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

    fileprivate func id(of page: any ShellPage) -> UUID? { registry.id { $0 === page } }
}

extension ShellHost: AppWebPageHost {
    func page(_ page: AppWebPage, received envelope: Envelope) {
        handle(envelope, from: page)
    }

    /// An `external` rule opens outside the app; anything else is the session's to judge.
    func page(_ page: AppWebPage, decide url: URL) async -> WebNavigationDecision {
        if let route = mount.route(of: url), config.rule(for: route).presentation == .external {
            openExternal(url)
            return .cancel
        }
        guard let session else { return .allow }
        return await session.shell(self, classify: url)
    }

    func page(_ page: AppWebPage, cancelledFor decision: WebNavigationDecision) {
        switch decision {
        case let .rehandoff(next):
            if let id = id(of: page) { session?.shell(self, rehandoff: id, next: next) }
        case .signOut:
            session?.shellSignOut(self)
        case .allow, .cancel:
            break
        }
    }

    func page(_ page: AppWebPage, openExternally url: URL) {
        openExternal(url)
    }

    func page(_ page: AppWebPage, responded url: URL?, ok: Bool) {
        if let id = id(of: page) { session?.shell(self, screen: id, responded: url, ok: ok) }
    }

    func page(_ page: AppWebPage, finished url: URL?) {
        if let id = id(of: page) { session?.shell(self, screen: id, finished: url) }
    }

    /// The native error view is P1-8's; until then the screen stays as it is.
    func pageNeedsErrorView(_ page: AppWebPage) {
        Self.log.error("shell: a page has nothing to reload")
    }
}
