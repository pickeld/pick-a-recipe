import Foundation

/// `par_presentation` in the served path configuration (contracts/parity.yaml).
enum Presentation: String, Sendable, CaseIterable {
    case push
    case replaceRoot = "replace_root"
    case modal
    case fullscreen
    case external
    case nativeAuth = "native_auth"
}

/// Everything the rules that match one route say about it.
struct RouteRule: Sendable, Equatable {
    var presentation: Presentation = .push
    var tab: String?
    var titleKey: String?
    var pullToRefresh = false
    var readOnly = false
}

/// A tab with a web root route, or a native root (`root` nil, the More tab).
struct TabSpec: Sendable, Equatable {
    let id: String
    let root: String?
}

/// The compiled path configuration, `GET /api/app/path-config?bridge=N`
/// (contracts/generated/path-config.json). Every rule whose pattern matches a route
/// contributes its properties, later rules winning, as on Android (nav/PathConfig.kt).
struct PathConfig: Sendable {
    enum ParseError: Error, Equatable {
        case malformed(String)
        /// A `settings.schema` this build cannot read: the server is incompatible.
        case unknownSchema
    }

    /// The `settings.schema` this build reads. Any other is a breaking change (AGENTS.md).
    static let schema = 1
    /// The tab ids this build has screens for; any other tab is dropped.
    static let knownTabs: Set<String> = ["extract", "library", "planner", "shopping", "more"]

    private struct Rule: @unchecked Sendable {
        // NSRegularExpression is immutable and documented as thread safe.
        let patterns: [NSRegularExpression]
        let properties: [String: Any]
    }

    private let rules: [Rule]
    let tabs: [TabSpec]
    /// The bridge level the server compiled this document for.
    let bridge: Int
    let version: String?

    /// Throws on anything that is not a path configuration of the known schema.
    init(data: Data) throws {
        guard let root = try? JSONSerialization.jsonObject(with: data) as? [String: Any] else {
            throw ParseError.malformed("not a JSON object")
        }
        guard let settings = root["settings"] as? [String: Any] else { throw ParseError.malformed("no settings") }
        // A schema that is missing or not a number is as unreadable as a newer one.
        guard Self.integer(settings["schema"]) == Self.schema else { throw ParseError.unknownSchema }
        guard let bridge = Self.integer(settings["bridge"]), bridge >= 1 else { throw ParseError.malformed("bridge") }

        guard let rawRules = root["rules"] as? [Any] else { throw ParseError.malformed("no rules") }
        rules = try rawRules.map { element -> Rule in
            guard let rule = element as? [String: Any], let patterns = rule["patterns"] as? [Any],
                  let properties = rule["properties"] as? [String: Any] else { throw ParseError.malformed("rule") }
            let compiled = try patterns.map { pattern -> NSRegularExpression in
                guard let text = pattern as? String, let regex = try? NSRegularExpression(pattern: text) else {
                    throw ParseError.malformed("pattern")
                }
                return regex
            }
            return Rule(patterns: compiled, properties: properties)
        }

        guard let rawTabs = settings["tabs"] as? [Any] else { throw ParseError.malformed("no tabs") }
        tabs = try rawTabs.compactMap { element -> TabSpec? in
            guard let tab = element as? [String: Any], let id = tab["id"] as? String else { throw ParseError.malformed("tab") }
            guard Self.knownTabs.contains(id) else { return nil }
            if Self.isTrue(tab["native_root"]) { return TabSpec(id: id, root: nil) }
            guard let root = tab["root"] as? String, root.hasPrefix("/") else { throw ParseError.malformed("tab root") }
            return TabSpec(id: id, root: root)
        }
        guard !tabs.isEmpty else { throw ParseError.malformed("no known tabs") }
        self.bridge = bridge
        version = settings["version"] as? String
    }

    /// The merged rule for `route`, matched with its query and without its fragment.
    /// Only the `par_*` and shared keys are read: the Hotwire keys (`presentation`,
    /// `context`, `uri`, `modal_style`) are for Hotwire clients and say less.
    func rule(for route: String) -> RouteRule {
        let target = String(route.prefix { $0 != "#" })
        let range = NSRange(target.startIndex..., in: target)
        var merged: [String: Any] = [:]
        for rule in rules where rule.patterns.contains(where: { $0.firstMatch(in: target, range: range) != nil }) {
            merged.merge(rule.properties) { _, later in later }
        }
        var result = RouteRule()
        // An unknown presentation is a newer one gated on a level this build lacks.
        if let wire = merged["par_presentation"] as? String, let presentation = Presentation(rawValue: wire) {
            result.presentation = presentation
        }
        result.tab = (merged["tab"] as? String).flatMap { Self.knownTabs.contains($0) ? $0 : nil }
        result.titleKey = merged["title_key"] as? String
        result.pullToRefresh = Self.isTrue(merged["pull_to_refresh_enabled"])
        result.readOnly = Self.isTrue(merged["read_only"])
        return result
    }

    func root(of tab: String) -> String? { tabs.first { $0.id == tab }?.root }

    /// A JSON integer: a number, not a Boolean, with no fraction.
    static func integer(_ value: Any?) -> Int? {
        guard let number = value as? NSNumber, CFGetTypeID(number) != CFBooleanGetTypeID() else { return nil }
        let double = number.doubleValue
        guard double.isFinite, double.rounded() == double else { return nil }
        return Int(exactly: double)
    }

    /// A JSON `true`, not a number that bridges to one.
    static func isTrue(_ value: Any?) -> Bool {
        guard let number = value as? NSNumber else { return false }
        return CFGetTypeID(number) == CFBooleanGetTypeID() && number.boolValue
    }
}
