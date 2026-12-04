import WebKit
import XCTest
@testable import PickARecipe

private let server = "http://localhost"

/// What every test document starts with: `post` sends an envelope to `par`, and
/// `__par` reports each reply and emit back over the bridge.
private let harness = """
<!doctype html><html><head><script>
window.post = function (component, event, data) {
  data = data || {};
  data.metadata = { url: location.href, v: 1 };
  window.webkit.messageHandlers.par.postMessage({ id: 'w' + Math.random(), component: component, event: event, data: data });
};
window.emitted = [];
window.seen = [];
window.__par = {
  receive: function (m) { seen.push('reply'); post('test', 'received', { id: m.id }); },
  emit: function (n, d) { emitted.push(n); seen.push(n); post('test', 'emitted', { name: n }); }
};
window.addEventListener('message', function (e) { if (e.data === 'framePosted') post('test', 'sentinel'); });
</script></head><body>
"""

/// Keeps the page alive (AppWebPage holds its host weakly) and records what it reports.
@MainActor
private final class FakeHost: AppWebPageHost {
    var page: AppWebPage?
    var finished = false
    var onFinish: (() -> Void)?
    var onEnvelope: ((Envelope) -> Void)?
    private(set) var envelopes: [Envelope] = []

    func page(_ page: AppWebPage, received envelope: Envelope) {
        envelopes.append(envelope)
        onEnvelope?(envelope)
    }
    func page(_ page: AppWebPage, decide url: URL) async -> WebNavigationDecision { .allow }
    func page(_ page: AppWebPage, cancelledFor decision: WebNavigationDecision) {}
    func page(_ page: AppWebPage, openExternally url: URL) {}
    func page(_ page: AppWebPage, responded url: URL?, ok: Bool) {}
    func page(_ page: AppWebPage, finished url: URL?) {
        finished = true
        onFinish?()
    }
    func pageNeedsErrorView(_ page: AppWebPage) {}
}

/// Simulator tests, offline: local HTML on `http://localhost`.
final class AppWebPageTests: XCTestCase {
    /// A page showing `harness + body`, once its document has finished loading.
    @MainActor
    private func open(_ body: String, host: FakeHost) async throws -> AppWebPage {
        // Quarantine while iOS is parked: on the hosted macOS runner the WebContent process
        // stalls and these page loads time out (Planka card 1922330009083578179). CI sets
        // TEST_RUNNER_PAR_SKIP_WEBKIT_FLAKY=1; xcodebuild passes it here without the prefix.
        // Remove the flag from ci.yml when iOS work resumes and the waits are fixed.
        if ProcessInfo.processInfo.environment["PAR_SKIP_WEBKIT_FLAKY"] == "1" {
            throw XCTSkip("WebKit page loads stall on the CI runner; quarantined (card 1922330009083578179)")
        }
        let factory = try XCTUnwrap(WebViewFactory(server: server, build: 42))
        let page = AppWebPage(factory: factory, host: host)
        host.page = page
        let finished = expectation(description: "didFinish")
        host.onFinish = { finished.fulfill() }
        page.webView.loadHTMLString(harness + body, baseURL: URL(string: server + "/"))
        await fulfillment(of: [finished], timeout: 10)
        host.onFinish = nil
        return page
    }

    @MainActor
    private func evaluate(_ body: String, in page: AppWebPage) async throws -> Any? {
        try await page.webView.callAsyncJavaScript(body, arguments: [:], in: nil, contentWorld: .page)
    }

    @MainActor
    private func render(_ page: AppWebPage, host: FakeHost) async throws {
        let rendered = expectation(description: "visitRendered")
        host.onEnvelope = { if $0.event == "visitRendered" { rendered.fulfill() } }
        _ = try await evaluate("post('app', 'visitRendered', { path: '/' })", in: page)
        await fulfillment(of: [rendered], timeout: 10)
        host.onEnvelope = nil
    }

    @MainActor
    func testTheMainFrameDeclaresPageAndToastAndAFrameDeclaresNothing() async throws {
        let host = FakeHost()
        let page = try await open("<iframe srcdoc='<p>frame</p>'></iframe>", host: host)
        let declared = try await evaluate("return document.documentElement.getAttribute('data-bridge-components')",
                                          in: page)
        XCTAssertEqual(declared as? String, "page toast")
        let framed = try await evaluate(
            "return document.querySelector('iframe').contentDocument.documentElement.hasAttribute('data-bridge-components')",
            in: page)
        XCTAssertEqual(framed as? Bool, false, "forMainFrameOnly")
        XCTAssertTrue(host.finished)
    }

    @MainActor
    func testAFramesMessageIsDroppedUnread() async throws {
        let host = FakeHost()
        let sentinel = expectation(description: "sentinel after the frame posted")
        host.onEnvelope = { if $0.event == "sentinel" { sentinel.fulfill() } }
        let frame = """
        <iframe srcdoc='<script>try { window.webkit.messageHandlers.par.postMessage({ id: "frame", component: "app", \
        event: "visitStarted", data: { path: "/", metadata: { url: "x", v: 1 } } }) } \
        finally { parent.postMessage("framePosted", "*") }</script>'></iframe>
        """
        _ = try await open(frame, host: host)
        await fulfillment(of: [sentinel], timeout: 10)
        XCTAssertFalse(host.envelopes.contains { $0.id == "frame" })
    }

