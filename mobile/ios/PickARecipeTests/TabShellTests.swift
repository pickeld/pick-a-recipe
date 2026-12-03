import UIKit
import XCTest
@testable import PickARecipe

/// The UIKit half of the shell, on fake pages: tabs, back ownership, fullscreen, titles
/// and pull-to-refresh (plan section 6, item 4).
final class TabShellTests: XCTestCase {
    @MainActor
    private func shell() throws -> (TabHostController, ShellLog) {
        let (host, _, log) = try makeShell()
        return (TabHostController(host: host), log)
    }

    @MainActor
    private func fakePage(_ screen: WebScreenViewController, in controller: TabHostController) throws -> FakePage {
        try XCTUnwrap(controller.host.page(screen.screen.id) as? FakePage)
    }

    @MainActor
    private func appear(_ controller: UIViewController) {
        controller.loadViewIfNeeded()
        controller.beginAppearanceTransition(true, animated: false)
        controller.endAppearanceTransition()
    }

    /// The root and, once pushed, the top screen of `tab`.
    @MainActor
    private func stack(_ tab: String, in controller: TabHostController,
                       pushing path: String? = nil) throws -> (ShellNavigationController, WebScreenViewController) {
        controller.host.didSelect(tab: tab)
        let navigator = controller.navigator(for: tab)
        navigator.loadViewIfNeeded()
        let root = try XCTUnwrap(navigator.viewControllers.first as? WebScreenViewController)
        if let path {
            controller.host.handle(try shellEnvelope("visitProposed", ["path": path, "action": "advance"]),
                                   from: try fakePage(root, in: controller))
        }
        return (navigator, try XCTUnwrap(navigator.viewControllers.last as? WebScreenViewController))
    }

    @MainActor
    func testTabsFollowTheConfigurationAndAreBuiltOnFirstSelection() throws {
        let (controller, log) = try shell()
        XCTAssertEqual(controller.tabs.map(\.identifier), ["extract", "library", "planner", "shopping", "more"])
        XCTAssertTrue(controller.builtTabs.isEmpty)
        XCTAssertTrue(log.pages.isEmpty)
        for tab in controller.tabs {
            let key = try XCTUnwrap(TabHostController.items[tab.identifier]).titleKey
            XCTAssertEqual(tab.title, WebScreenViewController.localized(key))
            XCTAssertNotEqual(tab.title, key, "\(key) is missing from the catalog")
            XCTAssertNotNil(tab.image)
        }

        XCTAssertTrue(controller.navigator(for: "library").viewControllers.first is WebScreenViewController)
        XCTAssertEqual(log.pages.count, 1)
        XCTAssertTrue(controller.navigator(for: "library") === controller.navigator(for: "library"))
        XCTAssertFalse(controller.navigator(for: "more").viewControllers.first is WebScreenViewController,
                       "More is a native placeholder until slice 6")
        XCTAssertEqual(log.pages.count, 1)
        XCTAssertEqual(controller.builtTabs, ["library", "more"])
    }

    @MainActor
    func testReselectingTheSelectedTabPopsToItsRootThroughTheHost() throws {
        let (controller, _) = try shell()
        let (navigator, top) = try stack("extract", in: controller, pushing: "/jobs/1")
        XCTAssertEqual(navigator.viewControllers.count, 2)
        let extract = try XCTUnwrap(controller.tabs.first)
        controller.loadViewIfNeeded()
        controller.selectedTab = extract
        XCTAssertTrue(controller.tabBarController(controller, shouldSelectTab: try XCTUnwrap(controller.tabs.last)))
        XCTAssertFalse(controller.tabBarController(controller, shouldSelectTab: extract))
        XCTAssertNil(controller.host.screen(top.screen.id), "the popped page is released")
        XCTAssertEqual(controller.host.stacks["extract"]?.count, 1)
    }

