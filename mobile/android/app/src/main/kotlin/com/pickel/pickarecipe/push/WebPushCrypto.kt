package com.pickel.pickarecipe.push

import java.math.BigInteger
import java.security.AlgorithmParameters
import java.security.GeneralSecurityException
import java.security.KeyFactory
import java.security.KeyPairGenerator
import java.security.PrivateKey
import java.security.SecureRandom
import java.security.interfaces.ECPublicKey
import java.security.spec.ECGenParameterSpec
import java.security.spec.ECParameterSpec
import java.security.spec.ECPoint
import java.security.spec.ECPrivateKeySpec
import java.security.spec.ECPublicKeySpec
import java.security.spec.PKCS8EncodedKeySpec
import java.util.Base64
import javax.crypto.Cipher
import javax.crypto.KeyAgreement
import javax.crypto.Mac
import javax.crypto.spec.GCMParameterSpec
import javax.crypto.spec.SecretKeySpec

/** A Web Push message this device cannot read: malformed, for other keys, or tampered with. */
class WebPushException(message: String) : GeneralSecurityException(message)

/**
 * The device's Web Push keys (RFC 8291): a P-256 key pair and a 16-byte auth
 * secret. [publicKey] is the uncompressed point the server calls `p256dh`.
 */
class PushKeys(val privateKey: PrivateKey, val publicKey: ByteArray, val auth: ByteArray) {
    init {
        require(publicKey.size == WebPushCrypto.PUBLIC_KEY_BYTES && publicKey[0] == UNCOMPRESSED) { "not an uncompressed P-256 point" }
        require(auth.size == WebPushCrypto.AUTH_BYTES) { "auth secret must be 16 bytes" }
    }

    /** `keys.p256dh` and `keys.auth` for `POST /api/push/subscribe`: unpadded base64url. */
    val p256dh: String get() = base64Url(publicKey)
    val authSecret: String get() = base64Url(auth)

    /** The private key as PKCS#8, for encrypted storage only. */
    fun privateKeyPkcs8(): ByteArray = privateKey.encoded

    companion object {
        private const val UNCOMPRESSED: Byte = 0x04

        /** A fresh pair and auth secret from the platform CSPRNG. */
        fun generate(random: SecureRandom = SecureRandom()): PushKeys {
            val pair = KeyPairGenerator.getInstance("EC").apply { initialize(ECGenParameterSpec(WebPushCrypto.CURVE), random) }.generateKeyPair()
            val auth = ByteArray(WebPushCrypto.AUTH_BYTES).also(random::nextBytes)
            return PushKeys(pair.private, WebPushCrypto.encodePoint((pair.public as ECPublicKey).w), auth)
        }

        /** Keys read back from storage; throws GeneralSecurityException when they do not belong together. */
        fun restore(pkcs8: ByteArray, publicKey: ByteArray, auth: ByteArray): PushKeys {
            val private = KeyFactory.getInstance("EC").generatePrivate(PKCS8EncodedKeySpec(pkcs8))
            return PushKeys(private, publicKey, auth)
        }

        /** Keys from a raw private scalar, as RFC 8291's test vector gives them. */
        fun fromScalar(scalar: ByteArray, publicKey: ByteArray, auth: ByteArray): PushKeys {
            val spec = ECPrivateKeySpec(BigInteger(1, scalar), WebPushCrypto.P256)
            return PushKeys(KeyFactory.getInstance("EC").generatePrivate(spec), publicKey, auth)
        }
    }
}

/**
 * Receiving side of RFC 8291 Web Push encryption, content coding aes128gcm
 * (RFC 8188). The server encrypts every push this way, so a message that
 * comes through the FCM relay or a UnifiedPush distributor reads the same.
 */
object WebPushCrypto {
    const val AUTH_BYTES = 16
    const val PUBLIC_KEY_BYTES = 65
    private const val SALT_BYTES = 16
    private const val HEADER_BYTES = SALT_BYTES + 4 + 1
    private const val TAG_BYTES = 16
    private const val KEY_BYTES = 16
    private const val NONCE_BYTES = 12
    private const val LAST_RECORD: Byte = 0x02
    private const val ZERO: Byte = 0
    private const val ONE: Byte = 1

    internal const val CURVE = "secp256r1"
    internal val P256: ECParameterSpec = AlgorithmParameters.getInstance("EC")
        .apply { init(ECGenParameterSpec(CURVE)) }
        .getParameterSpec(ECParameterSpec::class.java)

