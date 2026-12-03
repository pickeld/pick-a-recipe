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

    /** Per item id, the answer to its PATCH; Ok by default. [onPatch] runs before it is returned. */
    val patchReplies = mutableMapOf<Long, Remote<Unit>>()
    val patched = mutableListOf<QueuedToggle>()
    var onPatch: suspend () -> Unit = {}

    override suspend fun account(server: String) = account

    override suspend fun setChecked(server: String, toggle: QueuedToggle): Remote<Unit> {
        patched += toggle
        onPatch()
        return patchReplies[toggle.id] ?: Remote.Ok(Unit)
    }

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

    private fun toggle(id: Long, checked: Boolean = true, ts: String = "2026-12-03T09:00:00Z") = QueuedToggle(id, checked, ts)

    @Test
    fun aNewerTapOnTheSameItemReplacesTheQueuedOne() = runTest {
        store.edit { stored() }
        val shopping = shopping()
        shopping.toggle(SERVER, 11, true)
        now += 1000
        shopping.toggle(SERVER, 12, false)
        now += 1000
        val last = (shopping.toggle(SERVER, 11, false) as Toggled.Saved).stored
        assertEquals(
            listOf(QueuedToggle(12, false, "1970-01-01T00:16:41Z"), QueuedToggle(11, false, "1970-01-01T00:16:42Z")),
            last.toggles,
        )
        assertEquals(last, store.read())
        assertEquals(listOf(toggle(1), toggle(2, ts = "b")), listOf(toggle(1)).with(toggle(2, ts = "b")))
    }

    @Test
    fun noCheckOffWithoutAShownCopy() = runTest {
        assertEquals(Toggled.Gone, shopping().toggle(SERVER, 11, true))
        store.edit { stored(verified = false) }
        assertEquals(Toggled.Gone, shopping().toggle(SERVER, 11, true))
        assertEquals(Toggled.Gone, shopping().toggle("https://other.example", 11, true))
        assertEquals(stored(verified = false), store.read())
    }

    @Test
    fun queuedCheckOffsRegroupTheListAsTheWebDoes() {
        val shown = LIST.withToggles(listOf(toggle(11, true), toggle(12, false)))
        // Milk is open again under dairy, after produce's slot; tomatoes are in the cart.
        assertEquals(listOf("dairy"), shown.groups.map { it.aisle })
        assertEquals(listOf(12L), shown.groups.single().items.map { it.id })
        assertEquals(listOf(11L), shown.checked.map { it.id })
        assertEquals(LIST.excluded, shown.excluded)
        assertEquals(LIST, LIST.withToggles(emptyList()))
        val both = LIST.withToggles(listOf(toggle(12, false)))
        assertEquals(listOf("produce", "dairy"), both.groups.map { it.aisle })
    }

    @Test
    fun theFlushSendsEachCheckOffAndDropsWhatTheServerTookOrRefused() = runTest {
        store.edit { stored().copy(toggles = listOf(toggle(1), toggle(2), toggle(3), toggle(4), toggle(5))) }
        remote.patchReplies += mapOf(
            2L to Remote.Rejected(404),
            3L to Remote.Rejected(503),
            4L to Remote.Rejected(401),
            5L to Remote.Rejected(400),
        )
        assertEquals(SyncOutcome.Saved, shopping().sync(SERVER))
        assertEquals(listOf(1L, 2L, 3L, 4L, 5L), remote.patched.map { it.id })
        // A 5xx, and a 401 that is about the session, stay for the next try.
        assertEquals(listOf(toggle(3), toggle(4)), store.read()?.toggles)
        assertEquals(StoredShopping(SERVER, "A", true, now, LIST, listOf(toggle(3), toggle(4))), store.read())
    }

    @Test
    fun noAnswerStopsTheFlushAndKeepsTheRest() = runTest {
        store.edit { stored().copy(toggles = listOf(toggle(1), toggle(2), toggle(3))) }
        remote.patchReplies[2] = Remote.Failed
        shopping().sync(SERVER)
        assertEquals(listOf(1L, 2L), remote.patched.map { it.id })
        assertEquals(listOf(toggle(2), toggle(3)), store.read()?.toggles)
    }

    @Test
    fun aTapDuringTheFlushStaysQueued() = runTest {
        store.edit { stored().copy(toggles = listOf(toggle(1))) }
        val shopping = shopping()
        remote.onPatch = { shopping.toggle(SERVER, 1, false) }
        shopping.sync(SERVER)
        assertEquals(listOf(1L), remote.patched.map { it.id })
        assertEquals(listOf(QueuedToggle(1, false, "1970-01-01T00:16:40Z")), store.read()?.toggles)
    }

    @Test
    fun anotherAccountsQueueIsNeverSent() = runTest {
        store.edit { stored(account = "B").copy(toggles = listOf(toggle(1))) }
        shopping().sync(SERVER)
        assertTrue(remote.patched.isEmpty())
        assertEquals(StoredShopping(SERVER, "A", true, now, LIST), store.read())
    }

    @Test
    fun readyWaitsForAQueueAndOnlyForOne() = runTest {
        val shopping = shopping()
        shopping.ready(SERVER)
        // No queue: the refresh runs in the background, after startup goes on.
        assertEquals(0, remote.fetches)
        advanceUntilIdle()
        assertEquals(1, remote.fetches)
        store.edit { stored().copy(toggles = listOf(toggle(1))) }
        shopping.ready(SERVER)
        assertEquals(listOf(1L), remote.patched.map { it.id })
        assertEquals(emptyList<QueuedToggle>(), store.read()?.toggles)
    }

    @Test
    fun readyGivesUpOnAFlushThatHangs() = runTest {
        store.edit { stored().copy(toggles = listOf(toggle(1))) }
        remote.onPatch = { kotlinx.coroutines.awaitCancellation() }
        shopping().ready(SERVER)
        assertEquals(OfflineShopping.FLUSH_WAIT_MILLIS, testScheduler.currentTime)
        assertEquals(listOf(toggle(1)), store.read()?.toggles)
    }

    @Test
    fun amountsReadAsTheWebWritesThem() {
        assertEquals("2.5 kg", amountText(2.5, "kg"))
        assertEquals("3", amountText(3.0, ""))
        assertEquals("0.333 cup", amountText(1.0 / 3, "cup"))
        assertNull(amountText(null, "kg"))
    }

    @Test
    fun aCheckOffTheDeviceCouldNotWriteChangesNothing() = runTest {
        store.edit { stored().copy(toggles = listOf(toggle(12))) }
        val before = store.read()
        file.failWrites = true
        assertEquals(Toggled.NotSaved, shopping().toggle(SERVER, 11, true))
        assertEquals(before, store.read())
    }

    @Test
    fun nothingUnsentMeansNoFlushAndNoQuestion() = runTest {
        store.edit { stored() }
        assertEquals(0, shopping().unsent())
        assertTrue(remote.patched.isEmpty())
        assertEquals(0, remote.fetches)
    }

    @Test
    fun unsentFlushesFirstAndCountsWhatIsLeft() = runTest {
        store.edit { stored().copy(toggles = listOf(toggle(1), toggle(2))) }
        remote.patchReplies[2] = Remote.Rejected(503)
        assertEquals(1, shopping().unsent())
        assertEquals(listOf(1L, 2L), remote.patched.map { it.id })
        assertEquals(listOf(toggle(2)), store.read()?.toggles)
        remote.patchReplies.clear()
        assertEquals(0, shopping().unsent())
    }

    @Test
    fun discardWipesTheQueueToo() = runTest {
        store.edit { stored().copy(toggles = listOf(toggle(1))) }
        shopping().discard()
        assertNull(store.read())
    }
}
