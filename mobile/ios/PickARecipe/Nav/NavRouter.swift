import Foundation

/// Where the page that proposed a visit is, as the shell sees it when the proposal arrives.
struct NavContext: Sendable, Equatable {
    var selectedTab: String
    /// The selected tab's stack, counting its root: a lone root screen is 1. A sheet's
    /// own content does not count.
    var stackDepth: Int
    /// The proposer is the open sheet's page.
    var isSheet = false
    /// The route of the screen the open sheet covers, when it has one.
    var sheetPresenterRoute: String?
    /// The proposer is the visible page: the selected tab's top screen, or the sheet.
    var proposerIsVisible = true
}

/// What the shell does with one proposal. Every route is under the mount: the shell
/// turns it into a bridge path with `mount.bridgePath(route:)`, or a URL with
/// `mount.url(route:)`, and never back into a route.
enum NavCommand: Sendable, Equatable {
    /// A new screen on the current tab, whatever the rule's `tab`, after any sheet is
    /// dismissed (Android parity).
    case push(route: String, rule: RouteRule)
    /// A pushed screen with the tab bar and nav bar hidden; the interactive pop stays.
    /// Any sheet is dismissed first.
    case pushFullscreen(route: String, rule: RouteRule)
    /// `navigate(replace)` on the proposer, with a cold load when it isn't confirmed.
    case navigateInPlace(route: String)
    /// Dismiss any sheet, select `tab`, pop it to its root, then `navigate(replace)` on
    /// the root. `route` is nil for a native root (More): the tab is only selected
    /// (#157: replace_root to More returned silently).
    case replaceRoot(tab: String, route: String?)
    /// Dismiss any open sheet, then present this one in the completion.
    case presentSheet(route: String, rule: RouteRule)
    /// The sheet goes and its WebView never navigates. The presenter navigates in place
    /// to `thenNavigatePresenter` when set, then gets `refresh` when `refreshPresenter`.
    case dismissSheet(thenNavigatePresenter: String?, refreshPresenter: Bool)
    /// `popViewController` on the current tab.
    case pop
    case openExternal(URL)
    /// The re-handoff path. Its `next` is the proposer's last content path (AGENTS.md),
    /// never `route`: `route` is the auth page itself (`/login`), kept for logging only.
    case nativeAuth(route: String)
    /// A deliberate no-op. The proposal still gets its reply.
    case drop
}

/// The whole `visitProposed` decision (plan section 5), so the shell only carries out
/// commands. The bridge path crosses into a route here, once (`mount.route(bridgePath:)`);
/// one outside the mount opens externally. The sheet check runs before any rule is
/// matched: #157 loaded the parent inside the sheet on a modal close.
enum NavRouter {
    static func decide(_ proposal: VisitProposal, in context: NavContext, config: PathConfig,
                       mount: ServerMount) -> NavCommand {
        // #157: a page the user can't see must not move the screen.
        guard context.proposerIsVisible else { return .drop }
        guard let route = mount.route(bridgePath: proposal.path) else { return outside(proposal.path, mount: mount) }

        let rule = config.rule(for: route)
        if context.isSheet, proposal.action != .advance {
            // The presenter navigates in place only to its own route or a push route: a
            // client-side visit never reaches `decidePolicyFor`, so any other rule goes
            // through the switch below, whose commands dismiss the sheet themselves.
            let samePlace = context.sheetPresenterRoute.map { ServerMount.sameVisit($0, route) } ?? false
            if samePlace || rule.presentation == .push {
                return .dismissSheet(thenNavigatePresenter: samePlace ? nil : route, refreshPresenter: true)
            }
        } else if proposal.action == .pop, context.stackDepth > 1 {
            return .pop
        }

        // From here `pop` has nothing below it, and shows the route as `replace` would.
        switch rule.presentation {
        case .push:
            return proposal.action == .advance ? .push(route: route, rule: rule) : .navigateInPlace(route: route)
        case .fullscreen:
            return .pushFullscreen(route: route, rule: rule)
        case .replaceRoot:
            let tab = rule.tab.flatMap { id in config.tabs.contains { $0.id == id } ? id : nil } ?? context.selectedTab
            let isNative = config.tabs.contains { $0.id == tab && $0.root == nil }
            return .replaceRoot(tab: tab, route: isNative ? nil : route)
        case .modal:
            return .presentSheet(route: route, rule: rule)
        case .external:
            return mount.url(route: route).map(NavCommand.openExternal) ?? .drop
        case .nativeAuth:
            return .nativeAuth(route: route)
        }
    }

    /// The same origin outside the mount, as Android opens it; nothing when the path
    /// can't be resolved (a backslash, a control character, a protocol-relative path).
    private static func outside(_ path: String, mount: ServerMount) -> NavCommand {
        guard let resolved = ServerMount.normalise(path), let url = URL(string: mount.origin + resolved) else {
            return .drop
        }
        return .openExternal(url)
    }
}
