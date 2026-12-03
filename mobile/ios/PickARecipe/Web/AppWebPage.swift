import Foundation
import WebKit

/// The shell's answer for a main-frame navigation on the origin and inside the mount
/// (`WebSessionGate.classify`, the path configuration). AppWebPage keeps no session state.
enum WebNavigationDecision: Sendable, Equatable {
    case allow
    case cancel
    /// Cancelled; the host mints a new code and loads `next` through it.
    case rehandoff(next: String)
    /// Cancelled; the host signs out natively (`/logout`).
    case signOut
}

/// The screen side of a page; ShellHost (slice 4) implements it.
@MainActor
protocol AppWebPageHost: AnyObject {
    /// Every accepted envelope, after the page has read its own state from it. The host replies
    /// synchronously in here; nothing the web page can see happens before that reply.
    func page(_ page: AppWebPage, received envelope: Envelope)
    func page(_ page: AppWebPage, decide url: URL) async -> WebNavigationDecision
    /// The navigation is cancelled; carry out `.rehandoff` or `.signOut`.
    func page(_ page: AppWebPage, cancelledFor decision: WebNavigationDecision)
    func page(_ page: AppWebPage, openExternally url: URL)
    /// A main-frame response; `ok` for a 2xx, which AuthRecovery needs before it lands.
    func page(_ page: AppWebPage, responded url: URL?, ok: Bool)
    func page(_ page: AppWebPage, finished url: URL?)
    /// Nothing to reload, or the web process died more often than the budget allows.
    func pageNeedsErrorView(_ page: AppWebPage)
}

/// One `WKWebView` and what the shell knows of its document (P1-7 plan, "WebView layer").
/// Port of Android's web/WebPage.kt, without the pool, profiles or scroll restore. Not
/// named `WebPage`: the iOS 26 SDK's WebKit has its own `WebPage`, and a file importing
/// both WebKit and this module (the tests) could not name ours.
@MainActor
final class AppWebPage: NSObject {
    /// How long a `navigate` waits for its `visitStarted` or `visitRendered`.
    static let visitConfirmation: Duration = .seconds(1)
    /// Web process deaths reloaded per `crashWindow`; past that the host shows its error view.
    static let crashBudget = 2
    static let crashWindow: Duration = .seconds(60)

    let webView: WKWebView
    let mount: ServerMount
    weak var host: (any AppWebPageHost)?
    /// Raised on every load and new document; work started for an older one is dropped.
    private(set) var generation = 0
    private(set) var overlayOpen = false
    private(set) var title: String?
    /// Set only from `ServerMount.route`: the committed document's, then each rendered visit's.
    private(set) var committedRoute: String?
    /// The last committed URL inside the mount, where a foreign document returns to.
    private(set) var lastGoodURL: URL?
    /// The rule's `pullToRefresh`, set by the screen; the page only carries it.
    var pullToRefresh = false
    var isReady: Bool { gate.isReady }

    private var gate = DocumentGate<String>()
    /// The payloads of the gate's queued events; queued again, the last one wins.
    private var queuedData: [String: [String: Any]] = [:]
    private var pendingVisit: PendingVisit?
    private var deaths: [ContinuousClock.Instant] = []

    private struct PendingVisit {
        let path: String
        let onMissed: @MainActor () -> Void
        let timer: Task<Void, Never>
    }

    init(factory: WebViewFactory, host: (any AppWebPageHost)?) {
        let handler = ParMessageHandler(server: factory.server)
        webView = factory.make(handler: handler)
        mount = factory.mount
        self.host = host
        super.init()
        handler.receiver = self
        webView.navigationDelegate = self
    }

    /// A main-frame load. `HandoffLoad.request` is the only request that carries `X-PAR-Handoff`.
    func load(_ request: URLRequest) {
        resetDocument()
        webView.load(request)
    }

    /// Loads the committed route again, cold. False when nothing was committed yet.
    @discardableResult
    func reloadCommitted() -> Bool {
        guard let route = committedRoute, let url = mount.url(route: route) else { return false }
        load(URLRequest(url: url))
        return true
    }

    /// A reply built by `BridgeCodec`. Never gated: `main.tsx` installs `__par` before
    /// anything can send, so it may go out before `didFinish`.
    func reply(_ reply: [String: Any]) {
        run(BridgeCodec.receive(reply))
    }

