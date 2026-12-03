import XCTest
@testable import PickARecipe

/// ShellHost on the golden configuration with fake pages (plan section 6, item 4).
final class ShellHostTests: XCTestCase {
    @MainActor
    private func root(_ host: ShellHost, _ tab: String) throws -> (UUID, FakePage) {
        let screen = try XCTUnwrap(host.rootScreen(of: tab))
        let page = try XCTUnwrap(host.page(screen.id) as? FakePage)
        return (screen.id, page)
    }

    @MainActor
    private func propose(_ path: String, _ action: String = "advance", from page: FakePage,
                         in host: ShellHost) throws {
        host.handle(try shellEnvelope("visitProposed", ["path": path, "action": action]), from: page)
    }

    @MainActor
    func testATabIsMadeAndLoadedOnlyWhenFirstAskedFor() async throws {
        let (host, screens, log) = try makeShell()
        XCTAssertTrue(log.pages.isEmpty)
        XCTAssertNil(host.rootScreen(of: "more"), "a native root has no page")
        let (id, page) = try root(host, "library")
        XCTAssertEqual(host.rootScreen(of: "library")?.id, id)
        XCTAssertEqual(log.pages.count, 1)
        await settle { !page.loads.isEmpty }
        XCTAssertEqual(page.loads, [shellServer + "/library"])
        XCTAssertEqual(log.firstLoads, ["/library"])
        XCTAssertEqual(host.screen(id)?.titleKey, "nav.library")
        XCTAssertTrue(host.screen(id)?.isRoot ?? false)
        XCTAssertTrue(screens.changes.isEmpty)
    }

    @MainActor
    func testReselectPopsToTheRootAndReleasesThePoppedPages() throws {
        let (host, screens, log) = try makeShell()
        let (rootID, rootPage) = try root(host, "extract")
        try propose("/jobs/1", from: rootPage, in: host)
        let job = try XCTUnwrap(host.visibleScreen)
        let jobPage = try XCTUnwrap(host.page(job) as? FakePage)
        try propose("/library/7", from: jobPage, in: host)
        let recipe = try XCTUnwrap(host.visibleScreen)
        XCTAssertEqual(host.stacks["extract"], [rootID, job, recipe], "a push lands on the current tab")
        XCTAssertEqual((host.page(recipe) as? FakePage)?.loads, [shellServer + "/library/7"])

        host.reselect(tab: "extract")
        XCTAssertEqual(host.stacks["extract"], [rootID])
        XCTAssertNil(host.screen(job))
        XCTAssertNil(host.page(recipe))
        XCTAssertNotNil(host.page(rootID))
        XCTAssertEqual(log.entries.last, "popToRoot extract")
        withExtendedLifetime(screens) {}
    }

    @MainActor
    func testReplaceRootOnARootWithoutADocumentLoadsCold() async throws {
        let (host, screens, log) = try makeShell()
        let (_, extract) = try root(host, "extract")
        let (libraryID, library) = try root(host, "library")
        try propose("/library?q=soup", from: extract, in: host)
        await settle { !library.loads.isEmpty }
        XCTAssertEqual(library.loads, [shellServer + "/library?q=soup"], "the pending route wins over the tab root")
        XCTAssertTrue(library.navigations.isEmpty)
        XCTAssertEqual(host.selectedTab, "library")
        XCTAssertEqual(host.screen(libraryID)?.route, "/library?q=soup")

        // With a document, the root navigates in place instead.
        library.committedRoute = "/library"
        try propose("/library?q=stew", from: library, in: host)
        XCTAssertEqual(library.navigations, ["/library?q=stew"])

        // A tab never shown starts from the proposed route.
        try propose("/planner?week=2", from: library, in: host)
        let planner = try XCTUnwrap(host.rootScreen(of: "planner"))
        XCTAssertEqual(planner.route, "/planner?week=2")
        await settle { log.firstLoads.contains("/planner?week=2") }
        XCTAssertFalse(log.firstLoads.contains("/planner"))
        XCTAssertTrue(log.entries.contains("select planner"))
        withExtendedLifetime(screens) {}
    }

