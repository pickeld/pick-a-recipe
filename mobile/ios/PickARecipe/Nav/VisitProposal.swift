import Foundation

/// `action` in the `visitProposed` payload (contracts/bridge-contract.json).
enum VisitAction: String, Sendable, CaseIterable {
    /// A new screen, or whatever the route's presentation shows.
    case advance
    /// The proposing page's own screen shows the path instead.
    case replace
    /// Bridge level 2: the top screen goes, or the path replaces a lone screen. Pages
    /// send it only to an app that advertises level 2 (`POP_SINCE` in navigation.ts).
    case pop
}

/// `app/visitProposed` from a page: `navigation.ts`'s `proposeVisit` posts
/// `{path, action}`, `path` origin-relative (a bridge path, not a route).
struct VisitProposal: Sendable, Equatable {
    let path: String
    let action: VisitAction

    init(path: String, action: VisitAction) {
        self.path = path
        self.action = action
    }

    /// Nil without a non-empty `path`. A missing or unknown `action` is `.advance`, as on
    /// Android: a newer action is gated on a level this build lacks, and the visit still
    /// shows something.
    init?(data: [String: Any]) {
        guard let path = data["path"] as? String, !path.isEmpty else { return nil }
        self.init(path: path, action: (data["action"] as? String).flatMap(VisitAction.init(rawValue:)) ?? .advance)
    }
}
