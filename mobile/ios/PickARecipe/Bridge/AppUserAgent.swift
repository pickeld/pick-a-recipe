import Foundation

/// The app's user-agent token (AGENTS.md wire rules), appended to WebKit's own.
enum AppUserAgent {
    /// WebKit's `applicationNameForUserAgent` default on iPhone. Kept: pages and
    /// libraries read `Mobile/` to tell a phone from an iPad in desktop mode.
    static let webKitDefault = "Mobile/15E148"

    /// `PickARecipeApp/<build> (ios; bridge <N>)`; `build` is CFBundleVersion.
    static func token(build: Int, bridge: Int) -> String { "PickARecipeApp/\(build) (ios; bridge \(bridge))" }

    /// The `applicationNameForUserAgent` value: WebKit's default, one space, our token.
    static func applicationName(default stock: String?, build: Int, bridge: Int) -> String {
        let base = stock?.trimmingCharacters(in: .whitespaces) ?? ""
        return (base.isEmpty ? webKitDefault : base) + " " + token(build: build, bridge: bridge)
    }
}
