package com.pickel.pickarecipe.share

import androidx.datastore.preferences.core.PreferenceDataStoreFactory
import androidx.lifecycle.SavedStateHandle
import com.pickel.pickarecipe.auth.AuthApi
import com.pickel.pickarecipe.auth.MemoryPending
import com.pickel.pickarecipe.auth.MemorySessions
import com.pickel.pickarecipe.auth.Session
import com.pickel.pickarecipe.auth.SessionManager
import com.pickel.pickarecipe.auth.TokenPair
import com.pickel.pickarecipe.server.ServerStore
import java.io.File
import java.io.IOException
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.test.TestCoroutineScheduler
import kotlinx.coroutines.test.UnconfinedTestDispatcher
import kotlinx.coroutines.test.resetMain
import kotlinx.coroutines.test.setMain
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Before
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder

private const val SERVER = "https://recipes.example.com"
private const val LINK = "https://example.com/r"
private val ITEM = Shared.Link(LINK)
private val SESSION = Session(SERVER, TokenPair("SYNTHETIC-access", "SYNTHETIC-refresh", "SYNTHETIC-account"))

@OptIn(ExperimentalCoroutinesApi::class)
class ShareViewModelTest {
    @get:Rule
    val folder = TemporaryFolder()

    private val posts = mutableListOf<Pair<String, String>>()
    private val keys = mutableListOf<String>()
    private var outcome: ShareOutcome = ShareOutcome.Started("j-1")
    private val outcomes = ArrayDeque<ShareOutcome>()
    private var session: () -> Session? = { SESSION }
    private var made = 0
    private val scheduler = TestCoroutineScheduler()
    private val started = ShareState.Started(ITEM, SERVER, "j-1")

    @Before
    fun setUp() = Dispatchers.setMain(UnconfinedTestDispatcher(scheduler))

    @After
    fun tearDown() = Dispatchers.resetMain()

    private fun model(shared: Shared = ITEM, saved: SavedStateHandle = SavedStateHandle()) =
        ShareViewModel(
            shared,
            saved,
            { session() },
            { server, item, key, _ ->
                posts += server to ((item as? Shared.Link)?.url ?: item.toString())
                keys += key
                outcomes.removeFirstOrNull() ?: outcome
            },
            newKey = { "key-${++made}" },
            now = { scheduler.currentTime },
        )

    /** A model whose user has tapped Import. */
    private fun confirmed(saved: SavedStateHandle = SavedStateHandle()) = model(saved = saved).apply { confirm() }

    @Test
    fun `nothing is posted until the user confirms`() {
        val vm = model()
        assertEquals(ShareState.Confirm(ITEM), vm.state.value)
        vm.retry()
        assertEquals(ShareState.Confirm(ITEM), vm.state.value)
        assertEquals(emptyList<Pair<String, String>>(), posts)
        vm.confirm()
        assertEquals(started, vm.state.value)
        assertEquals(listOf(SERVER to LINK), posts)
    }

    @Test
    fun `cancelling without confirming never reads the session or posts`() {
        var reads = 0
        session = { reads++; SESSION }
        model()
        assertEquals(0, reads)
        assertEquals(emptyList<Pair<String, String>>(), posts)
    }

    @Test
    fun `one tap posts once`() {
        val vm = confirmed()
        vm.confirm()
        vm.retry()
        assertEquals(listOf(SERVER to LINK), posts)
    }

    @Test
    fun `a second tap while the first is in flight posts once`() {
        val gate = CompletableDeferred<ShareOutcome>()
        val vm = ShareViewModel(ITEM, SavedStateHandle(), { SESSION }, { server, item, _, _ ->
            posts += server to (item as Shared.Link).url
            gate.await()
        })
        vm.confirm()
        assertEquals(ShareState.Working(ITEM), vm.state.value)
        vm.confirm()
        gate.complete(ShareOutcome.Started("j-1"))
        assertEquals(started, vm.state.value)
        assertEquals(1, posts.size)
    }

