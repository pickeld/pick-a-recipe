import Foundation
import Network

/// Apple TN3179: the only reliable sign that Local Network access is off is a
/// connection waiting with `unsatisfiedReason == .localNetworkDenied`. Refused,
/// failed or slow connections say nothing either way.
struct NWLocalNetworkProbe: LocalNetworkProbing {
    var timeout: Duration = .seconds(3)

    func isDenied(host: String, port: Int) async -> Bool {
        guard let port = UInt16(exactly: port).flatMap(NWEndpoint.Port.init(rawValue:)) else { return false }
        let connection = NWConnection(host: NWEndpoint.Host(host), port: port, using: .tcp)
        let verdicts = AsyncStream<Bool> { continuation in
            connection.stateUpdateHandler = { state in
                switch state {
                case .waiting:
                    continuation.yield(connection.currentPath?.unsatisfiedReason == .localNetworkDenied)
                case .ready, .failed, .cancelled:
                    continuation.yield(false)
                default:
                    return
                }
                continuation.finish()
            }
            continuation.onTermination = { _ in connection.cancel() }
            connection.start(queue: .global(qos: .userInitiated))
        }
        let timeout = timeout
        return await withTaskGroup(of: Bool.self) { group in
            group.addTask {
                for await denied in verdicts { return denied }
                return false
            }
            group.addTask {
                try? await Task.sleep(for: timeout)
                return false
            }
            let denied = await group.next() ?? false
            group.cancelAll()
            connection.cancel()
            return denied
        }
    }
}
