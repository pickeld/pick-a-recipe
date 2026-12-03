import XCTest
@testable import PickARecipe

/// Answers from a queue (nil is no answer) and records what was sent.
private actor FakeAuthClient: AuthHTTPClient {
    var replies: [AuthReply?] = []
    var requests: [URLRequest] = []
    var delay: Duration?

    func enqueue(_ status: Int, _ body: Data = Data(), retryAfter: String? = nil) {
        replies.append(AuthReply(status: status, retryAfter: retryAfter, body: body))
    }

    func enqueueSilence() { replies.append(nil) }
    func setDelay(_ value: Duration) { delay = value }

    func send(_ request: URLRequest, maxBodyBytes: Int) async throws -> AuthReply? {
        requests.append(request)
        let reply = replies.removeFirst()
        if let delay { try await Task.sleep(for: delay) }
        return reply.map { AuthReply(status: $0.status, retryAfter: $0.retryAfter, body: $0.body.prefix(maxBodyBytes + 1)) }
    }
}

private let base = "https://example.com/recipes"
private let pair = TokenPair(accessToken: "SYNTHETIC-access", refreshToken: "SYNTHETIC-refresh", expiresIn: 900,
                            accountID: "SYNTHETIC-account")
private let userAgent = "PickARecipeApp/7 (ios; bridge 1)"

final class AuthAPITests: XCTestCase {
    private let client = FakeAuthClient()
    private var api: AuthAPI { AuthAPI(userAgent: userAgent, deviceLabel: "Apple iPhone17,1", client: client) }

    private func json(_ text: String) -> Data { Data(text.utf8) }

    /// The last request: its path under the base, method, and JSON body.
    private func sent(_ path: String, method: String = "POST") async -> [String: String]? {
        guard let request = await client.requests.last else { XCTFail("nothing sent"); return nil }
        XCTAssertEqual(request.url?.path, "/recipes" + path)
        XCTAssertEqual(request.httpMethod, method)
        XCTAssertEqual(request.value(forHTTPHeaderField: "User-Agent"), userAgent)
        XCTAssertNil(request.value(forHTTPHeaderField: "Cookie"))
        if path != AuthAPI.mePath { XCTAssertNil(request.value(forHTTPHeaderField: "Authorization")) }
        return request.httpBody.flatMap { try? JSONSerialization.jsonObject(with: $0) as? [String: String] }
    }

    func testPasswordLoginPostsTheUntrimmedPassword() async throws {
        await client.enqueue(200, fixture("token-pair.v1"))
        let result = try await api.login(server: base, username: "ada", password: " pass word ")
        XCTAssertEqual(result, .success(pair))
        let body = await sent(AuthAPI.loginPath)
        XCTAssertEqual(body, ["username": "ada", "password": " pass word ", "platform": "ios",
                              "device_label": "Apple iPhone17,1"])
    }

    func testTokenRepliesFollowTheFixtureExactly() async throws {
        let malformed: [(String, Any?)] = [
            ("access_token", nil), ("refresh_token", nil), ("token_type", nil), ("expires_in", nil),
            ("access_token", ""), ("refresh_token", 7), ("token_type", "bearer"), ("expires_in", "900"),
            ("expires_in", 0), ("expires_in", -1), ("expires_in", 1.5), ("expires_in", true),
        ]
        for (key, value) in malformed {
            await client.enqueue(200, fixtureObject("token-pair.v1") { $0[key] = value })
            let result = try await api.exchange(server: base, code: "c", verifier: "v")
            XCTAssertEqual(result, .failure(.malformed), "\(key): \(String(describing: value))")
        }
        await client.enqueue(200, fixtureObject("token-pair.v1") { $0["scope"] = "extra" })
        await client.enqueue(200, json("<html>"))
        let extra = try await api.exchange(server: base, code: "c", verifier: "v")
        let html = try await api.exchange(server: base, code: "c", verifier: "v")
        XCTAssertEqual(extra, .success(pair))
        XCTAssertEqual(html, .failure(.malformed))
    }

    func testABodyMayFillSixtyFourKibibytesButNotPassThem() async throws {
        let unpadded = fixtureObject("token-pair.v1") { $0["pad"] = "" }.count
        for (size, expected) in [(65_536, AuthResult.success(pair)), (65_537, .failure(.malformed))] {
            let body = fixtureObject("token-pair.v1") { $0["pad"] = String(repeating: "x", count: size - unpadded) }
            XCTAssertEqual(body.count, size)
            await client.enqueue(200, body)
            let result = try await api.refresh(server: base, refreshToken: "r")
            XCTAssertEqual(result, expected, "\(size)")
        }
    }