    @Test
    fun `no link posts nothing`() {
        val vm = model(Shared.None)
        vm.confirm()
        assertEquals(ShareState.NoLink, vm.state.value)
        assertEquals(emptyList<Pair<String, String>>(), posts)
    }

    @Test
    fun `signed out asks to open the app and posts nothing`() {
        session = { null }
        assertEquals(ShareState.SignedOut, confirmed().state.value)
        assertEquals(emptyList<Pair<String, String>>(), posts)
    }

    @Test
    fun `the server ending the session asks to sign in`() {
        outcome = ShareOutcome.SignedOut
        assertEquals(ShareState.SignedOut, confirmed().state.value)
    }

    @Test
    fun `unreachable offers a retry that posts again`() {
        outcome = ShareOutcome.Unreachable
        val vm = confirmed()
        assertEquals(ShareState.Unreachable(ITEM), vm.state.value)
        outcome = ShareOutcome.Started("j-1")
        vm.retry()
        assertEquals(started, vm.state.value)
        assertEquals(2, posts.size)
    }

    @Test
    fun `every try of one share sends the same key`() {
        outcome = ShareOutcome.Unreachable
        val vm = confirmed()
        vm.retry()
        outcome = ShareOutcome.Started("j-1")
        vm.retry()
        assertEquals(listOf("key-1", "key-1", "key-1"), keys)
    }

    @Test
    fun `a restored sheet keeps the key`() {
        val saved = SavedStateHandle()
        outcome = ShareOutcome.Unreachable
        confirmed(saved)
        model(saved = saved).apply { confirm() }
        assertEquals(listOf("key-1", "key-1"), keys)
    }

    @Test
    fun `another share gets another key`() {
        confirmed()
        confirmed()
        assertEquals(listOf("key-1", "key-2"), keys)
    }

    @Test
    fun `an account switch between tries goes back to confirm, and the tap mints a new key`() {
        outcome = ShareOutcome.Unreachable
        val vm = confirmed()
        session = { SESSION.copy(pair = TokenPair("SYNTHETIC-access-b", "SYNTHETIC-refresh-b", "SYNTHETIC-account-b")) }
        vm.retry()
        assertEquals(ShareState.Confirm(ITEM, switchedTo = SERVER), vm.state.value)
        assertEquals(listOf("key-1"), keys)
        outcome = ShareOutcome.Started("j-1")
        vm.confirm()
        assertEquals(started, vm.state.value)
        assertEquals(listOf("key-1", "key-2"), keys)
    }

    @Test
    fun `the same account keeps the key across a token refresh`() {
        outcome = ShareOutcome.Unreachable
        val vm = confirmed()
        session = { SESSION.copy(pair = TokenPair("SYNTHETIC-access-2", "SYNTHETIC-refresh-2", "SYNTHETIC-account")) }
        outcome = ShareOutcome.Started("j-1")
        vm.retry()
        assertEquals(started, vm.state.value)
        assertEquals(listOf("key-1", "key-1"), keys)
    }

    @Test
    fun `another server with the same account id goes back to confirm`() {
        outcome = ShareOutcome.Unreachable
        val vm = confirmed()
        session = { SESSION.copy(server = "https://other.example.com") }
        vm.retry()
        assertEquals(ShareState.Confirm(ITEM, switchedTo = "https://other.example.com"), vm.state.value)
        assertEquals(1, posts.size)
    }

    @Test
    fun `without an account id the sign-in's profile tells accounts apart`() {
        val legacy = Session(SERVER, TokenPair("SYNTHETIC-access", "SYNTHETIC-refresh"), "p_a")
        session = { legacy }
        outcome = ShareOutcome.Unreachable
        val vm = confirmed()
        vm.retry()
        assertEquals(listOf("key-1", "key-1"), keys)
        session = { legacy.copy(profile = "p_b") }
        vm.retry()
        assertEquals(ShareState.Confirm(ITEM, switchedTo = SERVER), vm.state.value)
        assertEquals(2, keys.size)
    }