    @MainActor
    func testWithAnOpenOverlayBackGoesToThePageAndTheSwipeWaits() throws {
        let (controller, _) = try shell()
        let (navigator, top) = try stack("extract", in: controller, pushing: "/jobs/1")
        let swipe = try XCTUnwrap(navigator.interactivePopGestureRecognizer)
        let page = try fakePage(top, in: controller)

        XCTAssertTrue(navigator.gestureRecognizerShouldBegin(swipe))
        XCTAssertTrue(navigator.navigationBar(navigator.navigationBar, shouldPop: top.navigationItem))
        page.overlayOpen = true
        XCTAssertFalse(navigator.gestureRecognizerShouldBegin(swipe))
        XCTAssertFalse(navigator.navigationBar(navigator.navigationBar, shouldPop: top.navigationItem))
        XCTAssertEqual(page.emitted, ["back"])
    }

    @MainActor
    func testAFullscreenScreenHidesTheBarsAndKeepsTheSwipe() throws {
        let (controller, _) = try shell()
        let (navigator, cook) = try stack("library", in: controller, pushing: "/library/7/cook")
        XCTAssertTrue(cook.screen.fullscreen)
        XCTAssertTrue(cook.hidesBottomBarWhenPushed)
        navigator.navigationController(navigator, willShow: cook, animated: false)
        XCTAssertTrue(navigator.isNavigationBarHidden)
        XCTAssertTrue(navigator.gestureRecognizerShouldBegin(try XCTUnwrap(navigator.interactivePopGestureRecognizer)))
        navigator.navigationController(navigator, willShow: try XCTUnwrap(navigator.viewControllers.first),
                                       animated: false)
        XCTAssertFalse(navigator.isNavigationBarHidden)
    }

    @MainActor
    func testScreensThatLeaveTheStackAreReleased() throws {
        let (controller, _) = try shell()
        let (navigator, top) = try stack("extract", in: controller, pushing: "/jobs/1")
        let root = try XCTUnwrap(navigator.viewControllers.first as? WebScreenViewController)
        navigator.setViewControllers([root], animated: false)
        navigator.navigationController(navigator, didShow: root, animated: false)
        XCTAssertNil(controller.host.screen(top.screen.id))
        XCTAssertNotNil(controller.host.page(root.screen.id), "a root stays")
    }

    @MainActor
    func testTheTitleIsThePagesOnceOneArrives() throws {
        let (controller, _) = try shell()
        let (_, root) = try stack("extract", in: controller)
        XCTAssertEqual(root.title, WebScreenViewController.localized("nav.extraction"))
        let page = try fakePage(root, in: controller)
        page.title = "Soup"
        controller.host.handle(try shellEnvelope("title", ["title": "Soup"], component: "page"), from: page)
        XCTAssertEqual(root.title, "Soup")
    }

    @MainActor
    func testPullToRefreshFollowsTheRuleAndEndsOnRefreshDoneOrATimeout() async throws {
        let (controller, _) = try shell()
        let (navigator, cook) = try stack("library", in: controller, pushing: "/library/7/cook")
        let root = try XCTUnwrap(navigator.viewControllers.first as? WebScreenViewController)
        appear(root)
        appear(cook)
        let page = try fakePage(root, in: controller)
        XCTAssertNotNil(page.scrollView.refreshControl, "/library allows pull-to-refresh")
        XCTAssertTrue(page.contentView.superview === root.view)
        XCTAssertNil(try fakePage(cook, in: controller).scrollView.refreshControl, "cook mode does not")

        root.pullToRefresh()
        XCTAssertTrue(root.isRefreshing)
        XCTAssertEqual(page.emitted, ["refresh"])
        controller.host.handle(try shellEnvelope("refreshDone"), from: page)
        XCTAssertFalse(root.isRefreshing)

        root.refreshTimeout = .milliseconds(20)
        root.pullToRefresh()
        await settle { !root.isRefreshing }
        XCTAssertFalse(root.isRefreshing, "the spinner ends without refreshDone")
    }
}
