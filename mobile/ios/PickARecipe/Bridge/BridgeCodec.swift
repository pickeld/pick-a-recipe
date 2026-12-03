import Foundation

/// `{id, component, event, data}` with `data.metadata.{url, v}`. Root events use the
/// reserved `app` component.
struct Envelope {
    let id: String
    let component: String
    let event: String
    let data: [String: Any]
    /// The page's URL as the page reported it, echoed in the reply.
    let url: String
    /// The page's bridge level. May be above this build's: never rejected for that.
    let v: Int

    func string(_ key: String) -> String? { data[key] as? String }
}

/// A script and the arguments it reads, for `callAsyncJavaScript(_:arguments:in:)`.
/// Values travel as arguments, never inside the source, so no page data is ever
/// parsed as JavaScript.
struct BridgeScript {
    let source: String
    let arguments: [String: Any]
}

/// Strict envelope decoding and reply building. `bridge.ts` posts the object itself
/// to `window.webkit.messageHandlers.par`, so the body is what WebKit made of it: a
/// dictionary, with numbers and Booleans both as `NSNumber`.
enum BridgeCodec {
    static let app = "app"
    static let receiveSource = "window.__par&&window.__par.receive(m)"
    static let emitSource = "window.__par&&window.__par.emit(n,d)"

    /// Only from the main frame of exactly the server's origin. Runs before the body is
    /// read, so nothing a frame or another origin posts is ever decoded.
    static func accepts(isMainFrame: Bool, origin: Origin?, server: Origin) -> Bool {
        isMainFrame && origin == server
    }

    /// Nil for anything that is not a well-formed envelope.
    static func decode(_ body: Any) -> Envelope? {
        guard let root = body as? [String: Any],
              let id = text(root["id"]), let component = text(root["component"]), let event = text(root["event"]),
              let data = root["data"] as? [String: Any], let metadata = data["metadata"] as? [String: Any],
              let url = metadata["url"] as? String, let v = level(metadata["v"]) else { return nil }
        return Envelope(id: id, component: component, event: event, data: data, url: url, v: v)
    }

    /// The one reply to `request`, echoing its id, component and event.
    static func reply(to request: Envelope, data: [String: Any], url: String, v: Int) -> [String: Any] {
        ["id": request.id, "component": request.component, "event": request.event,
         "data": withMetadata(data, url: url, v: v)]
    }

    /// The reply to a root `app` message: empty when handled, else `unsupported`.
    /// `bridge.ts` drops a reply nobody waits for, so every message gets one.
    static func rootReply(_ request: Envelope, handled: Bool, v: Int) -> [String: Any] {
        reply(to: request, data: handled ? [:] : ["error": "unsupported"], url: request.url, v: v)
    }

    static func receive(_ reply: [String: Any]) -> BridgeScript {
        BridgeScript(source: receiveSource, arguments: ["m": reply])
    }

    static func emit(_ event: String, data: [String: Any], url: String, v: Int) -> BridgeScript {
        BridgeScript(source: emitSource, arguments: ["n": event, "d": withMetadata(data, url: url, v: v)])
    }

    private static func withMetadata(_ data: [String: Any], url: String, v: Int) -> [String: Any] {
        var full = data
        full["metadata"] = ["url": url, "v": v]
        return full
    }

    /// A non-empty string.
    private static func text(_ value: Any?) -> String? {
        guard let string = value as? String, !string.isEmpty else { return nil }
        return string
    }

    /// An integer ≥ 1 that is a number, not a Boolean.
    private static func level(_ value: Any?) -> Int? {
        guard let number = value as? NSNumber, CFGetTypeID(number) != CFBooleanGetTypeID() else { return nil }
        let double = number.doubleValue
        guard double.isFinite, double >= 1, double.rounded() == double else { return nil }
        return Int(exactly: double)
    }
}
