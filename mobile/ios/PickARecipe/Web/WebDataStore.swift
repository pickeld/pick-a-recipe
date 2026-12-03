import Foundation
import WebKit

/// Clears what the WebViews keep: cookies, storage, IndexedDB, caches. Every WebView
/// uses `WKWebsiteDataStore.default()` (MVP, 2026-12-03), so sign-out, a server switch
/// and an account change clear it all, once the shell has torn its pages down.
@MainActor
protocol WebDataClearing: AnyObject {
    func clearAll() async
}

@MainActor
final class WebKitDataClearing: WebDataClearing {
    func clearAll() async {
        let store = WKWebsiteDataStore.default()
        await store.removeData(ofTypes: WKWebsiteDataStore.allWebsiteDataTypes(), modifiedSince: .distantPast)
    }
}
