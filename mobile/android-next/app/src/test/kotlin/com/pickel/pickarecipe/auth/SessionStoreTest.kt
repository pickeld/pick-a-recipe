package com.pickel.pickarecipe.auth

import java.io.File
import java.io.IOException
import java.security.ProviderException
import java.security.UnrecoverableKeyException
import javax.crypto.spec.SecretKeySpec
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancelAndJoin
import kotlinx.coroutines.job
import kotlinx.coroutines.runBlocking
import kotlinx.serialization.json.JsonObject
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertThrows
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder

private val SESSION = Session("https://recipes.example.test/sub", TokenPair("SYNTHETIC-access", "SYNTHETIC-refresh"))
private val ROTATED = SESSION.copy(pair = TokenPair("SYNTHETIC-access-2", "SYNTHETIC-refresh-2"))

class SessionStoreTest {
    @get:Rule
    val folder = TemporaryFolder()

    private val slot = MemoryKeySlot()
    private val scopes = mutableListOf<CoroutineScope>()
    private val file get() = File(folder.root, SESSION_FILE)

    @After
    fun tearDown() = closeStores()

    /** DataStore lets go of a file only once its scope has finished, not just been cancelled. */
    private fun closeStores() = runBlocking { scopes.forEach { it.coroutineContext.job.cancelAndJoin() } }

    /** A new DataStore each time, as after a process restart; the previous one is closed first. */
    private fun store(at: File = file, keys: KeySlot = slot): SessionStore {
        closeStores()
        val scope = CoroutineScope(Dispatchers.IO + SupervisorJob()).also(scopes::add)
        return SessionStore.create(at, AndroidKeyCipher(keys), scope)
    }

    private suspend fun writeRaw(json: String, at: File = file) =
        at.writeBytes(EncryptedRecordSerializer(at.name, AndroidKeyCipher(slot), JsonObject.serializer()).seal(json.toByteArray()))

    @Test
    fun roundTripsAFullSessionAcrossARestart() = runBlocking {
        store().write(SESSION)
        assertEquals(StoreRead.Found(SESSION), store().read())
    }

    @Test
    fun readsEmptyWhenNothingIsStored() = runBlocking {
        assertEquals(StoreRead.Empty, store().read())
    }

    @Test
    fun aPartialPairIsResetNotUsed() = runBlocking {
        for (json in listOf("""{"server":"https://a","access_token":"SYNTHETIC-access"}""", """{"server":"https://a","access_token":"a","refresh_token":""}""")) {
            writeRaw(json)
            assertEquals(json, StoreRead.Recovered, store().read())
            assertEquals(0L, file.length())
            assertEquals(StoreRead.Empty, store().read())
        }
    }

    @Test
    fun clearRemovesBothHalves() = runBlocking {
        val store = store()
        store.write(SESSION)
        store.clear()
        assertEquals(StoreRead.Empty, store.read())
        assertEquals(0L, file.length())
    }

    @Test
    fun storesNoPlaintextAndBindsTheFileName() = runBlocking {
        store().write(SESSION)
        val raw = file.readBytes()
        assertEquals(1, raw[0].toInt())
        val text = String(raw, Charsets.ISO_8859_1)
        listOf("SYNTHETIC", "recipes.example.test", "access_token").forEach { assertFalse(it, it in text) }

        val moved = File(folder.root, "pending-sign-in.pb").apply { writeBytes(raw) }
        assertEquals(StoreRead.Recovered, store(at = moved).read())
        assertEquals(StoreRead.Found(SESSION), store().read())
        assertEquals(0, slot.deletes)
    }

    @Test
    fun aResetIsReportedOnceNotOnEveryRead() = runBlocking {
        writeRaw("""{"server":"https://a"}""")
        val store = store()
        assertEquals(StoreRead.Recovered, store.read())
        assertEquals(StoreRead.Empty, store.read())
        store.clear()
        assertEquals(StoreRead.Empty, store.read())

        writeRaw("""{"server":"https://a"}""")
        val rewritten = store()
        rewritten.write(SESSION)
        assertEquals(StoreRead.Found(SESSION), rewritten.read())
    }

    @Test
    fun tamperingIsResetSilently() = runBlocking {
        store().write(SESSION)
        file.writeBytes(file.readBytes().also { it[it.size - 1] = (it[it.size - 1].toInt() xor 1).toByte() })
        assertEquals(StoreRead.Recovered, store().read())
        file.writeBytes(byteArrayOf(9, 1, 2, 3))
        assertEquals(StoreRead.Recovered, store().read())
    }

    @Test
    fun aLostKeyIsResetAndReplaced() = runBlocking {
        store().write(SESSION)
        slot.current = null
        assertEquals(StoreRead.Recovered, store().read())
        store().write(SESSION)
        assertEquals(StoreRead.Found(SESSION), store().read())
    }

    @Test
    fun aBusyKeystoreIsRetriedNotReset() = runBlocking {
        store().write(SESSION)
        slot.script += UnrecoverableKeyException("busy")
        assertEquals(StoreRead.Found(SESSION), store().read())
        // Both tries fail; DataStore's confirming read before it resets is a third.
        slot.script += listOf(ProviderException("busy"), UnrecoverableKeyException("busy"))
        assertEquals(StoreRead.Found(SESSION), store().read())

        val store = store().also { it.read() }
        slot.script += ProviderException("busy")
        store.write(ROTATED)
        assertEquals(StoreRead.Found(ROTATED), store().read())
        assertEquals(0, slot.deletes)
    }

    @Test
    fun aFailedEncryptionKeepsTheRecordAndItsKey() {
        val store = runBlocking { store().also { it.write(SESSION) } }
        // The read before the update opens the record, then both encryptions fail.
        slot.script += listOf(null, ProviderException("busy"), UnrecoverableKeyException("busy"))
        assertThrows(IOException::class.java) { runBlocking { store.write(ROTATED) } }
        assertEquals(StoreRead.Found(SESSION), runBlocking { store().read() })
        assertEquals(0, slot.deletes)
    }

    @Test
    fun anUnusableKeyIsReplacedOnWrite() = runBlocking {
        slot.current = SecretKeySpec(ByteArray(7), "AES")
        store().write(SESSION)
        assertEquals(1, slot.deletes)
        assertEquals(StoreRead.Found(SESSION), store().read())
    }

    @Test
    fun diskErrorsAreReportedAndKeepTheKey() {
        File(folder.root, "blocker").writeText("")
        assertThrows(IOException::class.java) { runBlocking { store(at = File(folder.root, "blocker/$SESSION_FILE")).write(SESSION) } }
        file.mkdirs()
        assertThrows(IOException::class.java) { runBlocking { store().read() } }
        assertEquals(0, slot.deletes)
    }

    @Test
    fun credentialsNeverPrint() {
        val printed = listOf(SESSION, PendingSignIn("https://a", "SYNTHETIC-state", "SYNTHETIC-verifier", 0)).joinToString()
        assertFalse(printed, "SYNTHETIC" in printed)
    }
}