    @Test
    fun `a restored sheet keeps the account binding`() {
        val saved = SavedStateHandle()
        outcome = ShareOutcome.Unreachable
        confirmed(saved)
        session = { SESSION.copy(pair = TokenPair("SYNTHETIC-access-b", "SYNTHETIC-refresh-b", "SYNTHETIC-account-b")) }
        val restored = model(saved = saved).apply { confirm() }
        assertEquals(ShareState.Confirm(ITEM, switchedTo = SERVER), restored.state.value)
        assertEquals(listOf("key-1"), keys)
    }

    @Test
    fun `a switch during an auto-wait posts nothing more`() {
        outcomes += ShareOutcome.Busy(5_000)
        val vm = confirmed()
        session = { SESSION.copy(pair = TokenPair("SYNTHETIC-access-b", "SYNTHETIC-refresh-b", "SYNTHETIC-account-b")) }
        scheduler.advanceUntilIdle()
        assertEquals(ShareState.Confirm(ITEM, switchedTo = SERVER), vm.state.value)
        assertEquals(1, posts.size)
    }

    @Test
    fun `a short Retry-After is waited out behind the progress bar`() {
        outcomes += ShareOutcome.Busy(5_000)
        val vm = confirmed()
        assertEquals(ShareState.Working(ITEM), vm.state.value)
        scheduler.advanceTimeBy(4_999)
        assertEquals(1, posts.size)
        scheduler.advanceTimeBy(2)
        assertEquals(started, vm.state.value)
        assertEquals(listOf("key-1", "key-1"), keys)
    }

    @Test
    fun `a server that stays busy ends in Busy`() {
        outcome = ShareOutcome.Busy(5_000)
        val vm = confirmed()
        scheduler.advanceUntilIdle()
        assertEquals(ShareState.Busy(ITEM), vm.state.value)
        assertEquals(1 + ShareViewModel.AUTO_WAITS, posts.size)
    }

    @Test
    fun `Retry after a long Retry-After waits out the rest of it`() {
        outcomes += ShareOutcome.Busy(60_000)
        val vm = confirmed()
        assertEquals(ShareState.Busy(ITEM), vm.state.value)
        scheduler.advanceTimeBy(20_000)
        vm.retry()
        assertEquals(ShareState.Working(ITEM), vm.state.value)
        scheduler.advanceTimeBy(39_999)
        assertEquals(1, posts.size)
        scheduler.advanceTimeBy(2)
        assertEquals(started, vm.state.value)
        assertEquals(2, posts.size)
    }

    @Test
    fun `Retry once the wait is over posts at once`() {
        outcomes += ShareOutcome.Busy(60_000)
        val vm = confirmed()
        scheduler.advanceTimeBy(61_000)
        vm.retry()
        assertEquals(started, vm.state.value)
    }

    @Test
    fun `refused is final`() {
        outcome = ShareOutcome.Refused
        val vm = confirmed()
        assertEquals(ShareState.Refused, vm.state.value)
        vm.retry()
        vm.confirm()
        assertEquals(1, posts.size)
    }

    @Test
    fun `unreadable storage offers a retry`() {
        session = { throw IOException("disk") }
        val vm = confirmed()
        assertEquals(ShareState.StorageFailed, vm.state.value)
        session = { SESSION }
        vm.retry()
        assertEquals(started, vm.state.value)
    }

    @Test
    fun `a restored sheet never posts twice`() {
        val saved = SavedStateHandle()
        confirmed(saved)
        val restored = model(saved = saved)
        // Open still knows which job to show.
        assertEquals(started, restored.state.value)
        restored.confirm()
        assertEquals(1, posts.size)
    }