    /// #157 with slice 7's shared mint: a replace_root while the root's first load is
    /// running must not cancel it, and the pending route still loads.
    @MainActor
    func testReplaceRootDuringARunningFirstLoadStillLoadsThePendingRoute() async throws {
        let (host, screens, log) = try makeShell()
        log.holdFirstLoads = true
        let (_, extract) = try root(host, "extract")
        let (libraryID, library) = try root(host, "library")
        await settle { log.firstLoads.count == 2 }
        XCTAssertEqual(Set(log.firstLoads), ["/", "/library"])
        try propose("/library?q=soup", from: extract, in: host)
        log.holdFirstLoads = false
        await settle { !library.loads.isEmpty }
        XCTAssertFalse(log.firstLoadCancelled, "the running first load was not cancelled")
        XCTAssertEqual(library.loads, [shellServer + "/library?q=soup"], "the stale request is dropped")
        XCTAssertEqual(log.firstLoads.filter { $0.hasPrefix("/library") }, ["/library", "/library?q=soup"])
        XCTAssertEqual(host.screen(libraryID)?.route, "/library?q=soup")
        withExtendedLifetime(screens) {}
    }

    @MainActor
    func testAMissedInPlaceNavigationLoadsTheRouteCold() async throws {
        let (host, screens, _) = try makeShell()
        host.didSelect(tab: "library")
        let (_, library) = try root(host, "library")
        await settle { !library.loads.isEmpty }
        library.committedRoute = "/library"
        try propose("/library?q=stew", from: library, in: host)
        XCTAssertEqual(library.navigations, ["/library?q=stew"])
        let missed = try XCTUnwrap(library.onMissed)
        missed()
        XCTAssertEqual(library.loads, [shellServer + "/library", shellServer + "/library?q=stew"])
        withExtendedLifetime(screens) {}
    }

    @MainActor
    func testMorePushesThroughOpenPathOntoItsOwnStack() throws {
        let (host, screens, log) = try makeShell()
        host.didSelect(tab: "more")
        XCTAssertNil(host.visibleScreen, "More is a native root")
        host.openPath("/settings")
        let settings = try XCTUnwrap(host.visibleScreen)
        XCTAssertEqual(host.stacks["more"], [settings])
        XCTAssertEqual((host.page(settings) as? FakePage)?.loads, [shellServer + "/settings"])
        XCTAssertEqual(log.entries.last, "push /settings on more")
        withExtendedLifetime(screens) {}
    }

    @MainActor
    func testANativeAuthRouteGoesToTheSessionWithTheContentPath() throws {
        let (host, screens, log) = try makeShell()
        let session = FakeSession()
        host.session = session
        let (id, extract) = try root(host, "extract")
        extract.committedRoute = "/jobs/3"
        log.entries = []
        try propose("/login", from: extract, in: host)
        XCTAssertEqual(log.entries, ["reply visitProposed"], "nothing is pushed or loaded")
        XCTAssertEqual(session.nativeAuth.map { $0.0 }, [id])
        XCTAssertEqual(session.nativeAuth.map { $0.1 }, ["/jobs/3"])
        withExtendedLifetime(screens) {}
    }

    @MainActor
    func testRetentionTrimsTheLeastRecentlyShownScreenNeverARoot() throws {
        let (host, screens, log) = try makeShell(cap: 2)
        let (rootID, rootPage) = try root(host, "extract")
        _ = host.show(rootID)
        try propose("/jobs/1", from: rootPage, in: host)
        let first = try XCTUnwrap(host.visibleScreen)
        _ = host.show(first)
        try propose("/jobs/2", from: try XCTUnwrap(host.page(first) as? FakePage), in: host)
        let second = try XCTUnwrap(host.visibleScreen)
        _ = host.show(second)

        XCTAssertNil(host.page(first), "the oldest pushed screen goes")
        XCTAssertNotNil(host.page(rootID), "a root never goes")
        XCTAssertNotNil(host.page(second), "the visible screen never goes")
        XCTAssertEqual(host.screen(first)?.route, "/jobs/1", "a trimmed screen keeps its route")

        let reloaded = try XCTUnwrap(host.show(first) as? FakePage)
        XCTAssertEqual(reloaded.loads, [shellServer + "/jobs/1"], "and reloads it cold")
        withExtendedLifetime(screens) {}
    }

    @MainActor
    func testAppResumedReachesEveryLoadedPage() throws {
        let (host, screens, log) = try makeShell()
        let (_, extract) = try root(host, "extract")
        _ = try root(host, "shopping")
        try propose("/jobs/1", from: extract, in: host)
        host.appResumed()
        XCTAssertEqual(log.pages.count, 3)
        XCTAssertEqual(log.pages.map(\.emitted), [["appResumed"], ["appResumed"], ["appResumed"]])
        withExtendedLifetime(screens) {}
    }

