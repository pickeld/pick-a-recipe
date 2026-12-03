package com.pickel.pickarecipe.server

import android.annotation.SuppressLint
import android.content.Context
import java.nio.ByteBuffer
import java.nio.charset.CodingErrorAction
import java.security.Key
import java.security.KeyStore
import java.security.PrivateKey
import java.security.spec.MGF1ParameterSpec
import java.util.Base64
import javax.crypto.Cipher
import javax.crypto.spec.GCMParameterSpec
import javax.crypto.spec.OAEPParameterSpec
import javax.crypto.spec.PSource

private const val GCM_IV = 12
private const val GCM_TAG_BITS = 128

/**
 * One flutter_secure_storage 10.x value: Base64 (DEFAULT, line breaks allowed)
 * of IV(12) || AES-GCM ciphertext || tag(16), no AAD, UTF-8 plaintext.
 * Throws on anything else.
 */
fun decryptFlutterValue(key: Key, stored: String): String {
    val bytes = Base64.getMimeDecoder().decode(stored)
    require(bytes.size >= GCM_IV + GCM_TAG_BITS / 8) { "too short" }
    val cipher = Cipher.getInstance("AES/GCM/NoPadding")
    cipher.init(Cipher.DECRYPT_MODE, key, GCMParameterSpec(GCM_TAG_BITS, bytes, 0, GCM_IV))
    val plain = cipher.doFinal(bytes, GCM_IV, bytes.size - GCM_IV)
    return Charsets.UTF_8.newDecoder()
        .onMalformedInput(CodingErrorAction.REPORT)
        .onUnmappableCharacter(CodingErrorAction.REPORT)
        .decode(ByteBuffer.wrap(plain))
        .toString()
}

/**
 * The Flutter app's storage under the plugin's default options: only the
 * RSA-OAEP-wrapped AES-GCM format, after the plugin finished its migrations.
 * Any other format reads as absent.
 */
class AndroidFlutterStore(context: Context) : FlutterLegacyStore {
    private val app = context.applicationContext
    private val pkg = app.packageName

    override fun readServerUrl(): String? {
        val config = prefs(CONFIG).takeIf { it.contains(KEY_ALGORITHM) } ?: prefs(LEGACY_CONFIG)
        val current = config.getString(KEY_ALGORITHM, null) == RSA_OAEP &&
            config.getString(STORAGE_ALGORITHM, null) == AES_GCM &&
            config.getBoolean(MIGRATED, false)
        if (!current) return null
        val stored = prefs(DATA).getString(SERVER_KEY, null) ?: return null
        val wrapped = prefs(KEY_FILE).getString(AES_KEY, null) ?: return null
        return decryptFlutterValue(unwrap(Base64.getMimeDecoder().decode(wrapped)) ?: return null, stored)
    }

    // The plugin's own transformation and provider; its ECB means one RSA block, not AES-ECB.
    @SuppressLint("GetInstance")
    private fun unwrap(wrapped: ByteArray): Key? {
        val privateKey = keyStore().getKey("$pkg$OAEP_SUFFIX", null) as? PrivateKey ?: return null
        val cipher = Cipher.getInstance("RSA/ECB/OAEPPadding", "AndroidKeyStoreBCWorkaround")
        val spec = OAEPParameterSpec("SHA-256", "MGF1", MGF1ParameterSpec.SHA1, PSource.PSpecified.DEFAULT)
        cipher.init(Cipher.UNWRAP_MODE, privateKey, spec)
        return cipher.unwrap(wrapped, "AES", Cipher.SECRET_KEY)
    }

    override fun wipe() {
        // deleteSharedPreferences reports failure by returning false, not by throwing.
        val failures = FILES.filterNot { runCatching { app.deleteSharedPreferences(it) }.getOrDefault(false) }
        // Nothing in this app uses Jetpack Security's default MasterKey alias.
        val keys = keyStore()
        listOf("$pkg$OAEP_SUFFIX", "$pkg$PKCS1_SUFFIX", ESP_MASTER_KEY)
            .filter(keys::containsAlias)
            .forEach(keys::deleteEntry)
        check(failures.isEmpty()) { "${failures.size} files left" }
    }

    private fun prefs(name: String) = app.getSharedPreferences(name, Context.MODE_PRIVATE)

    private fun keyStore() = KeyStore.getInstance("AndroidKeyStore").apply { load(null) }

    private companion object {
        const val DATA = "FlutterSecureStorage"
        const val KEY_FILE = "FlutterSecureKeyStorage"
        const val CONFIG = "FlutterSecureStorageConfiguration:FlutterSecureStorage"
        const val LEGACY_CONFIG = "FlutterSecureStorageConfiguration"
        val FILES = listOf(DATA, KEY_FILE, CONFIG, LEGACY_CONFIG)

        const val KEY_ALGORITHM = "FlutterSecureSAlgorithmKey"
        const val STORAGE_ALGORITHM = "FlutterSecureSAlgorithmStorage"
        const val MIGRATED = "ENCRYPTED_PREFERENCES_MIGRATED"
        const val RSA_OAEP = "RSA_ECB_OAEPwithSHA_256andMGF1Padding"
        const val AES_GCM = "AES_GCM_NoPadding"

        const val SERVER_KEY = "VGhpcyBpcyB0aGUgcHJlZml4IGZvciBhIHNlY3VyZSBzdG9yYWdlCg_server.base_url"
        const val AES_KEY = "AESVGhpcyBpcyB0aGUga2V5IGZvciBhIHNlY3VyZSBzdG9yYWdlIEFFUyBLZXkK"

        const val OAEP_SUFFIX = ".FlutterSecureStoragePluginKeyOAEP"
        const val PKCS1_SUFFIX = ".FlutterSecureStoragePluginKey"
        const val ESP_MASTER_KEY = "_androidx_security_master_key_"
    }
}
