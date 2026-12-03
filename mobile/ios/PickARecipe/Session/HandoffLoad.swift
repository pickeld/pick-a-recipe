import Foundation

/// A main-frame load the session gate hands the WebView. Only a load built from a code
/// this app just minted carries `X-PAR-Handoff` (AGENTS.md, "WebView session"): a page
/// cannot add that header to a navigation, so a link to someone else's code loads
/// without it and the server refuses it.
struct HandoffLoad: Sendable, Equatable {
    static let header = "X-PAR-Handoff"
    static let path = "/auth/app-session"

    let url: URL
    /// True only for the caller that minted the code.
    let isMintOwner: Bool
    /// The URLs this load may finish on: the server redirects a handoff to `safeNext(next)`.
    let landings: Set<String>

    private init(url: URL, isMintOwner: Bool, landings: Set<String>) {
        self.url = url
        self.isMintOwner = isMintOwner
        self.landings = landings
    }

    /// `/auth/app-session?code=…&next=…` for a code WebSessionGate just minted. Its only caller.
    static func minted(server: String, code: String, next: String) -> HandoffLoad? {
        guard let url = ServerURL.url(path + "?code=" + encode(code) + "&next=" + encode(next), under: server) else {
            return nil
        }
        return HandoffLoad(url: url, isMintOwner: true,
                           landings: [server + next, server + ContentPath.safeNext(next)])
    }

    /// `next` reloaded as it is, for a caller that joined another's mint.
    static func plain(server: String, next: String) -> HandoffLoad? {
        ServerURL.url(next, under: server).map { HandoffLoad(url: $0, isMintOwner: false, landings: [server + next]) }
    }

    /// The only place `X-PAR-Handoff` is ever written.
    var request: URLRequest {
        var request = URLRequest(url: url)
        if isMintOwner { request.setValue("1", forHTTPHeaderField: Self.header) }
        return request
    }

    /// Unreserved characters only: `+`, `&` or `=` left bare would be read as the query's own.
    private static func encode(_ value: String) -> String {
        var allowed = CharacterSet(charactersIn: "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789")
        allowed.insert(charactersIn: "-._~")
        return value.addingPercentEncoding(withAllowedCharacters: allowed) ?? ""
    }
}