    /// #157: the reply goes out before anything the proposal causes.
    @MainActor
    func testVisitProposedRepliesBeforeTheCommandRuns() throws {
        let (host, screens, log) = try makeShell()
        let (_, extract) = try root(host, "extract")
        log.entries = []
        try propose("/jobs/1", from: extract, in: host)
        XCTAssertEqual(log.entries, ["reply visitProposed", "load /jobs/1", "push /jobs/1 on extract"])
        XCTAssertNil(extract.lastReplyError)
        withExtendedLifetime(screens) {}
    }

    @MainActor
    func testAHiddenProposerIsRepliedToAndMovesNothing() throws {
        let (host, screens, log) = try makeShell()
        _ = try root(host, "extract")
        let (_, shopping) = try root(host, "shopping")
        log.entries = []
        try propose("/jobs/1", from: shopping, in: host)
        XCTAssertEqual(log.entries, ["reply visitProposed"])
        withExtendedLifetime(screens) {}
    }

    @MainActor
    func testUnknownEventsGetUnsupported() throws {
        let (host, screens, log) = try makeShell()
        let (_, page) = try root(host, "extract")
        log.entries = []
        host.handle(try shellEnvelope("teleport"), from: page)
        XCTAssertEqual(page.lastReplyError, "unsupported")
        host.handle(try shellEnvelope("write", ["text": "x"], component: "clipboard"), from: page)
        XCTAssertEqual(page.lastReplyError, "unsupported")
        XCTAssertEqual(page.replies.last?["component"] as? String, "clipboard")
        host.handle(try shellEnvelope("title", ["title": "Soup"], component: "page"), from: page)
        XCTAssertNil(page.lastReplyError)
        XCTAssertEqual(log.entries, ["reply teleport", "reply write", "reply title"])
        XCTAssertEqual(screens.changes.map { $0.1 }, [.title])
    }

    @MainActor
    func testAVisitReadsItsRuleAgainAndARenderKeepsTheRoute() throws {
        let (host, screens, log) = try makeShell()
        let (id, page) = try root(host, "extract")
        host.handle(try shellEnvelope("visitStarted", ["path": "/jobs/9"]), from: page)
        XCTAssertEqual(host.screen(id)?.titleKey, "nav.jobProgress")
        XCTAssertEqual(screens.changes.map { $0.1 }, [.rule])
        page.committedRoute = "/jobs/9"
        host.handle(try shellEnvelope("visitRendered", ["path": "/jobs/9"]), from: page)
        XCTAssertEqual(host.screen(id)?.route, "/jobs/9")
    }

    @MainActor
    func testAnExternalRouteOpensOutsideTheApp() throws {
        let (host, screens, log) = try makeShell()
        let (_, page) = try root(host, "extract")
        try propose("/setup", from: page, in: host)
        XCTAssertEqual(log.opened.map(\.absoluteString), [shellServer + "/setup"])
        withExtendedLifetime(screens) {}
    }

    /// Every `title_key` the golden configuration names, and every tab title, has English
    /// and Hebrew in the catalog (ADR gap 5).
    func testEveryTitleKeyResolvesInEnglishAndHebrew() throws {
        let configURL = try XCTUnwrap(Bundle(for: ShellLog.self).url(forResource: "path-config", withExtension: "json"))
        let config = try XCTUnwrap(JSONSerialization.jsonObject(with: Data(contentsOf: configURL)) as? [String: Any])
        let rules = try XCTUnwrap(config["rules"] as? [[String: Any]])
        let keys = Set(rules.compactMap { ($0["properties"] as? [String: Any])?["title_key"] as? String })
        XCTAssertGreaterThanOrEqual(keys.count, 13)

        let catalogURL = URL(fileURLWithPath: #filePath).deletingLastPathComponent().deletingLastPathComponent()
            .appendingPathComponent("PickARecipe/Resources/Localizable.xcstrings")
        let catalog = try XCTUnwrap(JSONSerialization.jsonObject(with: Data(contentsOf: catalogURL)) as? [String: Any])
        let strings = try XCTUnwrap(catalog["strings"] as? [String: Any])
        for key in keys.union(["nav.extraction", "nav.library", "nav.planner", "nav.shopping", "nav.more"]) {
            let localizations = (strings[key] as? [String: Any])?["localizations"] as? [String: Any]
            for language in ["en", "he"] {
                let unit = (localizations?[language] as? [String: Any])?["stringUnit"] as? [String: Any]
                let value = unit?["value"] as? String ?? ""
                XCTAssertFalse(value.isEmpty, "\(key) has no \(language)")
                XCTAssertNotEqual(value, key, "\(key) in \(language) is the key itself")
            }
        }
    }
}
