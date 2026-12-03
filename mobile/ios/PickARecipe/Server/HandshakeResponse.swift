import Foundation

/// `GET /api/app/handshake`, schema 1. Unknown keys are ignored, so a server can add
/// fields without breaking apps already in the store.
struct HandshakeResponse: Decodable, Sendable, Equatable {
    struct Levels: Decodable, Sendable, Equatable {
        let min: Int
        let max: Int
    }

    struct AppBuilds: Decodable, Sendable, Equatable {
        let ios: Int
        let android: Int
    }

    let schema: Int
    /// Opaque: compared for equality, never parsed.
    let webBuild: String
    let bridgeAPI: Levels
    let minAppBuild: AppBuilds
    /// Opaque: compared for equality, never parsed.
    let pathConfigVersion: String
    let features: [String: JSONValue]

    enum CodingKeys: String, CodingKey {
        case schema, features
        case webBuild = "web_build"
        case bridgeAPI = "bridge_api"
        case minAppBuild = "min_app_build"
        case pathConfigVersion = "path_config_version"
    }

    /// Bounds JSON alone cannot express.
    var isValid: Bool {
        schema == 1 && !webBuild.isEmpty && !pathConfigVersion.isEmpty
            && bridgeAPI.min >= 0 && bridgeAPI.min <= bridgeAPI.max
            && minAppBuild.ios >= 0 && minAppBuild.android >= 0
    }
}

/// The handshake's sign-in flags. `mobile_auth` gates both methods; `local_auth` and
/// `oidc` choose which appear. Only a JSON `true` turns one on, as on Android, so a
/// string or a number from a later server reads as off.
struct AuthOptions: Sendable, Equatable {
    let mobileAuth: Bool
    let localAuth: Bool
    let oidc: Bool

    init(mobileAuth: Bool, localAuth: Bool, oidc: Bool) {
        self.mobileAuth = mobileAuth
        self.localAuth = localAuth
        self.oidc = oidc
    }

    init(features: [String: JSONValue]) {
        self.init(mobileAuth: features["mobile_auth"] == .bool(true), localAuth: features["local_auth"] == .bool(true),
                  oidc: features["oidc"] == .bool(true))
    }
}

/// Any JSON value, so a feature a later server adds survives decoding whatever its type.
enum JSONValue: Decodable, Sendable, Equatable {
    case null
    case bool(Bool)
    case number(Double)
    case string(String)
    case array([JSONValue])
    case object([String: JSONValue])

    init(from decoder: any Decoder) throws {
        let container = try decoder.singleValueContainer()
        if container.decodeNil() {
            self = .null
        } else if let value = try? container.decode(Bool.self) {
            self = .bool(value)
        } else if let value = try? container.decode(Double.self) {
            self = .number(value)
        } else if let value = try? container.decode(String.self) {
            self = .string(value)
        } else if let value = try? container.decode([JSONValue].self) {
            self = .array(value)
        } else {
            self = .object(try container.decode([String: JSONValue].self))
        }
    }
}
