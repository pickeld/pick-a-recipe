package com.pickel.pickarecipe.shopping

import com.pickel.pickarecipe.auth.SignedOut
import java.io.File
import java.io.IOException
import java.nio.file.Files
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.async
import kotlinx.coroutines.test.StandardTestDispatcher
import kotlinx.coroutines.test.TestScope
import kotlinx.coroutines.test.advanceUntilIdle
import kotlinx.coroutines.test.runTest
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

private const val SERVER = "https://recipes.example"
private val LIST = parseShoppingList(shoppingFixture())!!

class MemoryShoppingFile : ShoppingFile {
    var text: String? = null
    var failWrites = false

    override fun read() = text

    override fun write(text: String) {
        if (failWrites) throw IOException("disk full")
        this.text = text
    }

    override fun delete() {
        text = null
    }
}

/** Answers with [account] and [list]; [gate], when set, holds the list fetch until completed. */
class FakeRemote(var account: Remote<String?> = Remote.Ok("A"), var list: Remote<ShoppingList> = Remote.Ok(LIST)) : ShoppingRemote {
    var gate: CompletableDeferred<Unit>? = null
    var fetches = 0

    override suspend fun account(server: String) = account

    override suspend fun list(server: String): Remote<ShoppingList> {
        fetches++
        gate?.await()
        return list
    }
}

class OfflineShoppingTest {
    private val file = MemoryShoppingFile()
    private val store = OfflineShoppingStore(file, Dispatchers.Unconfined)
    private val remote = FakeRemote()
    private var now = 1_000_000L
    private var signedIn: String? = SERVER
    private var online = true

    private fun TestScope.shopping() = OfflineShopping(
        store, remote, CoroutineScope(StandardTestDispatcher(testScheduler)),
        signedInServer = { signedIn }, online = { online }, clock = { now },
    )

    private fun stored(account: String? = "A", verified: Boolean = true, server: String = SERVER) =
        StoredShopping(server, account, verified, 1, LIST)

    @Test
    fun aSyncSavesTheListForTheServerAndAccount() = runTest {
        assertEquals(SyncOutcome.Saved, shopping().sync(SERVER))
        assertEquals(StoredShopping(SERVER, "A", true, now, LIST), store.read())
        assertEquals(LIST, shopping().offlineList(SERVER)?.list)
        assertNull(shopping().offlineList("https://other.example"))
    }

    @Test
    fun aUserSignOutWipesAndAnExpiryOnlyHides() = runTest {
        val shopping = shopping()
        store.edit { stored() }
        shopping.signedOut(SignedOut.Reason.Expired)
        advanceUntilIdle()
        assertEquals(stored(verified = false), store.read())
        assertNull(shopping.offlineList(SERVER))
        shopping.signedOut(SignedOut.Reason.User)
        advanceUntilIdle()
        assertNull(store.read())
        assertNull(file.text)
    }

    @Test
    fun anotherAccountsCopyIsDroppedBeforeAnything() = runTest {
        store.edit { stored(account = "B") }
        remote.list = Remote.Failed
        assertEquals(SyncOutcome.Failed, shopping().sync(SERVER))
        assertNull(store.read())
    }

    @Test
    fun theSameAccountAfterAnExpiryShowsItsCopyAgain() = runTest {
        store.edit { stored(verified = false) }
        remote.list = Remote.Failed
        shopping().sync(SERVER)
        // Kept, still hidden: only a saved fetch shows it again.
        assertEquals(stored(verified = false), store.read())
        remote.list = Remote.Ok(LIST)
        shopping().sync(SERVER)
        assertEquals(true, store.read()?.verified)
    }

    @Test
    fun withoutAccountIdsOnlyACopyNoExpiryHidKeeps() {
        assertTrue(sameAccount(stored(account = null), SERVER, null))
        assertTrue(sameAccount(stored(account = "A"), SERVER, null))
        assertFalse(sameAccount(stored(account = null, verified = false), SERVER, "A"))
        assertTrue(sameAccount(stored(account = "A", verified = false), SERVER, "A"))
        assertFalse(sameAccount(stored(account = "A"), SERVER, "B"))
        assertFalse(sameAccount(stored(server = "https://other.example"), SERVER, "A"))
    }

    @Test
    fun anotherServersCopyIsDropped() = runTest {
        store.edit { stored(server = "https://other.example") }
        remote.list = Remote.Failed
        shopping().sync(SERVER)
        assertNull(store.read())
    }

    @Test
    fun aFailedCheckOfTheAccountTouchesNothing() = runTest {
        store.edit { stored(account = "B") }
        remote.account = Remote.Failed
        assertEquals(SyncOutcome.Failed, shopping().sync(SERVER))
        assertEquals(stored(account = "B"), store.read())
        assertEquals(0, remote.fetches)
    }

    @Test
    fun aSignOutDuringTheFetchWins() = runTest {
        val shopping = shopping()
        remote.gate = CompletableDeferred()
        val sync = async { shopping.sync(SERVER) }
        advanceUntilIdle()
        assertEquals(1, remote.fetches)
        shopping.signedOut(SignedOut.Reason.User)
        advanceUntilIdle()
        remote.gate!!.complete(Unit)
        assertEquals(SyncOutcome.Fenced, sync.await())
        assertNull(store.read())
    }

    @Test
    fun aFailedWriteIsNotASave() = runTest {
        file.failWrites = true
        assertEquals(SyncOutcome.Fenced, shopping().sync(SERVER))
        assertNull(store.read())
    }

    @Test
    fun foregroundRefreshesOnlineSignedInAndAtMostEveryFiveMinutes() = runTest {
        val shopping = shopping()
        shopping.foregrounded()
        advanceUntilIdle()
        assertEquals(1, remote.fetches)
        now += OfflineShopping.REFRESH_MILLIS - 1
        shopping.foregrounded()
        advanceUntilIdle()
        assertEquals(1, remote.fetches)
        now += 1
        online = false
        shopping.foregrounded()
        signedIn = null
        online = true
        shopping.foregrounded()
        advanceUntilIdle()
        assertEquals(1, remote.fetches)
        signedIn = SERVER
        shopping.foregrounded()
        advanceUntilIdle()
        assertEquals(2, remote.fetches)
    }

    @Test
    fun aStartupRefreshCountsTowardsTheLimit() = runTest {
        val shopping = shopping()
        shopping.refresh(SERVER)
        shopping.foregrounded()
        advanceUntilIdle()
        assertEquals(1, remote.fetches)
    }

    @Test
    fun anUnreadableFileReadsAsNoneAndIsDeleted() = runTest {
        file.text = "{not json"
        assertNull(store.read())
        assertNull(file.text)
    }

    @Test
    fun theAppFileReplacesItsCopyWhole() {
        val dir = Files.createTempDirectory("shopping").toFile()
        val disk = AppPrivateFile(File(dir, "offline/shopping.json"))
        assertNull(disk.read())
        disk.write("one")
        disk.write("two")
        assertEquals("two", disk.read())
        assertFalse(File(dir, "offline/shopping.json.tmp").exists())
        disk.delete()
        disk.delete()
        assertNull(disk.read())
        dir.deleteRecursively()
    }
}