    @MainActor
    func testAReplyGoesOutBeforeTheDocumentIsReady() async throws {
        let host = FakeHost()
        let replied = expectation(description: "reply received")
        var asked: String?
        var finishedFirst: Bool?
        host.onEnvelope = { envelope in
            if envelope.event == "hello" {
                asked = envelope.id
                finishedFirst = host.finished
                host.page?.reply(BridgeCodec.rootReply(envelope, handled: true, v: 1))
            } else if envelope.event == "received", envelope.string("id") == asked {
                replied.fulfill()
            }
        }
        let page = try await open("<script>post('app', 'hello')</script>", host: host)
        await fulfillment(of: [replied], timeout: 10)
        XCTAssertEqual(finishedFirst, false, "answered while the document was still loading")
        XCTAssertFalse(page.isReady, "no visitRendered: replies never wait for the gate")
    }

    @MainActor
    func testEmitsWaitForTheFirstVisitRenderedAndGoOutOnce() async throws {
        let host = FakeHost()
        let page = try await open("", host: host)
        page.emitWhenReady("appResumed")
        page.emitWhenReady("appResumed")
        let early = try await evaluate("return emitted.length", in: page)
        XCTAssertEqual(early as? Int, 0, "didFinish alone does not open the gate")

        // The flush runs as soon as the host has read visitRendered, so its script is ahead of this one.
        try await render(page, host: host)
        let sent = try await evaluate("return emitted.join(',')", in: page)
        XCTAssertEqual(sent as? String, "appResumed", "queued once, sent once")
        XCTAssertTrue(page.isReady)
    }

    @MainActor
    func testTheVisitRenderedReplyGoesOutBeforeTheQueuedEmits() async throws {
        let host = FakeHost()
        let page = try await open("", host: host)
        page.emitWhenReady("appResumed")
        let rendered = expectation(description: "visitRendered")
        host.onEnvelope = { envelope in
            guard envelope.event == "visitRendered" else { return }
            host.page?.reply(BridgeCodec.rootReply(envelope, handled: true, v: 1))
            rendered.fulfill()
        }
        _ = try await evaluate("post('app', 'visitRendered', { path: '/' })", in: page)
        await fulfillment(of: [rendered], timeout: 10)
        let seen = try await evaluate("return seen.join(',')", in: page)
        XCTAssertEqual(seen as? String, "reply,appResumed", "the reply first, then the flush")
    }

    @MainActor
    func testNavigateCallsOnMissedUnlessTheVisitIsConfirmed() async throws {
        let host = FakeHost()
        let page = try await open("", host: host)
        let notReady = expectation(description: "missed: not ready")
        page.navigate(bridgePath: "/library", replace: false) { notReady.fulfill() }
        await fulfillment(of: [notReady], timeout: 1)

        try await render(page, host: host)
        let confirmed = expectation(description: "confirmed: no onMissed")
        confirmed.isInverted = true
        page.navigate(bridgePath: "/next?x=1", replace: true) { confirmed.fulfill() }
        _ = try await evaluate("post('app', 'visitStarted', { path: '/next?x=%31' })", in: page)
        await fulfillment(of: [confirmed], timeout: 2)

        let missed = expectation(description: "missed: no visit")
        page.navigate(bridgePath: "/library", replace: false) { missed.fulfill() }
        await fulfillment(of: [missed], timeout: 5)
        XCTAssertTrue(host.finished)
    }

    @MainActor
    func testTheUserAgentCarriesTheAppToken() async throws {
        let host = FakeHost()
        let page = try await open("", host: host)
        let agent = try await evaluate("return navigator.userAgent", in: page) as? String
        let token = AppUserAgent.token(build: 42, bridge: AppBridge.levels.upperBound)
        XCTAssertEqual(agent?.hasSuffix(" " + token), true, agent ?? "no user agent")
        XCTAssertEqual(agent?.contains("Mobile/"), true)
        XCTAssertTrue(host.finished)
    }

    func testOnlyTheMainFrameOfTheServerOriginIsAccepted() throws {
        let origin = try XCTUnwrap(Origin(string: server))
        XCTAssertTrue(ParMessageHandler.accepts(isMainFrame: true, origin: Origin(scheme: "http", host: "LOCALHOST", port: 0),
                                                server: origin))
        XCTAssertFalse(ParMessageHandler.accepts(isMainFrame: false, origin: origin, server: origin))
        XCTAssertFalse(ParMessageHandler.accepts(isMainFrame: true, origin: nil, server: origin))
        for other in ["https://localhost", "http://localhost:8080", "http://evil.localhost"] {
            XCTAssertFalse(ParMessageHandler.accepts(isMainFrame: true, origin: Origin(string: other), server: origin), other)
        }
    }

    @MainActor
    func testTheComponentsScriptChecksTheOriginAndDeclaresNoDialogs() {
        let script = WebViewFactory.componentsScript(origin: "https://r.example")
        XCTAssertTrue(script.contains("location.origin !== \""), "a JSON string literal, not interpolated text")
        XCTAssertTrue(script.contains("r.example"))
        let declared = WebViewFactory.components.split(separator: " ")
        XCTAssertEqual(declared, ["page", "toast"])
        for dialog in ["alert", "menu", "select"] { XCTAssertFalse(script.contains("'\(dialog)"), dialog) }
    }
}
