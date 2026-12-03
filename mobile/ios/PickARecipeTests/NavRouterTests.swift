import XCTest
@testable import PickARecipe

/// A small inline configuration, so these run without bundle resources. Patterns
/// avoid backslashes: `[?]` stands for `\?`.
private let configJSON = #"""
{"rules": [
  {"patterns": [".*"], "properties": {"presentation": "default"}},
  {"patterns": ["(?i)^/login/*([?].*)?$"], "properties": {"par_presentation": "native_auth"}},
  {"patterns": ["(?i)^/setup/*([?].*)?$"], "properties": {"par_presentation": "external"}},
  {"patterns": ["(?i)^/+([?].*)?$"], "properties": {"par_presentation": "replace_root", "tab": "extract"}},
  {"patterns": ["(?i)^/library/*([?].*)?$"], "properties": {"par_presentation": "replace_root", "tab": "library"}},
  {"patterns": ["(?i)^/library/[^/?]+/*([?].*)?$"],
   "properties": {"par_presentation": "push", "tab": "library", "title_key": "recipe.title"}},
  {"patterns": ["(?i)^/library/[^/?]+/cook/*([?].*)?$"], "properties": {"par_presentation": "fullscreen", "tab": "library"}},
  {"patterns": ["(?i)^/library/[^/?]+/edit/*([?].*)?$"], "properties": {"par_presentation": "modal", "tab": "library"}},
  {"patterns": ["(?i)^/settings/*([?].*)?$"], "properties": {"par_presentation": "push", "tab": "more"}},
  {"patterns": ["(?i)^/more/*([?].*)?$"], "properties": {"par_presentation": "replace_root", "tab": "more"}},
  {"patterns": ["(?i)^/planner/*([?].*)?$"], "properties": {"par_presentation": "replace_root", "tab": "planner"}}
], "settings": {"schema": 1, "bridge": 1, "tabs": [
  {"id": "extract", "root": "/"}, {"id": "library", "root": "/library"}, {"id": "more", "native_root": true}
]}}
"""#

final class NavRouterTests: XCTestCase {
    private var config: PathConfig!
    private let root = ServerMount(server: "https://r.example")!
    private let mounted = ServerMount(server: "https://host:8443/recipes")!

    /// One route per presentation.
    private let routes: [Presentation: String] = [
        .push: "/library/7", .fullscreen: "/library/7/cook", .modal: "/library/7/edit",
        .replaceRoot: "/library", .external: "/setup", .nativeAuth: "/login",
    ]

    private let tabRoot = NavContext(selectedTab: "extract", stackDepth: 1)
    private let deeper = NavContext(selectedTab: "extract", stackDepth: 3)
    /// A fullscreen screen is always pushed, so it sits at depth 2 or more.
    private let fullscreen = NavContext(selectedTab: "library", stackDepth: 2)
    private let sheet = NavContext(selectedTab: "library", stackDepth: 2, isSheet: true,
                                   sheetPresenterRoute: "/library/7")

    override func setUpWithError() throws {
        config = try PathConfig(data: Data(configJSON.utf8))
    }

    private func decide(_ path: String, _ action: VisitAction = .advance, in context: NavContext,
                        mount: ServerMount? = nil) -> NavCommand {
        NavRouter.decide(VisitProposal(path: path, action: action), in: context, config: config, mount: mount ?? root)
    }

    /// What `advance` does for each presentation, whatever the context.
    private func advanced(_ presentation: Presentation) -> NavCommand {
        let route = routes[presentation] ?? "/"
        let rule = config.rule(for: route)
        switch presentation {
        case .push: return .push(route: route, rule: rule)
        case .fullscreen: return .pushFullscreen(route: route, rule: rule)
        case .modal: return .presentSheet(route: route, rule: rule)
        case .replaceRoot: return .replaceRoot(tab: "library", route: "/library")
        case .external: return .openExternal(URL(string: "https://r.example/setup")!)
        case .nativeAuth: return .nativeAuth(route: "/login")
        }
    }

    // MARK: Table

    func testTheInlineConfigurationMapsEachRouteToItsPresentation() {
        for (presentation, route) in routes {
            XCTAssertEqual(config.rule(for: route).presentation, presentation, route)
        }
    }

    func testEveryPresentationAndActionFromATabRoot() {
        for presentation in Presentation.allCases {
            let route = routes[presentation] ?? "/"
            XCTAssertEqual(decide(route, .advance, in: tabRoot), advanced(presentation), route)
            // Nothing below a lone root: `pop` shows the route as `replace` would.
            let replaced = presentation == .push ? NavCommand.navigateInPlace(route: route) : advanced(presentation)
            XCTAssertEqual(decide(route, .replace, in: tabRoot), replaced, route)
            XCTAssertEqual(decide(route, .pop, in: tabRoot), replaced, route)
        }
    }

    func testEveryPresentationAndActionFromADeeperStackOrAFullscreenScreen() {
        for context in [deeper, fullscreen] {
            for presentation in Presentation.allCases {
                let route = routes[presentation] ?? "/"
                XCTAssertEqual(decide(route, .advance, in: context), advanced(presentation), "\(context) \(route)")
                let replaced = presentation == .push ? NavCommand.navigateInPlace(route: route) : advanced(presentation)
                XCTAssertEqual(decide(route, .replace, in: context), replaced, "\(context) \(route)")
                XCTAssertEqual(decide(route, .pop, in: context), .pop, "\(context) \(route)")
            }
        }
    }

    func testEveryPresentationAndActionFromASheet() {
        for presentation in Presentation.allCases {
            let route = routes[presentation] ?? "/"
            XCTAssertEqual(decide(route, .advance, in: sheet), advanced(presentation), route)
            // Only a push route (here the presenter's own) dismisses the sheet into the
            // presenter; every other rule is carried out as it would be on advance.
            let closed = presentation == .push
                ? NavCommand.dismissSheet(thenNavigatePresenter: nil, refreshPresenter: true)
                : advanced(presentation)
            XCTAssertEqual(decide(route, .replace, in: sheet), closed, route)
            XCTAssertEqual(decide(route, .pop, in: sheet), closed, route)
        }
    }

    // MARK: Sheets

    /// #157: a modal close (`replace` from the sheet) loaded the parent inside the sheet.
    func testReplaceFromASheetDismissesItInsteadOfNavigatingInPlace() {
        XCTAssertEqual(decide("/library/7", .replace, in: sheet),
                       .dismissSheet(thenNavigatePresenter: nil, refreshPresenter: true))
        XCTAssertEqual(decide("/library/7#notes", .replace, in: sheet),
                       .dismissSheet(thenNavigatePresenter: nil, refreshPresenter: true))
        XCTAssertEqual(decide("/library/8", .replace, in: sheet),
                       .dismissSheet(thenNavigatePresenter: "/library/8", refreshPresenter: true))

        var unknownPresenter = sheet
        unknownPresenter.sheetPresenterRoute = nil
        XCTAssertEqual(decide("/library/7", .pop, in: unknownPresenter),
                       .dismissSheet(thenNavigatePresenter: "/library/7", refreshPresenter: true))
    }

    /// A client-side visit in the presenter would skip `decidePolicyFor`: the web login,
    /// an external page or a second tab root would render inside it.
    func testReplaceFromASheetToANonPushRouteIsCarriedOutByItsRule() {
        XCTAssertEqual(decide("/login", .replace, in: sheet), .nativeAuth(route: "/login"))
        XCTAssertEqual(decide("/setup", .pop, in: sheet), .openExternal(URL(string: "https://r.example/setup")!))
        XCTAssertEqual(decide("/library", .replace, in: sheet), .replaceRoot(tab: "library", route: "/library"))
        XCTAssertEqual(decide("/library", .pop, in: sheet), .replaceRoot(tab: "library", route: "/library"))
    }

    func testAdvanceFromASheetPushesOnTheCurrentTabOrReplacesTheSheet() {
        XCTAssertEqual(decide("/library/8", in: sheet), .push(route: "/library/8", rule: config.rule(for: "/library/8")))
        XCTAssertEqual(decide("/library/8/edit", in: sheet),
                       .presentSheet(route: "/library/8/edit", rule: config.rule(for: "/library/8/edit")))
    }

    // MARK: Pop

    func testPopDropsTheTopScreenAboveTheRootAndReplacesALoneOne() {
        XCTAssertEqual(decide("/library", .pop, in: NavContext(selectedTab: "library", stackDepth: 2)), .pop)
        XCTAssertEqual(decide("/library/7", .pop, in: NavContext(selectedTab: "library", stackDepth: 1)),
                       .navigateInPlace(route: "/library/7"))
        XCTAssertEqual(decide("/library", .pop, in: NavContext(selectedTab: "library", stackDepth: 1)),
                       .replaceRoot(tab: "library", route: "/library"))
    }

    // MARK: Rules

    func testAPushRuleForAnotherTabLandsOnTheCurrentTab() {
        let command = decide("/settings", in: tabRoot)
        XCTAssertEqual(config.rule(for: "/settings").tab, "more")
        XCTAssertEqual(command, .push(route: "/settings", rule: config.rule(for: "/settings")))
    }

    func testReplaceRootSelectsTheRulesTabOrStaysOnAnUnconfiguredOne() {
        XCTAssertEqual(decide("/?q=soup", in: deeper), .replaceRoot(tab: "extract", route: "/?q=soup"))
        XCTAssertEqual(decide("/planner", in: deeper), .replaceRoot(tab: "extract", route: "/planner"))
    }

    /// #157: replace_root to More returned silently. It selects More; the path has no root to load.
    func testReplaceRootToTheNativeMoreTabSelectsIt() {
        XCTAssertEqual(decide("/more", in: deeper), .replaceRoot(tab: "more", route: nil))
        XCTAssertEqual(decide("/more", in: sheet), .replaceRoot(tab: "more", route: nil))
    }

    func testAnExternalRuleOpensTheMountedURL() {
        XCTAssertEqual(decide("/recipes/setup", in: tabRoot, mount: mounted),
                       .openExternal(URL(string: "https://host:8443/recipes/setup")!))
    }

    // MARK: Proposer and path

    /// #157: a page the user can't see proposed visits. It still gets a reply from the shell.
    func testAHiddenProposerIsDropped() {
        var hidden = deeper
        hidden.proposerIsVisible = false
        for path in ["/library/7", "/library", "/login", "/setup", "/help"] {
            for action in VisitAction.allCases {
                XCTAssertEqual(decide(path, action, in: hidden, mount: mounted), .drop, "\(path) \(action)")
            }
        }
        var hiddenSheet = sheet
        hiddenSheet.proposerIsVisible = false
        XCTAssertEqual(decide("/library/7", .replace, in: hiddenSheet), .drop)
    }

    func testTheMountIsCrossedExactlyOnce() {
        XCTAssertEqual(decide("/recipes/library/7", in: tabRoot, mount: mounted),
                       .push(route: "/library/7", rule: config.rule(for: "/library/7")))
        // The route `/recipes/library` is no rule's, so it takes the default push.
        XCTAssertEqual(decide("/recipes/recipes/library", in: tabRoot, mount: mounted),
                       .push(route: "/recipes/library", rule: RouteRule()))
        XCTAssertEqual(decide("/recipes", in: deeper, mount: mounted), .replaceRoot(tab: "extract", route: "/"))
    }

    func testAPathOutsideTheMountOpensExternallyOrIsDropped() {
        XCTAssertEqual(decide("/help", in: tabRoot, mount: mounted), .openExternal(URL(string: "https://host:8443/help")!))
        XCTAssertEqual(decide("/recipes/../help?x=1", .replace, in: sheet, mount: mounted),
                       .openExternal(URL(string: "https://host:8443/help?x=1")!))
        for path in ["//evil.example/recipes", "/recipes\\x", "relative", "/a\nb"] {
            XCTAssertEqual(decide(path, in: tabRoot, mount: mounted), .drop, path.debugDescription)
            XCTAssertEqual(decide(path, in: tabRoot), .drop, path.debugDescription)
        }
    }

    // MARK: VisitProposal

    func testReadsThePayloadAndAnUnknownActionAdvances() {
        XCTAssertEqual(VisitProposal(data: ["path": "/library/7", "action": "replace"]),
                       VisitProposal(path: "/library/7", action: .replace))
        XCTAssertEqual(VisitProposal(data: ["path": "/x", "action": "pop"])?.action, .pop)
        XCTAssertEqual(VisitProposal(data: ["path": "/x", "action": "teleport"])?.action, .advance)
        XCTAssertEqual(VisitProposal(data: ["path": "/x", "action": 2])?.action, .advance)
        XCTAssertEqual(VisitProposal(data: ["path": "/x"])?.action, .advance)
        XCTAssertNil(VisitProposal(data: ["action": "advance"]))
        XCTAssertNil(VisitProposal(data: ["path": "", "action": "advance"]))
        XCTAssertNil(VisitProposal(data: ["path": 7, "action": "advance"]))
    }

    func testAnUnknownActionFromTheWireRoutesAsAdvance() throws {
        let proposal = try XCTUnwrap(VisitProposal(data: ["path": "/library/7", "action": "teleport"]))
        XCTAssertEqual(NavRouter.decide(proposal, in: sheet, config: config, mount: root),
                       .push(route: "/library/7", rule: config.rule(for: "/library/7")))
    }
}
