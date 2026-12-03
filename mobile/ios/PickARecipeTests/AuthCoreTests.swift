import XCTest
@testable import PickARecipe

/// A file from contracts/fixtures, bundled by project.yml.
func fixture(_ name: String) -> Data {
    guard let url = Bundle(for: AuthCoreTests.self).url(forResource: name, withExtension: "json"),
          let data = try? Data(contentsOf: url) else { fatalError("\(name).json is not bundled") }
    return data
}

/// The fixture as a JSON object, edited, re-encoded with sorted keys.
func fixtureObject(_ name: String, _ edit: (inout [String: Any]) -> Void = { _ in }) -> Data {
    var json = try! JSONSerialization.jsonObject(with: fixture(name)) as! [String: Any]
    edit(&json)
    return try! JSONSerialization.data(withJSONObject: json, options: .sortedKeys)
}

final class AuthCoreTests: XCTestCase {
    /// The vectors Android's CallbackVectors.kt runs.
    func testCallbackVectors() throws {
        let rows = try XCTUnwrap(JSONSerialization.jsonObject(with: fixture("auth-callback.v1")) as? [[String: Any]])
        XCTAssertEqual(rows.count, 27)
        for row in rows {
            let uri = try XCTUnwrap(row["uri"] as? String)
            var expected: AuthCallback?
            if let expect = row["expect"] as? [String: Any] {
                let state = expect["state"] as? String
                if expect["kind"] as? String == "code" {
                    expected = .code(try XCTUnwrap(expect["code"] as? String), state: try XCTUnwrap(state))
                } else {
                    expected = .error(try XCTUnwrap(expect["error"] as? String), state: state)
                }
            }
            XCTAssertEqual(AuthCallback.parse(uri), expected, uri)
        }
    }

    func testCallbackDecodingAndRedaction() {
        XCTAssertEqual(AuthCallback.parse("par://auth/callback?code=a+b&state=s&extra"), .code("a b", state: "s"))
        XCTAssertEqual(AuthCallback.parse("par://auth/callback?code=%E2%82%AC&state=s"), .code("€", state: "s"))
        XCTAssertNil(AuthCallback.parse("par://auth/callback?code=%FF&state=s"))
        XCTAssertNil(AuthCallback.parse("par://auth/callback?code=c d&state=s"))
        XCTAssertNil(AuthCallback.parse("par:auth/callback?code=c&state=s"))
        XCTAssertEqual(AuthCallback.parse("par://auth/callback")?.state, nil)
        XCTAssertEqual(String(describing: AuthCallback.code("SYNTHETIC-code", state: "s")), "code(***)")
    }

    func testVerifierIsFreshUnpaddedBase64URL() {
        let verifier = PKCE.makeVerifier()
        XCTAssertNotNil(verifier.wholeMatch(of: /[A-Za-z0-9_-]{43}/), verifier)
        XCTAssertNotEqual(verifier, PKCE.makeVerifier())
    }

    func testChallengeMatchesRFC7636AppendixB() {
        XCTAssertEqual(PKCE.challenge(for: "dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk"),
                       "E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM")
    }

    func testTokenPairReadsTheFixtureAndRoundTrips() throws {
        let pair = try JSONDecoder().decode(TokenPair.self, from: fixture("token-pair.v1"))
        XCTAssertEqual(pair, TokenPair(accessToken: "SYNTHETIC-access", refreshToken: "SYNTHETIC-refresh", expiresIn: 900,
                                       accountID: "SYNTHETIC-account"))
        XCTAssertEqual(try JSONDecoder().decode(TokenPair.self, from: JSONEncoder().encode(pair)), pair)
        let session = Session(server: "https://example.com", pair: pair)
        XCTAssertEqual(try JSONDecoder().decode(Session.self, from: JSONEncoder().encode(session)).accountID, "SYNTHETIC-account")
    }

    /// A server older than #204 sends no account_id; a stored session from an older build has none either.
    func testMissingOrEmptyAccountIDIsUnknown() throws {
        let missing = fixtureObject("token-pair.v1") { $0["account_id"] = nil }
        let empty = fixtureObject("token-pair.v1") { $0["account_id"] = "" }
        for data in [missing, empty] {
            let pair = try JSONDecoder().decode(TokenPair.self, from: data)
            XCTAssertNil(pair.accountID)
            XCTAssertFalse(String(decoding: try JSONEncoder().encode(pair), as: UTF8.self).contains("account_id"))
        }
        XCTAssertThrowsError(try JSONDecoder().decode(TokenPair.self, from: fixtureObject("token-pair.v1") { $0["account_id"] = 7 }))
    }

    func testCredentialsNeverPrint() {
        let pair = TokenPair(accessToken: "SYNTHETIC-access", refreshToken: "SYNTHETIC-refresh", expiresIn: 900)
        let pending = PendingSignIn(server: "https://example.com", state: "SYNTHETIC-state",
                                    verifier: "SYNTHETIC-verifier", createdAt: Date())
        let callbacks: [AuthCallback] = [.code("SYNTHETIC-code", state: "SYNTHETIC-state"),
                                         .error("access_denied", state: "SYNTHETIC-state")]
        var dumped = ""
        dump(Session(server: "https://example.com", pair: pair), to: &dumped)
        dump(pending, to: &dumped)
        dump(callbacks, to: &dumped)
        let printed = [String(describing: pair), String(reflecting: pair), String(describing: Session(server: "s", pair: pair)),
                       dumped, String(describing: pending), String(reflecting: pending)]
            + callbacks.flatMap { [String(describing: $0), String(reflecting: $0)] }
        for text in printed {
            XCTAssertFalse(text.contains("SYNTHETIC"), text)
        }
    }

    func testPendingExpiry() {
        let created = Date(timeIntervalSince1970: 1_000_000)
        let pending = PendingSignIn(server: "https://example.com", state: "s", verifier: "v", createdAt: created)
        for (offset, expired) in [(-1.0, true), (0, false), (599.9, false), (600, true), (3600, true)] {
            XCTAssertEqual(pending.isExpired(at: created.addingTimeInterval(offset)), expired, "\(offset)")
        }
    }
}
