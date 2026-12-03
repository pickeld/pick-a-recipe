package com.pickel.pickarecipe.auth

import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import java.io.IOException
import java.security.GeneralSecurityException
import java.security.KeyStore
import javax.crypto.Cipher
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec

/** Where one record's AES key lives. */
interface KeySlot {
    /** The key, generated on first use. */
    fun key(): SecretKey

    fun delete()
}

/**
 * An AndroidKeyStore AES-256-GCM key under [alias]. No StrongBox and no
 * user-authentication requirement: the key must work whenever the app runs.
 */
class KeystoreSlot(private val alias: String) : KeySlot {
    override fun key(): SecretKey {
        (keyStore().getKey(alias, null) as? SecretKey)?.let { return it }
        val spec = KeyGenParameterSpec.Builder(alias, KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT)
            .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
            .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
            .setKeySize(256)
            .build()
        return KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, PROVIDER).apply { init(spec) }.generateKey()
    }

    override fun delete() = keyStore().deleteEntry(alias)

    private fun keyStore() = KeyStore.getInstance(PROVIDER).apply { load(null) }

    private companion object {
        const val PROVIDER = "AndroidKeyStore"
    }
}

/** AES-GCM with a fresh random IV per message and the caller's associated data. */
class AndroidKeyCipher(private val slot: KeySlot) {
    class Sealed(val iv: ByteArray, val ciphertext: ByteArray)

    fun encrypt(plaintext: ByteArray, aad: ByteArray): Sealed {
        val cipher = Cipher.getInstance(TRANSFORMATION)
        cipher.init(Cipher.ENCRYPT_MODE, slot.key())
        cipher.updateAAD(aad)
        val ciphertext = cipher.doFinal(plaintext)
        return Sealed(cipher.iv, ciphertext)
    }

    /**
     * Throws AEADBadTagException for a tampered message, the wrong [aad] or a
     * missing key (a new one is made), and another GeneralSecurityException or
     * a ProviderException when the keystore fails.
     */
    fun decrypt(iv: ByteArray, ciphertext: ByteArray, aad: ByteArray): ByteArray {
        val cipher = Cipher.getInstance(TRANSFORMATION)
        cipher.init(Cipher.DECRYPT_MODE, slot.key(), GCMParameterSpec(TAG_BITS, iv))
        cipher.updateAAD(aad)
        return cipher.doFinal(ciphertext)
    }

    /** Drops the key, so the next encryption makes a new one. */
    fun resetAlias() {
        try {
            slot.delete()
        } catch (e: GeneralSecurityException) {
            throw IOException("could not reset the record key", e)
        }
    }

    companion object {
        const val IV_BYTES = 12
        const val TAG_BITS = 128
        private const val TRANSFORMATION = "AES/GCM/NoPadding"
    }
}
