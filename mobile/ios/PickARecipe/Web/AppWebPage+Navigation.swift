import Foundation
import WebKit

/// What the shell keeps: only http(s) documents on the origin and inside the mount. The
/// session verdict is the host's; no header is ever added here (only `HandoffLoad.request`
/// writes `X-PAR-Handoff`). Every callback checks it is about this page's own WebView.
extension AppWebPage: WKNavigationDelegate {
    func webView(_ webView: WKWebView, decidePolicyFor action: WKNavigationAction) async -> WKNavigationActionPolicy {
        guard webView === self.webView else { return .cancel }
        // No target frame: a new window, which this shell never opens.
        guard let frame = action.targetFrame else {
            if let url = action.request.url, Self.isWeb(url), !mount.contains(url) { openIfLink(action, url) }
            return .cancel
        }
        guard frame.isMainFrame else { return .allow }
        guard let url = action.request.url, Self.isWeb(url) else { return .cancel }
        guard mount.contains(url) else {
            openIfLink(action, url)
            return .cancel
        }
        guard let host else { return .cancel }
        let started = self.generation
        let decision = await host.page(self, decide: url)
        guard webView === self.webView, generation == started else { return .cancel }
        switch decision {
        case .allow:
            return .allow
        case .cancel:
            return .cancel
        case .rehandoff, .signOut:
            host.page(self, cancelledFor: decision)
            return .cancel
        }
    }

    func webView(_ webView: WKWebView,
                 decidePolicyFor response: WKNavigationResponse) async -> WKNavigationResponsePolicy {
        guard webView === self.webView else { return .cancel }
        if response.isForMainFrame {
            let status = (response.response as? HTTPURLResponse)?.statusCode ?? 0
            host?.page(self, responded: response.response.url, ok: (200..<300).contains(status))
        }
        return .allow
    }

    /// A second check after `decidePolicyFor` (#155): a foreign document is stopped, then
    /// left through history when the entry before it is the last good one, else replaced.
    func webView(_ webView: WKWebView, didCommit navigation: WKNavigation!) {
        guard webView === self.webView, let url = webView.url else { return }
        if let route = mount.route(of: url) { return documentCommitted(url, route: route) }
        webView.stopLoading()
        documentDropped()
        guard let lastGood = lastGoodURL else {
            host?.pageNeedsErrorView(self)
            return
        }
        if webView.backForwardList.backItem?.url == lastGood {
            webView.goBack()
        } else {
            load(URLRequest(url: lastGood))
        }
    }

    func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
        guard webView === self.webView, let url = webView.url, mount.contains(url) else { return }
        documentFinished()
        host?.page(self, finished: url)
    }

    func webViewWebContentProcessDidTerminate(_ webView: WKWebView) {
        guard webView === self.webView else { return }
        processTerminated()
    }

    private static func isWeb(_ url: URL) -> Bool {
        let scheme = url.scheme?.lowercased()
        return scheme == "https" || scheme == "http"
    }

    /// Only a tap leaves the app; a script or a redirect never opens anything.
    private func openIfLink(_ action: WKNavigationAction, _ url: URL) {
        if action.navigationType == .linkActivated { host?.page(self, openExternally: url) }
    }
}