    func testPasswordRejectionsAreTypedAndOnlyThrottlingShowsServerText() async throws {
        let cases: [(Int, String, String?, AuthError)] = [
            (401, #"{"error":"Invalid username or password"}"#, nil, .rejected(status: 401)),
            (409, #"{"error":"No account yet","setup_required":true}"#, nil, .rejected(status: 409, setupRequired: true)),
            (409, #"{"setup_required":1}"#, nil, .rejected(status: 409)),
            (429, #"{"error":"Too many attempts.‮ Wait."}"#, "30",
             .rejected(status: 429, serverText: "Too many attempts. Wait.", retryAfterSeconds: 30)),
            (429, #"{"error":"\#(String(repeating: "x", count: 300))"}"#, "+5",
             .rejected(status: 429, serverText: String(repeating: "x", count: 200))),
            (429, #"{"error":"Wait."}"#, "Wed, 21 Oct 2026 07:28:00 GMT", .rejected(status: 429, serverText: "Wait.")),
            (503, #"{"error":"Mobile auth is not configured"}"#, "0", .rejected(status: 503)),
            (307, "", nil, .rejected(status: 307)),
        ]
        for (status, body, retryAfter, expected) in cases {
            await client.enqueue(status, json(body), retryAfter: retryAfter)
            let result = try await api.login(server: base, username: "ada", password: "pw")
            XCTAssertEqual(result, .failure(expected), body)
        }
        await client.enqueueSilence()
        let silent = try await api.login(server: base, username: "ada", password: "pw")
        XCTAssertEqual(silent, .failure(.transport))
        let count = await client.requests.count
        XCTAssertEqual(count, cases.count + 1, "a credential is sent once per call")
    }

    func testExchangeAndRefreshBodies() async throws {
        await client.enqueue(200, fixture("token-pair.v1"))
        _ = try await api.exchange(server: base, code: "SYNTHETIC-code", verifier: "SYNTHETIC-verifier")
        let exchange = await sent(AuthAPI.tokenPath)
        XCTAssertEqual(exchange, ["code": "SYNTHETIC-code", "code_verifier": "SYNTHETIC-verifier", "platform": "ios",
                                  "device_label": "Apple iPhone17,1"])
        await client.enqueue(401, json(#"{"error":"Invalid or expired refresh token"}"#))
        let refresh = try await api.refresh(server: base, refreshToken: "SYNTHETIC-refresh")
        XCTAssertEqual(refresh, .failure(.rejected(status: 401)))
        let body = await sent(AuthAPI.refreshPath)
        XCTAssertEqual(body, ["refresh_token": "SYNTHETIC-refresh"])
    }

    func testLoginURLSendsTheChallengeAndReadsTheFixture() async throws {
        await client.enqueue(200, fixture("login-url.v1"))
        let result = try await api.loginURL(server: base, challenge: "E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM")
        let object = try JSONSerialization.jsonObject(with: fixture("login-url.v1")) as! [String: String]
        XCTAssertEqual(result, .success(LoginURL(authURL: URL(string: object["auth_url"]!)!, state: object["state"]!)))
        _ = await sent(AuthAPI.loginURLPath, method: "GET")
        let last = await client.requests.last
        let url = try XCTUnwrap(last?.url)
        let query = URLComponents(url: url, resolvingAgainstBaseURL: false)?.queryItems ?? []
        XCTAssertEqual(query.map(\.name), ["redirect", "code_challenge", "code_challenge_method"])
        XCTAssertEqual(query.map(\.value), ["par://auth/callback", "E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM", "S256"])
    }

    func testLoginURLOpensNothingUnsafe() async throws {
        let cases: [(Data, Int, AuthError)] = [
            (fixtureObject("login-url.v1") { $0["code_challenge_method"] = nil }, 200, .pkceUnsupported),
            (fixtureObject("login-url.v1") { $0["code_challenge_method"] = "plain" }, 200, .pkceUnsupported),
            (fixtureObject("login-url.v1") { $0["auth_url"] = "https://user@idp.example.test/authorize" }, 200, .malformed),
            (fixtureObject("login-url.v1") { $0["auth_url"] = "https://idp.example.test/authorize#x" }, 200, .malformed),
            (fixtureObject("login-url.v1") { $0["auth_url"] = "https://idp.example.test/authorize#" }, 200, .malformed),
            (fixtureObject("login-url.v1") { $0["auth_url"] = "javascript:alert(1)" }, 200, .malformed),
            (fixtureObject("login-url.v1") { $0["auth_url"] = "/authorize" }, 200, .malformed),
            (fixtureObject("login-url.v1") { $0["auth_url"] = "par://auth/callback" }, 200, .malformed),
            (fixtureObject("login-url.v1") { $0["state"] = "" }, 200, .malformed),
            (json("<html>"), 200, .malformed),
            (json(#"{"error":"Single sign-on is not configured on this server."}"#), 503, .rejected(status: 503)),
        ]
        for (body, status, expected) in cases {
            await client.enqueue(status, body)
            let result = try await api.loginURL(server: base, challenge: "challenge")
            XCTAssertEqual(result, .failure(expected), String(decoding: body, as: UTF8.self))
        }
    }

    func testLogoutPostsTheRefreshTokenAndGivesUpAtTheDeadline() async throws {
        await client.enqueue(204)
        await client.enqueue(404)
        await client.enqueueSilence()
        let ended = try await api.logout(server: base, refreshToken: "SYNTHETIC-refresh")
        XCTAssertNil(ended)
        let body = await sent(AuthAPI.logoutPath)
        XCTAssertEqual(body, ["refresh_token": "SYNTHETIC-refresh"])
        let missing = try await api.logout(server: base, refreshToken: "r")
        let silent = try await api.logout(server: base, refreshToken: "r")
        XCTAssertEqual(missing, .rejected(status: 404))
        XCTAssertEqual(silent, .transport)

        await client.enqueue(204)
        await client.setDelay(.seconds(10))
        var slow = api
        slow.logoutDeadline = .milliseconds(200)
        let started = ContinuousClock.now
        let late = try await slow.logout(server: base, refreshToken: "r")
        XCTAssertEqual(late, .transport)
        XCTAssertLessThan(ContinuousClock.now - started, .seconds(5))
    }

    func testMeCarriesTheBearerAndReadsTheIdentity() async throws {
        await client.enqueue(200, json(#"{"username":"ada","is_admin":false,"extra":1}"#))
        let identity = try await api.me(server: base, accessToken: "SYNTHETIC-access")
        XCTAssertEqual(identity, .success(MobileIdentity(username: "ada", isAdmin: false)))
        _ = await sent(AuthAPI.mePath, method: "GET")
        let bearer = await client.requests.last?.value(forHTTPHeaderField: "Authorization")
        XCTAssertEqual(bearer, "Bearer SYNTHETIC-access")
        for body in [#"{"username":"ada","is_admin":"false"}"#, #"{"username":"ada"}"#, #"{"username":"","is_admin":true}"#,
                     "<html>"] {
            await client.enqueue(200, json(body))
            let result = try await api.me(server: base, accessToken: "a")
            XCTAssertEqual(result, .failure(.malformed), body)
        }
        await client.enqueue(401)
        let refused = try await api.me(server: base, accessToken: "a")
        XCTAssertEqual(refused, .failure(.rejected(status: 401)))
    }

    /// Android's deviceLabel cases.
    func testDeviceLabelIsCleanedAsTheServerCleansIt() {
        XCTAssertEqual(AuthAPI.clean("  Goo\u{0000}gle\u{200E} Pixel 9\n ", max: 64), "Google Pixel 9")
        XCTAssertEqual(AuthAPI.clean(String(repeating: "A", count: 70), max: 64), String(repeating: "A", count: 64))
        XCTAssertEqual(AuthAPI.clean(String(repeating: "🍳", count: 70), max: 64), String(repeating: "🍳", count: 64))
        XCTAssertEqual(AuthAPI.clean(String(repeating: "x", count: 63) + " y", max: 64), String(repeating: "x", count: 63))
        XCTAssertNil(AuthAPI.clean(" \u{200F} ", max: 64))
        XCTAssertEqual(AuthAPI.deviceLabel(model: "iPhone17,1"), "Apple iPhone17,1")
        XCTAssertNotNil(AuthAPI.currentModel())
    }
}
