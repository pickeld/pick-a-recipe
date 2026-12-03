package com.pickel.pickarecipe.server

import androidx.datastore.preferences.core.PreferenceDataStoreFactory
import java.io.File
import java.security.GeneralSecurityException
import java.security.SecureRandom
import java.util.Base64
import javax.crypto.Cipher
import javax.crypto.spec.GCMParameterSpec
import javax.crypto.spec.SecretKeySpec
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.runBlocking
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertThrows
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder

class FlutterServerImportTest {
    @get:Rule
    val folder = TemporaryFolder()

    private val scope = CoroutineScope(Dispatchers.IO + SupervisorJob())
    private val store by lazy {
        ServerStore(PreferenceDataStoreFactory.create(scope = scope) { File(folder.root, "server.preferences_pb") })
    }
    private val legacy = FakeLegacy()
    private val ledger = MemoryLedger()
    private val import by lazy { FlutterServerImport(store, legacy, ledger, Dispatchers.Unconfined) }

    @After
    fun tearDown() = scope.cancel()

    private class FakeLegacy : FlutterLegacyStore {
        var value: () -> String? = { null }
        var reads = 0
        var wipes = 0
        var wipeFails = false

        override fun readServerUrl(): String? = value().also { reads++ }

        override fun wipe() {
            wipes++
            if (wipeFails) throw IllegalStateException("keystore")
        }
    }

    private class MemoryLedger : ImportLedger {
        var attempted = false
        var note = false

        override fun attempted() = attempted

        override fun markAttempted(note: Boolean) {
            attempted = true
            this.note = note
        }

        override fun note() = note

        override fun clearNote() {
            note = false
        }
    }

    @Test
    fun importsANormalisedAddressIntoAnEmptyStoreOnceAndWipes() = runBlocking {
        legacy.value = { " Recipes.Example.com/ " }
        import.runOnce()
        assertEquals("https://recipes.example.com", store.read())
        assertEquals(1, legacy.wipes)
        assertTrue(ledger.attempted)
        assertTrue(import.notePending())

        store.clear()
        import.runOnce()
        assertNull(store.read())
        assertEquals(1, legacy.reads)
        assertEquals(1, legacy.wipes)

        import.clearNote()
        assertFalse(import.notePending())
    }

    @Test
    fun neverReplacesASavedServerButStillWipes() = runBlocking {
        store.save("https://mine.example.com")
        legacy.value = { "https://old.example.com" }
        import.runOnce()
        assertEquals("https://mine.example.com", store.read())
        assertEquals(0, legacy.reads)
        assertEquals(1, legacy.wipes)
        assertFalse(import.notePending())
    }

    @Test
    fun aFailedReadOrAnInvalidValueImportsNothingAndStillWipes() = runBlocking {
        for (value in listOf<() -> String?>({ throw GeneralSecurityException("bad tag") }, { "not a url" }, { null })) {
            ledger.attempted = false
            legacy.value = value
            import.runOnce()
            assertNull(store.read())
            assertTrue(ledger.attempted)
            assertFalse(import.notePending())
        }
        assertEquals(3, legacy.wipes)
    }

    @Test
    fun aFailedWipeIsStillRememberedAsAttempted() = runBlocking {
        legacy.value = { "https://recipes.example.com" }
        legacy.wipeFails = true
        import.runOnce()
        import.runOnce()
        assertEquals(1, legacy.wipes)
        assertTrue(import.notePending())
    }

    // The plugin's layout: Base64.DEFAULT (76-column lines) of IV(12) || ciphertext || tag(16).
    private fun encrypt(key: SecretKeySpec, plain: String, iv: ByteArray = ByteArray(12).also(SecureRandom()::nextBytes)): String {
        val cipher = Cipher.getInstance("AES/GCM/NoPadding")
        cipher.init(Cipher.ENCRYPT_MODE, key, GCMParameterSpec(128, iv))
        return Base64.getMimeEncoder(76, "\n".toByteArray()).encodeToString(iv + cipher.doFinal(plain.toByteArray())) + "\n"
    }

    private val key = SecretKeySpec(ByteArray(16).also(SecureRandom()::nextBytes), "AES")

    @Test
    fun decryptsThePluginLayoutIncludingLineBreaks() {
        val long = "https://" + "a".repeat(80) + ".example.com/recipes"
        assertEquals(long, decryptFlutterValue(key, encrypt(key, long)))
        assertEquals("https://מתכונים.example", decryptFlutterValue(key, encrypt(key, "https://מתכונים.example")))
    }

    @Test
    fun rejectsAWrongKeyATamperedTagAndShortInput() {
        val stored = encrypt(key, "https://recipes.example.com")
        val other = SecretKeySpec(ByteArray(16), "AES")
        assertThrows(GeneralSecurityException::class.java) { decryptFlutterValue(other, stored) }
        val bytes = Base64.getMimeDecoder().decode(stored).also { it[it.size - 1] = (it.last() + 1).toByte() }
        assertThrows(GeneralSecurityException::class.java) { decryptFlutterValue(key, Base64.getEncoder().encodeToString(bytes)) }
        assertThrows(IllegalArgumentException::class.java) { decryptFlutterValue(key, Base64.getEncoder().encodeToString(ByteArray(20))) }
    }
}
