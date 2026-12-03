package com.pickel.pickarecipe.push

import java.nio.ByteBuffer
import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertThrows
import org.junit.Test

class WebPushCryptoTest {
    // RFC 8291 Appendix A.
    private val plaintext = "When I grow up, I want to be a watermelon"
    private val uaPublic = "BCVxsr7N_eNgVRqvHtD0zTZsEc6-VV-JvLexhqUzORcxaOzi6-AYWXvTBHm4bjyPjs7Vd8pZGH6SRpkNtoIAiw4"
    private val uaPrivate = "q1dXpw3UpT5VOmu_cf_v6ih07Aems3njxI-JWgLcM94"
    private val authSecret = "BTBZMqHH6r4Tts7J_aSIgg"
    private val message = "DGv6ra1nlYgDCS1FRnbzlwAAEABBBP4z9KsN6nGRTbVYI_c7VJSPQTBtkgcy27mlmlMoZIIgDll6e3vCYLocInmYWAmS6TlzAC8wEqKK6PBru3jl7A_" +
        "yl95bQpu6cVPTpK4Mqgkf1CXztLVBSt2Ks3oZwbuwXPXLWyouBWLVWGNWQexSgSxsj_Qulcy4a-fN"

    private val vectorKeys = PushKeys.fromScalar(fromBase64Url(uaPrivate), fromBase64Url(uaPublic), fromBase64Url(authSecret))

    @Test
    fun decryptsTheRfc8291TestVector() {
        assertEquals(plaintext, WebPushCrypto.decrypt(fromBase64Url(message), vectorKeys).decodeToString())
    }

    @Test
    fun generatedKeysSurviveStorageAndDecrypt() {
        val keys = PushKeys.generate()
        val restored = PushKeys.restore(keys.privateKeyPkcs8(), fromBase64Url(keys.p256dh), fromBase64Url(keys.authSecret))
        val body = """{"title":"Recipe saved","url":"/library/7"}""".encodeToByteArray()
        assertArrayEquals(body, WebPushCrypto.decrypt(TestSender.seal(body, keys), restored))
        assertEquals(87, keys.p256dh.length) // what a UnifiedPush distributor and the server expect
        assertEquals(22, keys.authSecret.length)
    }

    @Test
    fun stripsPaddingAfterTheDelimiter() {
        val keys = PushKeys.generate()
        val body = "padded".encodeToByteArray()
        assertArrayEquals(body, WebPushCrypto.decrypt(TestSender.seal(body, keys, padding = 100), keys))
        assertArrayEquals(ByteArray(0), WebPushCrypto.decrypt(TestSender.seal(ByteArray(0), keys), keys))
    }

    @Test
    fun refusesATamperedMessage() {
        val body = fromBase64Url(message)
        body[body.size - 1] = (body[body.size - 1].toInt() xor 1).toByte()
        assertThrows(WebPushException::class.java) { WebPushCrypto.decrypt(body, vectorKeys) }
    }

    @Test
    fun refusesAnotherDevicesMessage() {
        assertThrows(WebPushException::class.java) { WebPushCrypto.decrypt(fromBase64Url(message), PushKeys.generate()) }
    }

    @Test
    fun refusesMalformedHeaders() {
        val body = fromBase64Url(message)
        val cases = listOf(
            body.copyOf(20),
            body.copyOf(21 + 65 + 16),
            body.clone().also { it[20] = 64 }, // key id length
            body.clone().also { it[21] = 0x02 }, // compressed point
            body.clone().also { ByteBuffer.wrap(it, 16, 4).putInt(17) }, // record size below the minimum
            body.clone().also { ByteBuffer.wrap(it, 16, 4).putInt(body.size - 87 - 1) }, // more than one record
            body.clone().also { it[22] = (it[22].toInt() xor 1).toByte() }, // sender key off the curve
        )
        for (case in cases) assertThrows(WebPushException::class.java) { WebPushCrypto.decrypt(case, vectorKeys) }
    }

    @Test
    fun refusesARecordWithoutTheLastRecordDelimiter() {
        val keys = PushKeys.generate()
        val wrong = TestSender.seal("x".encodeToByteArray(), keys, delimiter = 0x01)
        assertThrows(WebPushException::class.java) { WebPushCrypto.decrypt(wrong, keys) }
        val none = TestSender.seal(ByteArray(0), keys, delimiter = 0x00)
        assertThrows(WebPushException::class.java) { WebPushCrypto.decrypt(none, keys) }
    }

    @Test
    fun keysRejectWrongSizes() {
        val keys = PushKeys.generate()
        assertThrows(IllegalArgumentException::class.java) { PushKeys(keys.privateKey, ByteArray(65), keys.auth) }
        assertThrows(IllegalArgumentException::class.java) { PushKeys(keys.privateKey, keys.publicKey, ByteArray(15)) }
    }
}
