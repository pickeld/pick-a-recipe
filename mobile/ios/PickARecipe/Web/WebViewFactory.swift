import Foundation
import WebKit

/// The only place a `WKWebView` is made (P1-7 plan, "WebView layer"). Every view uses
/// `WKWebsiteDataStore.default()`: one account at a time, cleared through
/// `WebDataClearing` when it leaves (MVP, 2026-12-03, instead of per-account stores).
@MainActor
final class WebViewFactory {
    static let handlerName = "par"
    /// What `<html data-bridge-components>` declares: the components this build answers.
    /// `bridge.ts` reads a missing attribute as "everything", so it is always written, and
    /// it never lists `alert`, `menu` or `select` before iOS handles them (level 2).
    static let components = "page toast"

    let mount: ServerMount
    let server: Origin
    private let build: Int

    /// `server` is a canonical base URL (`ServerURL.normalise`); `build` is CFBundleVersion.
    init?(server: String, build: Int) {
        guard let mount = ServerMount(server: server), let origin = Origin(string: mount.origin) else { return nil }
        self.mount = mount
        self.server = origin
        self.build = build
    }

    /// CFBundleVersion as `HandshakeCheck` reads it; 0 for malformed packaging.
    static var bundleBuild: Int {
        HandshakeCheck.appBuild(Bundle.main.object(forInfoDictionaryKey: "CFBundleVersion") as? String) ?? 0
    }

    /// A view with the `par` handler and the components script, both in the page world.
    func make(handler: ParMessageHandler) -> WKWebView {
        let configuration = WKWebViewConfiguration()
        configuration.websiteDataStore = .default()
        configuration.allowsInlineMediaPlayback = true
        configuration.preferences.javaScriptCanOpenWindowsAutomatically = false
        configuration.applicationNameForUserAgent = AppUserAgent.applicationName(
            default: configuration.applicationNameForUserAgent, build: build, bridge: AppBridge.levels.upperBound)
        let controller = configuration.userContentController
        controller.add(handler, contentWorld: .page, name: Self.handlerName)
        controller.addUserScript(WKUserScript(source: Self.componentsScript(origin: mount.origin),
                                              injectionTime: .atDocumentStart, forMainFrameOnly: true, in: .page))
        return WKWebView(frame: .zero, configuration: configuration)
    }

    /// Marks the main frame of the server's own documents only. The origin goes in as a
    /// JSON string literal; when the root element is replaced, the observer marks the new one.
    static func componentsScript(origin: String) -> String {
        let literal = (try? JSONEncoder().encode(origin)).flatMap { String(data: $0, encoding: .utf8) } ?? "null"
        return """
        (function () {
          if (window.top !== window || location.origin !== \(literal)) return;
          var mark = function () {
            var root = document.documentElement;
            if (root && root.getAttribute('data-bridge-components') !== '\(components)') {
              root.setAttribute('data-bridge-components', '\(components)');
            }
          };
          mark();
          new MutationObserver(mark).observe(document, { childList: true });
        })();
        """
    }
}
