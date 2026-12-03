package com.pickel.pickarecipe.auth

import android.security.keystore.KeyInfo
import androidx.test.ext.junit.runners.AndroidJUnit4
import androidx.test.platform.app.InstrumentationRegistry
import com.pickel.pickarecipe.R
import java.io.File
import java.security.KeyStore
import java.util.UUID
import javax.crypto.SecretKeyFactory
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancelAndJoin
import kotlinx.coroutines.job
import kotlinx.coroutines.runBlocking
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Test
import org.junit.runner.RunWith
import org.xmlpull.v1.XmlPullParser

/** The stores on a real AndroidKeyStore, whose keys and failures the JVM tests can only imitate. */
@RunWith(AndroidJUnit4::class)
class AuthStorageDeviceTest {
    private val context = InstrumentationRegistry.getInstrumentation().targetContext
    private val alias = "test.auth.${UUID.randomUUID()}"
    private val dir = File(context.cacheDir, "auth-${UUID.randomUUID()}").apply { mkdirs() }
    private val scopes = mutableListOf<CoroutineScope>()
    private val session = Session("https://recipes.example.test", TokenPair("SYNTHETIC-access", "SYNTHETIC-refresh"))

    @After
    fun tearDown() {
        closeStores()
        dir.deleteRecursively()
        KeystoreSlot(alias).delete()
    }

    /** DataStore lets go of a file only once its scope has finished, not just been cancelled. */
    private fun closeStores() = runBlocking { scopes.forEach { it.coroutineContext.job.cancelAndJoin() } }

    private fun sessions(name: String = SESSION_FILE): SessionStore {
        closeStores()
        val scope = CoroutineScope(Dispatchers.IO + SupervisorJob()).also(scopes::add)
        return SessionStore.create(File(dir, name), AndroidKeyCipher(KeystoreSlot(alias)), scope)
    }

    @Test
    fun roundTripsThroughTheKeystoreAcrossAFreshStore() = runBlocking {
        sessions().write(session)
        assertEquals(StoreRead.Found(session), sessions().read())
        assertFalse("SYNTHETIC" in String(File(dir, SESSION_FILE).readBytes(), Charsets.ISO_8859_1))
    }

    @Test
    fun usesANonAuthenticatedAes256Key() {
        val key = KeystoreSlot(alias).key()
        val info = SecretKeyFactory.getInstance(key.algorithm, "AndroidKeyStore").getKeySpec(key, KeyInfo::class.java) as KeyInfo
        assertEquals(256, info.keySize)
        assertFalse(info.isUserAuthenticationRequired)
    }

    @Test
    fun tamperingAndAMovedFileAreResetSilently() = runBlocking {
        sessions().write(session)
        val file = File(dir, SESSION_FILE)
        val sealed = file.readBytes()
        File(dir, "pending-sign-in.pb").writeBytes(sealed)
        assertEquals(StoreRead.Recovered, sessions("pending-sign-in.pb").read())

        // The key still opens the original, so only the GCM tag can refuse it once a bit flips.
        assertEquals(StoreRead.Found(session), sessions().read())
        file.writeBytes(sealed.copyOf().also { it[20] = (it[20].toInt() xor 1).toByte() })
        assertEquals(StoreRead.Recovered, sessions().read())
        assertEquals(StoreRead.Empty, sessions().read())
    }

    @Test
    fun aDeletedAliasIsResetAndReplaced() = runBlocking {
        sessions().write(session)
        KeyStore.getInstance("AndroidKeyStore").apply { load(null) }.deleteEntry(alias)
        assertEquals(StoreRead.Recovered, sessions().read())
        sessions().write(session)
        assertEquals(StoreRead.Found(session), sessions().read())
    }

    @Test
    fun backupCarriesOnlyTheServerAddress() {
        val only = "file:datastore/server.preferences_pb"
        assertEquals(listOf("cloud-backup include $only", "device-transfer include $only"), rules(R.xml.data_extraction_rules))
        assertEquals(listOf("full-backup-content include $only"), rules(R.xml.full_backup_content))
    }

    private fun rules(id: Int): List<String> {
        val parser = context.resources.getXml(id)
        val found = mutableListOf<String>()
        var section = ""
        while (parser.next() != XmlPullParser.END_DOCUMENT) {
            if (parser.eventType != XmlPullParser.START_TAG) continue
            when (parser.name) {
                "include", "exclude" -> found += "$section ${parser.name} " +
                    "${parser.getAttributeValue(null, "domain")}:${parser.getAttributeValue(null, "path")}"
                else -> section = parser.name
            }
        }
        return found
    }
}
