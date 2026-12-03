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
private val SESSION = Session(SERVER, TokenPair("SYNTHETIC-access", "SYNTHETIC-refresh", "SYNTHETIC-account"))

@OptIn(ExperimentalCoroutinesApi::class)
class ShareViewModelTest {
    @get:Rule
    val folder = TemporaryFolder()

    private val posts = mutableListOf<Pair<String, String>>()
    private var outcome: ShareOutcome = ShareOutcome.Started("j-1")
    private var session: () -> Session? = { SESSION }

    @Before
    fun setUp() = Dispatchers.setMain(UnconfinedTestDispatcher())

    @After
    fun tearDown() = Dispatchers.resetMain()

    private fun model(link: SharedLink = SharedLink.Found(LINK), saved: SavedStateHandle = SavedStateHandle()) =
        ShareViewModel(link, saved, { session() }, { server, url -> posts += server to url; outcome })

    /** A model whose user has tapped Import. */
    private fun confirmed(saved: SavedStateHandle = SavedStateHandle()) = model(saved = saved).apply { confirm() }

    @Test
    fun `nothing is posted until the user confirms`() {
        val vm = model()
        assertEquals(ShareState.Confirm(LINK), vm.state.value)
        vm.retry()
        assertEquals(ShareState.Confirm(LINK), vm.state.value)
        assertEquals(emptyList<Pair<String, String>>(), posts)
        vm.confirm()
        assertEquals(ShareState.Started(LINK), vm.state.value)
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
        val vm = ShareViewModel(SharedLink.Found(LINK), SavedStateHandle(), { SESSION }) { server, url ->
            posts += server to url
            gate.await()
        }
        vm.confirm()
        assertEquals(ShareState.Working(LINK), vm.state.value)
        vm.confirm()
        gate.complete(ShareOutcome.Started("j-1"))
        assertEquals(ShareState.Started(LINK), vm.state.value)
        assertEquals(1, posts.size)
    }

    @Test
    fun `no link posts nothing`() {
        val vm = model(SharedLink.None)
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
        assertEquals(ShareState.Unreachable(LINK), vm.state.value)
        outcome = ShareOutcome.Started("j-2")
        vm.retry()
        assertEquals(ShareState.Started(LINK), vm.state.value)
        assertEquals(2, posts.size)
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
        assertEquals(ShareState.Started(LINK), vm.state.value)
    }

    @Test
    fun `a restored sheet never posts twice`() {
        val saved = SavedStateHandle()
        confirmed(saved)
        val restored = model(saved = saved)
        assertEquals(ShareState.Started(LINK), restored.state.value)
        restored.confirm()
        assertEquals(1, posts.size)
    }

    @Test
    fun `a sheet restored before the tap asks again`() {
        val saved = SavedStateHandle()
        model(saved = saved)
        assertEquals(ShareState.Confirm(LINK), model(saved = saved).state.value)
        assertEquals(emptyList<Pair<String, String>>(), posts)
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
