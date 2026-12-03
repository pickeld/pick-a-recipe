package com.pickel.pickarecipe.push

import java.nio.ByteBuffer
import java.security.KeyPairGenerator
import java.security.SecureRandom
import java.security.interfaces.ECPublicKey
import java.security.spec.ECGenParameterSpec
import javax.crypto.Cipher
import javax.crypto.KeyAgreement
import javax.crypto.Mac
import javax.crypto.spec.GCMParameterSpec
import javax.crypto.spec.SecretKeySpec

/** A Web Push sender for tests, independent of [WebPushCrypto]'s receiving code. */
object TestSender {
    /** The sending side, as ui/push.py's pywebpush does it, with a chosen padding and delimiter. */
    fun seal(body: ByteArray, to: PushKeys, padding: Int = 0, delimiter: Byte = 0x02): ByteArray {
        val sender = KeyPairGenerator.getInstance("EC").apply { initialize(ECGenParameterSpec("secp256r1")) }.generateKeyPair()
        val senderPublic = WebPushCrypto.encodePoint((sender.public as ECPublicKey).w)
        val secret = KeyAgreement.getInstance("ECDH").run {
            init(sender.private)
            doPhase(WebPushCrypto.publicKey(to.publicKey), true)
            generateSecret()
        }
        val salt = ByteArray(16).also { SecureRandom().nextBytes(it) }
        val ikm = hkdf(to.auth, secret, "WebPush: info".encodeToByteArray() + 0 + to.publicKey + senderPublic, 32)
        val cek = hkdf(salt, ikm, "Content-Encoding: aes128gcm".encodeToByteArray() + 0, 16)
        val nonce = hkdf(salt, ikm, "Content-Encoding: nonce".encodeToByteArray() + 0, 12)
        val record = Cipher.getInstance("AES/GCM/NoPadding").run {
            init(Cipher.ENCRYPT_MODE, SecretKeySpec(cek, "AES"), GCMParameterSpec(128, nonce))
            doFinal(body + delimiter + ByteArray(padding))
        }
        val header = ByteBuffer.allocate(21).put(salt).putInt(4096).put(65.toByte()).array()
        return header + senderPublic + record
    }

    private fun hkdf(salt: ByteArray, ikm: ByteArray, info: ByteArray, length: Int): ByteArray {
        val prk = hmac(salt, ikm)
        return hmac(prk, info + 1).copyOf(length)
    }

    private fun hmac(key: ByteArray, data: ByteArray) = Mac.getInstance("HmacSHA256").run {
        init(SecretKeySpec(key, "HmacSHA256"))
        doFinal(data)
    }
}
