import UIKit
import XCTest
@testable import PickARecipe

let shellServer = "https://r.example"

/// What the fakes saw, in order, across every page and the screens.
@MainActor
final class ShellLog {
    var entries: [String] = []
    var pages: [FakePage] = []
    var firstLoads: [String] = []
    var opened: [URL] = []
    /// While true, first loads wait. Like slice 7's mint they share one flight: cancelling
    /// any waiting caller fails every caller.
    var holdFirstLoads = false
    var firstLoadCancelled = false
}

/// A page without WebKit: it records what the host asks of it.
@MainActor
final class FakePage: ShellPage {
    let log: ShellLog
    var overlayOpen = false
    var title: String?
    var committedRoute: String?
    var pullToRefresh = false
    let scrollView = UIScrollView()
    var contentView: UIView { scrollView }
    private(set) var loads: [String] = []
    private(set) var replies: [[String: Any]] = []
    private(set) var emitted: [String] = []
    private(set) var navigations: [String] = []
    /// The last `navigate`'s fallback; a test calls it to play a missed visit.
    private(set) var onMissed: (@MainActor () -> Void)?

    init(log: ShellLog) { self.log = log }

    func load(_ request: URLRequest) {
        loads.append(request.url?.absoluteString ?? "")
        log.entries.append("load " + (request.url?.path ?? ""))
        XCTAssertNil(request.value(forHTTPHeaderField: HandoffLoad.header), "only slice 7's first load may hand off")
    }

    func reply(_ reply: [String: Any]) {
        replies.append(reply)
        log.entries.append("reply " + ((reply["event"] as? String) ?? ""))
    }

    func emitWhenReady(_ name: String, _ data: [String: Any]) {
        emitted.append(name)
    }

    func navigate(bridgePath: String, replace: Bool, onMissed: @escaping @MainActor () -> Void) {
        navigations.append(bridgePath)
        self.onMissed = onMissed
    }

    /// The `error` of the last reply, or nil for a handled one.
    var lastReplyError: String? {
        (replies.last?["data"] as? [String: Any])?["error"] as? String
    }
}

@MainActor
final class FakeScreens: ShellScreens {
    let log: ShellLog
    private(set) var changes: [(UUID, ScreenChange)] = []

    init(log: ShellLog) { self.log = log }

    func select(tab: String) { log.entries.append("select " + tab) }
    func push(_ screen: ScreenState, onTab tab: String) { log.entries.append("push \(screen.route) on \(tab)") }
    func pop(onTab tab: String) { log.entries.append("pop " + tab) }
    func popToRoot(onTab tab: String) { log.entries.append("popToRoot " + tab) }
    func screen(_ id: UUID, changed change: ScreenChange) { changes.append((id, change)) }
}

/// Records what the shell asks of the session.
@MainActor
final class FakeSession: ShellSessionDelegate {
    private(set) var nativeAuth: [(UUID, String)] = []

    func shell(_ host: ShellHost, nativeAuthFor screen: UUID, next: String) {
        nativeAuth.append((screen, next))
    }
}

func goldenConfig() throws -> PathConfig {
    let url = try XCTUnwrap(Bundle(for: ShellLog.self).url(forResource: "path-config", withExtension: "json"))
    return try PathConfig(data: Data(contentsOf: url))
}

/// A host on the golden configuration whose pages are fakes.
@MainActor
func makeShell(cap: Int = 8) throws -> (ShellHost, FakeScreens, ShellLog) {
    let log = ShellLog()
    let mount = try XCTUnwrap(ServerMount(server: shellServer))
    let host = ShellHost(config: try goldenConfig(), mount: mount, cap: cap, firstLoad: { route in
        log.firstLoads.append(route)
        while log.holdFirstLoads, !log.firstLoadCancelled {
            try? await Task.sleep(for: .milliseconds(5))
            if Task.isCancelled { log.firstLoadCancelled = true }
        }
        guard !log.firstLoadCancelled else { return nil }
        return mount.url(route: route).map { URLRequest(url: $0) }
    }, openExternal: { log.opened.append($0) }) { _ in
        let page = FakePage(log: log)
        log.pages.append(page)
        return page
    }
    let screens = FakeScreens(log: log)
    host.screens = screens
    return (host, screens, log)
}

/// An app envelope as `bridge.ts` posts it, through the real decoder.
func shellEnvelope(_ event: String, _ data: [String: Any] = [:], component: String = "app") throws -> Envelope {
    var full = data
    full["metadata"] = ["url": shellServer + "/", "v": 1]
    return try XCTUnwrap(BridgeCodec.decode(["id": UUID().uuidString, "component": component, "event": event,
                                             "data": full]))
}

/// Lets the host's first-load tasks run.
@MainActor
func settle(until condition: () -> Bool) async {
    for _ in 0..<200 where !condition() {
        try? await Task.sleep(for: .milliseconds(5))
    }
}
