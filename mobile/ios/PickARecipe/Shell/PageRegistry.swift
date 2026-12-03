import Foundation

/// One screen of the shell, as it outlives its page: a trimmed screen keeps this and
/// reloads `route` cold when it is shown again.
struct ScreenState: Sendable, Equatable {
    let id: UUID
    /// The route on screen: the first one, then each rendered visit's.
    var route: String
    var titleKey: String?
    let isRoot: Bool
    /// Pushed with the tab bar and nav bar hidden.
    let fullscreen: Bool
    /// The rule's `pull_to_refresh_enabled`, read again on each `visitStarted`.
    var pullToRefresh: Bool

    init(id: UUID = UUID(), route: String, rule: RouteRule, isRoot: Bool, fullscreen: Bool = false) {
        self.id = id
        self.route = route
        titleKey = rule.titleKey
        self.isRoot = isRoot
        self.fullscreen = fullscreen
        pullToRefresh = rule.pullToRefresh
    }
}

/// Screen id to page, with `Retention`'s least-recently-shown trimming (plan section 2,
/// "Screens layer"). A trimmed screen loses its page and keeps its `ScreenState`; a
/// released one loses both. Tab roots and protected screens are never trimmed.
/// Generic over the page, so it is tested without WebKit.
struct PageRegistry<Page> {
    private(set) var screens: [UUID: ScreenState] = [:]
    private var pages: [UUID: Page] = [:]
    private var retention: Retention<UUID>

    init(cap: Int = 8) {
        retention = Retention(cap: cap)
    }

    /// Every loaded page, in no particular order.
    var loadedPages: [Page] { Array(pages.values) }

    func screen(_ id: UUID) -> ScreenState? { screens[id] }

    /// Nil when the screen was trimmed or released.
    func page(_ id: UUID) -> Page? { pages[id] }

    func id(where matches: (Page) -> Bool) -> UUID? {
        pages.first { matches($0.value) }?.key
    }

    /// A new screen with its loaded page, now the most recently shown.
    mutating func register(_ screen: ScreenState, page: Page) {
        screens[screen.id] = screen
        pages[screen.id] = page
        retention.touch(screen.id, isRoot: screen.isRoot)
    }

    /// A new page for a trimmed screen; `shown` then makes it the most recent.
    mutating func attach(_ page: Page, to id: UUID) {
        guard screens[id] != nil else { return }
        pages[id] = page
    }

    mutating func update(_ id: UUID, _ change: (inout ScreenState) -> Void) {
        guard var screen = screens[id] else { return }
        change(&screen)
        screens[id] = screen
    }

    /// `id` is on screen: it becomes the most recent, and the oldest pages past the cap
    /// are dropped. Returns the trimmed screens; `id` and `protected` are never among them.
    mutating func shown(_ id: UUID, protected: Set<UUID> = []) -> [UUID] {
        guard let screen = screens[id] else { return [] }
        retention.touch(id, isRoot: screen.isRoot)
        return drop(retention.trimCandidates(protected: protected.union([id])))
    }

    /// A memory warning: every page that may go, goes.
    mutating func trimAll(protected: Set<UUID>) -> [UUID] {
        drop(retention.trimAll(protected: protected))
    }

    /// The screen is gone for good. Returns its page, if it still had one.
    @discardableResult
    mutating func release(_ id: UUID) -> Page? {
        screens[id] = nil
        retention.remove(id)
        return pages.removeValue(forKey: id)
    }

    private mutating func drop(_ ids: [UUID]) -> [UUID] {
        for id in ids { pages[id] = nil }
        return ids
    }
}
