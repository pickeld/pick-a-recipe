import Foundation

/// The bridge levels this build speaks: `api_level` in contracts/bridge-contract.json.
/// Raised to `1...2` (with `.bridge-level`) only once every level-2 handler has shipped
/// on iOS; until then the web keeps its own UI for level-2 components.
enum AppBridge {
    static let levels: ClosedRange<Int> = 1...1
}
