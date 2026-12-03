import XCTest
@testable import PickARecipe

private final class Page {
    let name: String
    init(_ name: String) { self.name = name }
}

final class PageRegistryTests: XCTestCase {
    private func screen(_ route: String, root: Bool = false) -> ScreenState {
        ScreenState(route: route, rule: RouteRule(titleKey: "nav.library", pullToRefresh: true), isRoot: root)
    }

    func testTrimsTheLeastRecentlyShownScreenAndNeverARootOrTheVisibleOne() {
        var registry = PageRegistry<Page>(cap: 2)
        let root = screen("/library", root: true)
        let a = screen("/library/1")
        let b = screen("/library/2")
        let c = screen("/library/3")
        registry.register(root, page: Page("root"))
        registry.register(a, page: Page("a"))
        XCTAssertEqual(registry.shown(a.id), [])
        registry.register(b, page: Page("b"))
        XCTAssertEqual(registry.shown(b.id, protected: [a.id]), [], "nothing else may go")
        registry.register(c, page: Page("c"))
        XCTAssertEqual(registry.shown(c.id, protected: [b.id]), [a.id])
        XCTAssertNil(registry.page(a.id))
        XCTAssertEqual(registry.page(root.id)?.name, "root")
        XCTAssertEqual(registry.loadedPages.count, 3, "the root counts but never goes")
    }

    func testATrimmedScreenKeepsItsStateAndTakesANewPage() {
        var registry = PageRegistry<Page>(cap: 1)
        let a = screen("/library/1")
        let b = screen("/library/2")
        registry.register(a, page: Page("a"))
        registry.register(b, page: Page("b"))
        XCTAssertEqual(registry.shown(b.id), [a.id])
        registry.update(a.id) { $0.route = "/library/1?tab=notes" }
        XCTAssertEqual(registry.screen(a.id)?.route, "/library/1?tab=notes")
        XCTAssertEqual(registry.screen(a.id)?.titleKey, "nav.library")
        XCTAssertEqual(registry.screen(a.id)?.pullToRefresh, true)

        registry.attach(Page("a2"), to: a.id)
        XCTAssertEqual(registry.shown(a.id), [b.id])
        XCTAssertEqual(registry.page(a.id)?.name, "a2")
        XCTAssertEqual(registry.id { $0.name == "a2" }, a.id)
    }

    func testReleaseForgetsTheScreenAndAttachNeedsOne() {
        var registry = PageRegistry<Page>()
        let a = screen("/library/1")
        registry.register(a, page: Page("a"))
        XCTAssertEqual(registry.release(a.id)?.name, "a")
        XCTAssertNil(registry.screen(a.id))
        XCTAssertNil(registry.release(a.id), "releasing twice is harmless")
        registry.attach(Page("late"), to: a.id)
        XCTAssertNil(registry.page(a.id))
        XCTAssertEqual(registry.shown(a.id), [])
    }

    func testAMemoryWarningTrimsAllButRootsAndTheProtected() {
        var registry = PageRegistry<Page>()
        let root = screen("/", root: true)
        let a = screen("/jobs/1")
        let b = screen("/jobs/2")
        [root, a, b].forEach { registry.register($0, page: Page($0.route)) }
        XCTAssertEqual(registry.trimAll(protected: [b.id]), [a.id])
        XCTAssertEqual(Set(registry.loadedPages.map(\.name)), ["/", "/jobs/2"])
    }
}