    /// Sends `name` now, or once this document is ready (`DocumentGate`).
    func emitWhenReady(_ name: String, _ data: [String: Any] = [:]) {
        if gate.enqueue(name) { emit(name, data) } else { queuedData[name] = data }
    }

    /// Runs `navigate` in the page's router and expects that visit to start within
    /// `visitConfirmation`. `onMissed` runs when the document can't take it or never
    /// starts it; the caller loads the screen cold.
    func navigate(bridgePath: String, replace: Bool, onMissed: @escaping @MainActor () -> Void) {
        clearVisit()
        guard gate.isReady else { return onMissed() }
        emit("navigate", ["path": bridgePath, "action": replace ? "replace" : "advance"])
        if let current = currentBridgePath, ServerMount.sameVisit(bridgePath, current) { return }
        let started = self.generation
        let timer = Task { @MainActor [weak self] in
            try? await Task.sleep(for: AppWebPage.visitConfirmation)
            guard !Task.isCancelled, let self, self.generation == started else { return }
            self.missVisit()
        }
        pendingVisit = PendingVisit(path: bridgePath, onMissed: onMissed, timer: timer)
    }

    // MARK: Navigation delegate hooks (AppWebPage+Navigation.swift)

    /// A new main-frame document inside the mount.
    func documentCommitted(_ url: URL, route: String) {
        resetDocument()
        committedRoute = route
        lastGoodURL = url
    }

    /// A foreign document was stopped: nothing it reported applies.
    func documentDropped() {
        resetDocument()
    }

    func documentFinished() {
        gate.finish().forEach(emitQueued)
    }

    /// Reloads the committed route within the budget, else asks for the error view.
    func processTerminated() {
        resetDocument()
        let now = ContinuousClock.now
        deaths.removeAll { $0.duration(to: now) >= Self.crashWindow }
        guard deaths.count < Self.crashBudget, reloadCommitted() else {
            host?.pageNeedsErrorView(self)
            return
        }
        deaths.append(now)
    }

    // MARK: Private

    /// The document's own path and query, as the bridge spells paths.
    private var currentBridgePath: String? {
        guard let url = webView.url, let parts = URLComponents(url: url, resolvingAgainstBaseURL: false) else {
            return nil
        }
        let path = parts.percentEncodedPath.isEmpty ? "/" : parts.percentEncodedPath
        return path + (parts.percentEncodedQuery.map { "?" + $0 } ?? "")
    }

    private func emit(_ name: String, _ data: [String: Any]) {
        run(BridgeCodec.emit(name, data: data, url: webView.url?.absoluteString ?? "", v: AppBridge.levels.upperBound))
    }

    private func emitQueued(_ name: String) {
        emit(name, queuedData.removeValue(forKey: name) ?? [:])
    }

    /// Values travel as arguments, never inside the source.
    private func run(_ script: BridgeScript) {
        webView.callAsyncJavaScript(script.source, arguments: script.arguments, in: nil, in: .page,
                                    completionHandler: nil)
    }

    private func resetDocument() {
        generation += 1
        gate.reset()
        queuedData = [:]
        overlayOpen = false
        clearVisit()
    }

    private func clearVisit() {
        pendingVisit?.timer.cancel()
        pendingVisit = nil
    }

    private func missVisit() {
        let missed = pendingVisit?.onMissed
        clearVisit()
        missed?()
    }

    private func confirmVisit(_ envelope: Envelope) {
        guard let expected = pendingVisit?.path, let path = envelope.string("path"),
              ServerMount.sameVisit(expected, path) else { return }
        clearVisit()
    }
}

extension AppWebPage: ParMessageReceiver {
    /// State first, then the host's reply, then anything the web page sees (plan section 1).
    func received(_ envelope: Envelope) {
        var flush: [String] = []
        switch (envelope.component, envelope.event) {
        case (BridgeCodec.app, "visitStarted"):
            confirmVisit(envelope)
        case (BridgeCodec.app, "visitRendered"):
            confirmVisit(envelope)
            if let path = envelope.string("path"), let route = mount.route(bridgePath: path) {
                committedRoute = String(route.prefix { $0 != "#" })
            }
            flush = gate.render()
        case (BridgeCodec.app, "overlayState"):
            overlayOpen = (envelope.data["open"] as? Bool) == true
        case ("page", "title"):
            title = envelope.string("title")
        default:
            break
        }
        host?.page(self, received: envelope)
        flush.forEach(emitQueued)
    }
}