    /**
     * The plaintext of [body], an aes128gcm message with the sender's public
     * key as its key id. Web Push sends exactly one record (RFC 8291 section
     * 4); anything else, or a failed tag, throws [WebPushException].
     */
    fun decrypt(body: ByteArray, keys: PushKeys): ByteArray {
        if (body.size < HEADER_BYTES) throw WebPushException("shorter than the header")
        val salt = body.copyOfRange(0, SALT_BYTES)
        val recordSize = BigInteger(1, body.copyOfRange(SALT_BYTES, SALT_BYTES + 4)).toLong()
        val idLength = body[SALT_BYTES + 4].toInt() and 0xff
        if (idLength != PUBLIC_KEY_BYTES) throw WebPushException("key id is not a P-256 public key")
        val start = HEADER_BYTES + idLength
        if (body.size < start + TAG_BYTES + 1) throw WebPushException("no record")
        val senderKey = body.copyOfRange(HEADER_BYTES, start)
        val record = body.copyOfRange(start, body.size)
        if (recordSize < TAG_BYTES + 2 || record.size > recordSize) throw WebPushException("not a single record")

        val secret = KeyAgreement.getInstance("ECDH").run {
            init(keys.privateKey)
            doPhase(publicKey(senderKey), true)
            generateSecret()
        }
        // RFC 8291 section 3.4: the auth secret and both public keys go into the IKM.
        val keyInfo = "WebPush: info".encodeToByteArray() + ZERO + keys.publicKey + senderKey
        val ikm = hkdf(salt = keys.auth, ikm = secret, info = keyInfo, length = 32)
        val cek = hkdf(salt, ikm, "Content-Encoding: aes128gcm".encodeToByteArray() + ZERO, KEY_BYTES)
        val nonce = hkdf(salt, ikm, "Content-Encoding: nonce".encodeToByteArray() + ZERO, NONCE_BYTES)

        val padded = try {
            Cipher.getInstance("AES/GCM/NoPadding").run {
                init(Cipher.DECRYPT_MODE, SecretKeySpec(cek, "AES"), GCMParameterSpec(TAG_BYTES * 8, nonce))
                doFinal(record)
            }
        } catch (e: GeneralSecurityException) {
            throw WebPushException("record does not open")
        }
        // The last record ends in 0x02, then zero padding.
        val end = padded.indexOfLast { it != 0.toByte() }
        if (end < 0 || padded[end] != LAST_RECORD) throw WebPushException("no last-record delimiter")
        return padded.copyOfRange(0, end)
    }

    /** The 65-byte uncompressed encoding of [point]. */
    fun encodePoint(point: ECPoint): ByteArray = byteArrayOf(0x04) + fixed(point.affineX) + fixed(point.affineY)

    /** [raw] as a P-256 public key; throws [WebPushException] for anything off the curve. */
    internal fun publicKey(raw: ByteArray): java.security.PublicKey {
        if (raw.size != PUBLIC_KEY_BYTES || raw[0] != 0x04.toByte()) throw WebPushException("not an uncompressed point")
        val x = BigInteger(1, raw.copyOfRange(1, 33))
        val y = BigInteger(1, raw.copyOfRange(33, 65))
        val curve = P256.curve
        val p = (curve.field as java.security.spec.ECFieldFp).p
        if (x >= p || y >= p || y.pow(2).mod(p) != x.pow(3).add(curve.a.multiply(x)).add(curve.b).mod(p)) {
            throw WebPushException("point is not on P-256")
        }
        return KeyFactory.getInstance("EC").generatePublic(ECPublicKeySpec(ECPoint(x, y), P256))
    }

    /** HKDF-SHA-256 with a single expand block, which covers every length used here. */
    private fun hkdf(salt: ByteArray, ikm: ByteArray, info: ByteArray, length: Int): ByteArray {
        val prk = hmac(salt, ikm)
        return hmac(prk, info + ONE).copyOf(length)
    }

    private fun hmac(key: ByteArray, data: ByteArray): ByteArray =
        Mac.getInstance("HmacSHA256").run {
            init(SecretKeySpec(key, "HmacSHA256"))
            doFinal(data)
        }

    private fun fixed(value: BigInteger): ByteArray {
        val bytes = value.toByteArray().dropWhile { it == 0.toByte() }.toByteArray()
        return ByteArray(32 - bytes.size) + bytes
    }
}

internal fun base64Url(bytes: ByteArray): String = Base64.getUrlEncoder().withoutPadding().encodeToString(bytes)

/** Unpadded or padded base64url; throws IllegalArgumentException for anything else. */
internal fun fromBase64Url(text: String): ByteArray = Base64.getUrlDecoder().decode(text.trimEnd('='))
