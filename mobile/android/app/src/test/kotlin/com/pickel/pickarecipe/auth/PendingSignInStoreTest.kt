package com.pickel.pickarecipe.auth

import java.io.File
import java.security.ProviderException
import java.security.UnrecoverableKeyException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.async
import kotlinx.coroutines.awaitAll
import kotlinx.coroutines.cancelAndJoin
import kotlinx.coroutines.job
import kotlinx.coroutines.runBlocking
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder

private const val NOW = 1_796_212_800_000L
private const val SERVER = "https://recipes.example.test"
private val PENDING = PendingSignIn(SERVER, "SYNTHETIC-state", "SYNTHETIC-verifier", NOW)

class PendingSignInStoreTest {
    @get:Rule
    val folder = TemporaryFolder()

    private val slot = MemoryKeySlot()
    private val scopes = mutableListOf<CoroutineScope>()
    private val file get() = File(folder.root, PENDING_FILE)

    @After
    fun tearDown() = closeStores()

    /** DataStore lets go of a file only once its scope has finished, not just been cancelled. */
    private fun closeStores() = runBlocking { scopes.forEach { it.coroutineContext.job.cancelAndJoin() } }

    private fun store(): PendingSignInStore {
        closeStores()
        val scope = CoroutineScope(Dispatchers.IO + SupervisorJob()).also(scopes::add)
        return PendingSignInStore.create(file, AndroidKeyCipher(slot), scope)
    }

    private suspend fun writeRaw(json: String) =
        file.writeBytes(EncryptedRecordSerializer(file.name, AndroidKeyCipher(slot), JsonObject.serializer()).seal(json.toByteArray()))

    private val record = buildJsonObject {
        put("server", SERVER)
        put("state", "SYNTHETIC-state")
        put("verifier", "SYNTHETIC-verifier")
        put("created_at", NOW)
    }

    @Test
    fun roundTripsACompleteRecord() = runBlocking {
        store().save(PENDING)
        assertEquals(StoreRead.Found(PENDING), store().read())
        writeRaw(record.toString())
        assertEquals(StoreRead.Found(PENDING), store().read())
    }

    @Test
    fun anInvalidPayloadReadsEmptyAfterRecovery() = runBlocking {
        writeRaw("""{"verifier": "v1",""")
        assertEquals(StoreRead.Recovered, store().read())
        assertEquals(StoreRead.Empty, store().read())
    }

    @Test
    fun aRecordMissingAnyFieldReadsEmpty() = runBlocking {
        for (field in record.keys) {
            writeRaw(JsonObject(record - field).toString())
            assertEquals(field, StoreRead.Recovered, store().read())
            assertEquals(field, StoreRead.Empty, store().read())
        }
        writeRaw(JsonObject(record + ("created_at" to JsonPrimitive("soon"))).toString())
        assertEquals(StoreRead.Recovered, store().read())
    }

    @Test
    fun aRecordDatedInTheFutureIsExpired() {
        assertTrue(PENDING.copy(createdAtMillis = NOW + 60_000).isExpiredAt(NOW))
        assertTrue(PENDING.copy(createdAtMillis = NOW + 1).isExpiredAt(NOW))
    }

    @Test
    fun expiresAtExactlyTenMinutes() {
        assertFalse(PENDING.isExpiredAt(NOW))
        assertFalse(PENDING.isExpiredAt(NOW + PENDING_LIFETIME_MILLIS - 1))
        assertTrue(PENDING.isExpiredAt(NOW + PENDING_LIFETIME_MILLIS))
    }

    @Test
    fun takeIfMatchClaimsOnlyTheMatchingLiveAttempt() = runBlocking {
        val store = store()
        store.save(PENDING)
        assertNull(store.takeIfMatch("https://other.example.test", PENDING.state, NOW))
        assertNull(store.takeIfMatch(SERVER, "other-state", NOW))
        assertEquals(StoreRead.Found(PENDING), store.read())
        assertEquals(PENDING, store.takeIfMatch(SERVER, PENDING.state, NOW + 1))
        assertEquals(StoreRead.Empty, store.read())
        assertNull(store.takeIfMatch(SERVER, PENDING.state, NOW + 1))
    }

    @Test
    fun anExpiredMatchIsDroppedNotReturned() = runBlocking {
        val store = store()
        store.save(PENDING)
        assertNull(store.takeIfMatch(SERVER, PENDING.state, NOW + PENDING_LIFETIME_MILLIS))
        assertEquals(StoreRead.Empty, store.read())
    }

    @Test
    fun clearIfLeavesAnotherAttempt() = runBlocking {
        val store = store()
        store.save(PENDING)
        assertFalse(store.clearIf("other-state"))
        assertEquals(StoreRead.Found(PENDING), store.read())
        assertTrue(store.clearIf(PENDING.state))
        assertEquals(StoreRead.Empty, store().read())
    }

    @Test
    fun aBusyKeystoreDuringAClaimOrClearKeepsTheRecord() = runBlocking {
        val store = store().also { it.save(PENDING) }
        slot.script += UnrecoverableKeyException("busy")
        assertFalse(store.clearIf("other-state"))
        assertEquals(StoreRead.Found(PENDING), store.read())
        slot.script += ProviderException("busy")
        assertNull(store.takeIfMatch(SERVER, "other-state", NOW))
        slot.script += UnrecoverableKeyException("busy")
        assertEquals(PENDING, store.takeIfMatch(SERVER, PENDING.state, NOW))

        store.save(PENDING)
        slot.script += ProviderException("busy")
        assertTrue(store.clearIf(PENDING.state))
        assertEquals(0, slot.deletes)
        assertTrue(slot.script.isEmpty())
    }

    @Test
    fun concurrentClaimsTakeTheAttemptOnce() = runBlocking {
        val store = store().also { it.save(PENDING) }
        val claims = List(8) { async(Dispatchers.IO) { store.takeIfMatch(SERVER, PENDING.state, NOW) } }.awaitAll()
        assertEquals(listOf(PENDING), claims.filterNotNull())
    }

    @Test
    fun eachRecordHasItsOwnKey() {
        assertNotEquals(SESSION_ALIAS, PENDING_ALIAS)
        assertNotEquals(SESSION_FILE, PENDING_FILE)
    }
}
