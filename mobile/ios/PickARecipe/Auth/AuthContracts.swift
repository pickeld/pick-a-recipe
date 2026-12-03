import Foundation

/// An access/refresh pair, contracts/fixtures/token-pair.v1.json. Opaque: never decoded
/// as a JWT, and never printed, so a log line or a crash report cannot leak it.
struct TokenPair: Codable, Sendable, Equatable, CustomStringConvertible, CustomDebugStringConvertible,
    CustomReflectable {
    let accessToken: String
    let refreshToken: String
    /// Seconds the access token lives, as issued. Kept so the store round-trips the wire shape.
    let expiresIn: Int
    /// The server's stable, opaque id for the account, compared only for equality. Nil
    /// from a server older than #204, which the app treats as an unknown account.
    let accountID: String?

    enum CodingKeys: String, CodingKey {
        case accessToken = "access_token", refreshToken = "refresh_token"
        case tokenType = "token_type", expiresIn = "expires_in", accountID = "account_id"
    }

    init(accessToken: String, refreshToken: String, expiresIn: Int, accountID: String? = nil) {
        self.accessToken = accessToken
        self.refreshToken = refreshToken
        self.expiresIn = expiresIn
        self.accountID = accountID
    }

    /// Unknown keys are ignored; anything else the contract does not promise is refused.
    init(from decoder: any Decoder) throws {
        let container = try decoder.container(keyedBy: CodingKeys.self)
        accessToken = try container.decode(String.self, forKey: .accessToken)
        refreshToken = try container.decode(String.self, forKey: .refreshToken)
        expiresIn = try container.decode(Int.self, forKey: .expiresIn)
        let tokenType = try container.decode(String.self, forKey: .tokenType)
        // Optional: a missing or empty id is unknown, never an error.
        let account = try container.decodeIfPresent(String.self, forKey: .accountID)
        accountID = account?.isEmpty == false ? account : nil
        guard !accessToken.isEmpty, !refreshToken.isEmpty, tokenType == "Bearer", expiresIn > 0 else {
            throw DecodingError.dataCorrupted(.init(codingPath: [], debugDescription: "not a token pair"))
        }
    }

    func encode(to encoder: any Encoder) throws {
        var container = encoder.container(keyedBy: CodingKeys.self)
        try container.encode(accessToken, forKey: .accessToken)
        try container.encode(refreshToken, forKey: .refreshToken)
        try container.encode("Bearer", forKey: .tokenType)
        try container.encode(expiresIn, forKey: .expiresIn)
        try container.encodeIfPresent(accountID, forKey: .accountID)
    }

    var description: String { "TokenPair(***)" }
    var debugDescription: String { description }
    var customMirror: Mirror { Mirror(self, children: []) }
}

/// A pair and the canonical base URL, subpath included, of the server that issued it.
/// The pair is only ever sent back to that base.
struct Session: Codable, Sendable, Equatable, CustomStringConvertible {
    let server: String
    let pair: TokenPair
    /// Random, minted when a sign-in is installed and kept across its rotations, so a
    /// pair another process stored for a different sign-in is never taken for a rotation.
    let signInID: String

    enum CodingKeys: String, CodingKey { case server, pair, signInID = "sign_in_id" }

    init(server: String, pair: TokenPair, signInID: String = UUID().uuidString) {
        self.server = server
        self.pair = pair
        self.signInID = signInID
    }

    /// The signed-in account, or nil when the server did not say.
    var accountID: String? { pair.accountID }

    var description: String { "Session(server: \(server), pair: \(pair))" }
}

/// A browser sign-in that was started and has not come back yet. Saved before the
/// browser opens, since iOS may end the app while the browser is in front.
struct PendingSignIn: Codable, Sendable, Equatable, CustomStringConvertible, CustomDebugStringConvertible,
    CustomReflectable {
    /// How long a browser sign-in may take before its callback is refused.
    static let lifetime: TimeInterval = 10 * 60

    let server: String
    let state: String
    let verifier: String
    let createdAt: Date

    /// Also true for a record from the future, so a clock set back cannot keep one alive.
    func isExpired(at now: Date) -> Bool {
        let age = now.timeIntervalSince(createdAt)
        return age < 0 || age >= Self.lifetime
    }

    var description: String { "PendingSignIn(server: \(server), createdAt: \(createdAt))" }
    var debugDescription: String { description }
    /// `dump()` walks stored properties, so the verifier and state are left out here too.
    var customMirror: Mirror { Mirror(self, children: ["server": server, "createdAt": createdAt]) }
}

/// A login-url reply whose server acknowledged the S256 challenge
/// (contracts/fixtures/login-url.v1.json).
struct LoginURL: Sendable, Equatable {
    let authURL: URL
    let state: String
}

/// GET /api/mobile/me.
struct MobileIdentity: Decodable, Sendable, Equatable {
    let username: String
    let isAdmin: Bool

    enum CodingKeys: String, CodingKey { case username, isAdmin = "is_admin" }
}

/// Why an auth call produced nothing usable.
enum AuthError: Error, Sendable, Equatable {
    /// The server answered `status`. Only a password 429 carries `serverText`, bounded,
    /// for the UI to show as it is, and `retryAfterSeconds`; only a password 409 sets
    /// `setupRequired`.
    case rejected(status: Int, serverText: String? = nil, retryAfterSeconds: Int? = nil, setupRequired: Bool = false)
    /// No answer: DNS, TLS, timeout, reset, or the logout deadline.
    case transport
    /// A 200 that is not what the contract says, or a body over the size limit.
    case malformed
    /// login-url without `code_challenge_method: "S256"`: an older server. Open nothing.
    case pkceUnsupported
}

typealias AuthResult<Value> = Result<Value, AuthError>
