import XCTest
@testable import PickARecipe

/// ShellHost on the golden configuration with fake pages (plan section 6, item 4).
final class ShellHostTests: XCTestCase {
    /// Every `title_key` the golden configuration names, and every tab title, has English
    /// and Hebrew in the catalog (ADR gap 5).
    func testEveryTitleKeyResolvesInEnglishAndHebrew() throws {
        let configURL = try XCTUnwrap(Bundle(for: Self.self).url(forResource: "path-config", withExtension: "json"))
        let config = try XCTUnwrap(JSONSerialization.jsonObject(with: Data(contentsOf: configURL)) as? [String: Any])
        let rules = try XCTUnwrap(config["rules"] as? [[String: Any]])
        let keys = Set(rules.compactMap { ($0["properties"] as? [String: Any])?["title_key"] as? String })
        XCTAssertGreaterThanOrEqual(keys.count, 13)

        let catalogURL = URL(fileURLWithPath: #filePath).deletingLastPathComponent().deletingLastPathComponent()
            .appendingPathComponent("PickARecipe/Resources/Localizable.xcstrings")
        let catalog = try XCTUnwrap(JSONSerialization.jsonObject(with: Data(contentsOf: catalogURL)) as? [String: Any])
        let strings = try XCTUnwrap(catalog["strings"] as? [String: Any])
        for key in keys.union(["nav.extraction", "nav.library", "nav.planner", "nav.shopping", "nav.more"]) {
            let localizations = (strings[key] as? [String: Any])?["localizations"] as? [String: Any]
            for language in ["en", "he"] {
                let unit = (localizations?[language] as? [String: Any])?["stringUnit"] as? [String: Any]
                let value = unit?["value"] as? String ?? ""
                XCTAssertFalse(value.isEmpty, "\(key) has no \(language)")
                XCTAssertNotEqual(value, key, "\(key) in \(language) is the key itself")
            }
        }
    }
}
