import CryptoKit
import Foundation
import os

/// One answer from the path-config endpoint. `body` holds at most `limit + 1` bytes.
struct PathConfigReply: Sendable, Equatable {
    let status: Int
    let etag: String?
    let body: Data
}

protocol PathConfigFetching: Sendable {
    /// Nil when nothing answered. Throws only `CancellationError`.
    func fetch(_ request: URLRequest, limit: Int) async throws -> PathConfigReply?
}

/// What `load` found.
enum PathConfigLoad: Sendable {
    case ready(PathConfig)
    /// The server serves a `settings.schema` this build cannot read: a breaking change
    /// only a newer app understands. Never papered over with older rules.
    case incompatible
}

/// The server's path configuration, cached per server with its ETag. A 304 uses the
/// cache; a failure of any kind (503, offline, a redirect, a malformed body) falls back
/// to the cache, then to the copy bundled with the app, so the shell always has tabs.
actor PathConfigLoader {
    static let path = "/api/app/path-config"
    /// The golden document is about 5 KiB.
    static let maxBodyBytes = 256 * 1024

    private struct Cached: Codable {
        let server: String
        let etag: String?
        let body: Data
    }

    private static let log = Logger(subsystem: "com.pickel.pickarecipe", category: "path-config")
    private let directory: URL
    private let bundled: PathConfig
    private let userAgent: String
    private let client: any PathConfigFetching

    init(directory: URL, bundled: PathConfig, userAgent: String,
         client: any PathConfigFetching = URLSessionPathConfigClient()) {
        self.directory = directory
        self.bundled = bundled
        self.userAgent = userAgent
        self.client = client
    }

    /// The bundled `path-configuration.json`, compiled at the level in `.bridge-level`.
    static func bundledConfig(in bundle: Bundle = .main) throws -> PathConfig {
        guard let url = bundle.url(forResource: "path-configuration", withExtension: "json") else {
            throw PathConfig.ParseError.malformed("no bundled path configuration")
        }
        return try PathConfig(data: Data(contentsOf: url))
    }

    /// The configuration for `server` at `bridge`, the level this app negotiated. A
    /// server may serve a lower level than asked (an older server), never a higher one.
    /// The fallbacks cover only an unavailable or malformed answer; a served schema this
    /// build cannot read is `.incompatible`, whatever is cached.
    func load(server: String, bridge: Int) async -> PathConfigLoad {
        let cached = readCache(server: server, bridge: bridge)
        let fallback = PathConfigLoad.ready(cached?.config ?? bundled)
        guard let request = request(server: server, bridge: bridge, etag: cached?.etag) else { return fallback }
        let reply: PathConfigReply?
        do {
            reply = try await client.fetch(request, limit: Self.maxBodyBytes)
        } catch {
            return fallback
        }
        switch reply?.status {
        case 200?:
            guard let reply, reply.body.count <= Self.maxBodyBytes else { break }
            let config: PathConfig
            do {
                config = try PathConfig(data: reply.body)
            } catch PathConfig.ParseError.unknownSchema {
                Self.log.info("path config has a schema this build cannot read")
                return .incompatible
            } catch {
                break
            }
            guard config.bridge <= bridge else { break }
            writeCache(Cached(server: server, etag: reply.etag, body: reply.body))
            return .ready(config)
        case 304?:
            if let cached { return .ready(cached.config) }
        default:
            break
        }
        Self.log.info("path config unavailable (\(reply?.status ?? -1)); using a fallback")
        return fallback
    }

    /// `bridge` is always sent, so the server never guesses the level.
    private func request(server: String, bridge: Int, etag: String?) -> URLRequest? {
        guard let url = ServerURL.url(Self.path, under: server),
              var components = URLComponents(url: url, resolvingAgainstBaseURL: false) else { return nil }
        components.queryItems = [URLQueryItem(name: "bridge", value: String(bridge))]
        guard let full = components.url else { return nil }
        var request = URLRequest(url: full)
        request.setValue("application/json", forHTTPHeaderField: "Accept")
        request.setValue(userAgent, forHTTPHeaderField: "User-Agent")
        if let etag { request.setValue(etag, forHTTPHeaderField: "If-None-Match") }
        return request
    }

    // MARK: - Cache

    private func file(for server: String) -> URL {
        let digest = SHA256.hash(data: Data(server.utf8)).map { String(format: "%02x", $0) }.joined()
        return directory.appendingPathComponent("path-config-\(digest).json")
    }

    /// Only a copy that still parses, for this server, at a level this app speaks.
    private func readCache(server: String, bridge: Int) -> (etag: String?, config: PathConfig)? {
        guard let data = try? Data(contentsOf: file(for: server)),
              let entry = try? JSONDecoder().decode(Cached.self, from: data), entry.server == server,
              let config = try? PathConfig(data: entry.body), config.bridge <= bridge else { return nil }
        return (entry.etag, config)
    }

    /// Atomic, so a crash mid-write leaves the old copy. A failed write keeps the older
    /// copy or the bundled one working; the next load retries.
    private func writeCache(_ entry: Cached) {
        do {
            try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
            try JSONEncoder().encode(entry).write(to: file(for: entry.server), options: .atomic)
        } catch {
            Self.log.info("path config cache not written")
        }
    }
}

/// No cookies, cache or stored credentials, and no redirects: a redirect answers as
/// its own 3xx, which falls back like any other failure.
final class URLSessionPathConfigClient: PathConfigFetching {
    private let session: URLSession

    init() {
        let configuration = URLSessionConfiguration.ephemeral
        configuration.requestCachePolicy = .reloadIgnoringLocalAndRemoteCacheData
        configuration.urlCache = nil
        configuration.httpCookieStorage = nil
        configuration.httpShouldSetCookies = false
        configuration.urlCredentialStorage = nil
        configuration.waitsForConnectivity = false
        configuration.timeoutIntervalForRequest = 5
        configuration.timeoutIntervalForResource = 10
        session = URLSession(configuration: configuration)
    }

    func fetch(_ request: URLRequest, limit: Int) async throws -> PathConfigReply? {
        do {
            let (bytes, response) = try await session.bytes(for: request, delegate: RefuseRedirects())
            defer { bytes.task.cancel() }
            guard let http = response as? HTTPURLResponse else { return nil }
            var body = Data()
            if http.statusCode == 200 {
                // Never more than one byte past the limit is read.
                for try await byte in bytes {
                    body.append(byte)
                    if body.count > limit { break }
                }
            }
            return PathConfigReply(status: http.statusCode, etag: http.value(forHTTPHeaderField: "ETag"), body: body)
        } catch {
            if (error as? URLError)?.code == .cancelled || Task.isCancelled { throw CancellationError() }
            return nil
        }
    }
}
