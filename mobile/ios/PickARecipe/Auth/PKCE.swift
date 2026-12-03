import CryptoKit
import Foundation
import Security

/// RFC 7636 with S256, as the Android app does it (auth/Pkce.kt).
enum PKCE {
    /// 32 random bytes, which encode to 43 characters: the shortest verifier allowed.
    static func makeVerifier() -> String {
        var bytes = [UInt8](repeating: 0, count: 32)
        let status = SecRandomCopyBytes(kSecRandomDefault, bytes.count, &bytes)
        // A system RNG that fails is not something sign-in can work around.
        precondition(status == errSecSuccess, "SecRandomCopyBytes failed: \(status)")
        return base64URL(Data(bytes))
    }

    /// The challenge the server stores for `verifier`: SHA-256 of its ASCII bytes.
    static func challenge(for verifier: String) -> String {
        base64URL(Data(SHA256.hash(data: Data(verifier.utf8))))
    }

    /// Unpadded base64url.
    static func base64URL(_ data: Data) -> String {
        data.base64EncodedString().replacingOccurrences(of: "+", with: "-")
            .replacingOccurrences(of: "/", with: "_").replacingOccurrences(of: "=", with: "")
    }
}