    @Test
    fun `a sheet restored before the tap asks again`() {
        val saved = SavedStateHandle()
        model(saved = saved)
        assertEquals(ShareState.Confirm(ITEM), model(saved = saved).state.value)
        assertEquals(emptyList<Pair<String, String>>(), posts)
    }

    private val photos = Shared.Photos(listOf("content://media/1", "content://media/2"))

    @Test
    fun `shared photos wait for the tap, then open their staged batch`() {
        outcome = ShareOutcome.Staged("tok")
        val vm = model(photos)
        assertEquals(ShareState.Confirm(photos), vm.state.value)
        assertEquals(0, posts.size)
        vm.confirm()
        assertEquals(ShareState.Staged(SERVER, "tok"), vm.state.value)
        assertEquals(1, posts.size)
    }

    @Test
    fun `a restored sheet reopens the staged batch and uploads nothing`() {
        val saved = SavedStateHandle()
        outcome = ShareOutcome.Staged("tok")
        model(photos, saved).confirm()
        assertEquals(ShareState.Staged(SERVER, "tok"), model(photos, saved).apply { confirm(); retry() }.state.value)
        assertEquals(1, posts.size)
    }

    @Test
    fun `an account switch before a photo retry goes back to confirm`() {
        outcome = ShareOutcome.Unreachable
        val vm = model(photos).apply { confirm() }
        assertEquals(ShareState.Unreachable(photos), vm.state.value)
        session = { SESSION.copy(pair = TokenPair("SYNTHETIC-access-b", "SYNTHETIC-refresh-b", "SYNTHETIC-account-b")) }
        vm.retry()
        assertEquals(ShareState.Confirm(photos, switchedTo = SERVER), vm.state.value)
        assertEquals(1, posts.size)
    }

    @Test
    fun `a file problem is final`() {
        outcome = ShareOutcome.Failed(FileProblem.Unreadable)
        val vm = model(Shared.Pdf("content://docs/r.pdf")).apply { confirm() }
        assertEquals(ShareState.Failed(FileProblem.Unreadable), vm.state.value)
        vm.retry()
        vm.confirm()
        assertEquals(1, posts.size)
    }

    @Test
    fun `an unsupported share says so and posts nothing`() {
        val vm = model(Shared.Unsupported)
        assertEquals(ShareState.Failed(FileProblem.Unsupported), vm.state.value)
        vm.confirm()
        assertEquals(0, posts.size)
    }

    private fun <T> withStores(block: suspend (SessionManager, ServerStore, MemorySessions) -> T): T {
        val scope = CoroutineScope(Dispatchers.IO + SupervisorJob())
        try {
            val servers = ServerStore(PreferenceDataStoreFactory.create(scope = scope) { File(folder.root, "server.preferences_pb") })
            val stored = MemorySessions()
            val manager = SessionManager(stored, MemoryPending(), AuthApi("ua", "device"))
            return runBlocking { block(manager, servers, stored) }
        } finally {
            scope.cancel()
        }
    }

    @Test
    fun `a cold process selects the saved server and reads its session`() = withStores { manager, servers, stored ->
        servers.save(SERVER)
        stored.value = SESSION
        assertEquals(SESSION, selectedSession(manager, servers))
        assertEquals(SERVER, manager.state.value.server)
    }

    @Test
    fun `no saved server is signed out`() = withStores { manager, servers, stored ->
        stored.value = SESSION
        assertNull(selectedSession(manager, servers))
    }

    @Test
    fun `another server's stored pair is never used`() = withStores { manager, servers, stored ->
        servers.save("https://other.example.com")
        stored.value = SESSION
        assertNull(selectedSession(manager, servers))
    }

    @Test
    fun `a running app's selected server wins over the saved one`() = withStores { manager, servers, stored ->
        manager.selectServer(SERVER)
        servers.save("https://other.example.com")
        stored.value = SESSION
        assertEquals(SESSION, selectedSession(manager, servers))
    }
}
