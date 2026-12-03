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
            && bridgeAPI.min >= 1 && bridgeAPI.min <= bridgeAPI.max
            && minAppBuild.ios >= 0 && minAppBuild.android >= 0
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
