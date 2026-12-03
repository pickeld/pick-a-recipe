import Foundation
import WebKit

/// Gets the envelopes `ParMessageHandler` accepted. AppWebPage is the only one.
@MainActor
protocol ParMessageReceiver: AnyObject {
    func received(_ envelope: Envelope)
}

extension Origin {
    /// `WKSecurityOrigin` reports port 0 for the scheme's default. WebKit's types are
    /// main-actor isolated, so this initializer is too.
    @MainActor
    init?(securityOrigin: WKSecurityOrigin) {
        self.init(scheme: securityOrigin.`protocol`, host: securityOrigin.host, port: securityOrigin.port)
    }
}

/// The `par` script message handler (AGENTS.md wire rules). `WKUserContentController`
/// retains it strongly, so it holds its receiver weakly: the handler is the weak proxy
/// that keeps the controller from retaining the page that owns the WebView.
@MainActor
final class ParMessageHandler: NSObject, WKScriptMessageHandler {
    let server: Origin
    weak var receiver: (any ParMessageReceiver)?

    init(server: Origin) {
        self.server = server
    }

    /// Main frame, then the exact origin, then the body: anything else is dropped unread (#155).
    func userContentController(_ userContentController: WKUserContentController, didReceive message: WKScriptMessage) {
        let frame = message.frameInfo
        guard Self.accepts(isMainFrame: frame.isMainFrame, origin: Origin(securityOrigin: frame.securityOrigin),
                           server: server),
              let envelope = BridgeCodec.decode(message.body) else { return }
        receiver?.received(envelope)
    }

    nonisolated static func accepts(isMainFrame: Bool, origin: Origin?, server: Origin) -> Bool {
        BridgeCodec.accepts(isMainFrame: isMainFrame, origin: origin, server: server)
    }
}
