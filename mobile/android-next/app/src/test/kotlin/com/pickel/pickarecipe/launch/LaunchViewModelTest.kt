package com.pickel.pickarecipe.launch

import androidx.datastore.core.DataStore
import androidx.datastore.preferences.core.PreferenceDataStoreFactory
import androidx.datastore.preferences.core.Preferences
import com.pickel.pickarecipe.server.HandshakeClient
import com.pickel.pickarecipe.server.ServerStore
import com.pickel.pickarecipe.server.appUserAgent
import com.pickel.pickarecipe.server.fixture
import com.pickel.pickarecipe.server.serverCorruptionHandler
import com.pickel.pickarecipe.webview.WebViewVersion
import java.io.File
import java.io.IOException
import java.util.concurrent.ConcurrentHashMap
import java.util.concurrent.CountDownLatch
import java.util.concurrent.Executors
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicInteger
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.asCoroutineDispatcher
import kotlinx.coroutines.cancel
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.test.resetMain
import kotlinx.coroutines.test.setMain
import kotlinx.coroutines.withTimeout
import mockwebserver3.Dispatcher
import mockwebserver3.MockResponse
import mockwebserver3.MockWebServer
import mockwebserver3.RecordedRequest
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Before
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder

/** Startup against a real MockWebServer and a file store; the main dispatcher is one thread. */
class LaunchViewModelTest {
    @get:Rule
    val folder = TemporaryFolder()

    private val mainExecutor = Executors.newSingleThreadExecutor()
    private val main = mainExecutor.asCoroutineDispatcher()
    private val io = CoroutineScope(Dispatchers.IO + SupervisorJob())
    private val server = MockWebServer()

    /** Per server path: a gate the reply waits on, a latch for "request arrived", and a hit count. */
    private val gates = ConcurrentHashMap<String, CountDownLatch>()
    private val arrived = ConcurrentHashMap<String, CountDownLatch>()
    private val hits = ConcurrentHashMap<String, AtomicInteger>()
    private var webView: String? = "131.0.6778.135"

    @Before
    fun setUp() {
        Dispatchers.setMain(main)
        server.dispatcher = object : Dispatcher() {
            override fun dispatch(request: RecordedRequest): MockResponse {
                val key = request.url.encodedPath.removeSuffix("/api/app/handshake")
                hits.getOrPut(key) { AtomicInteger() }.incrementAndGet()
                arrived[key]?.countDown()
                gates[key]?.await(20, TimeUnit.SECONDS)
                return MockResponse.Builder().code(200).body(fixture()).build()
            }
        }
        server.start()
    }

    @After
    fun tearDown() {
        Dispatchers.resetMain()
        server.close()
        io.cancel()
        mainExecutor.shutdownNow()
    }

    private fun base(name: String) = server.url("/$name").toString().trimEnd('/')

    private fun hold(name: String) {
        gates["/$name"] = CountDownLatch(1)
        arrived["/$name"] = CountDownLatch(1)
    }

    private fun release(name: String) = gates.getValue("/$name").countDown()

    private fun awaitArrival(name: String) = arrived.getValue("/$name").await(10, TimeUnit.SECONDS)

    private fun hitsOf(name: String) = hits["/$name"]?.get() ?: 0

    private fun dataStore(name: String = "server") = PreferenceDataStoreFactory.create(
        corruptionHandler = serverCorruptionHandler(),
        scope = io,
    ) { File(folder.root, "$name.preferences_pb") }

    private fun <T> onMain(block: () -> T): T = runBlocking(main) { block() }

    // This server tells the addresses apart by path, so most tests allow sub-paths.
    private fun viewModel(store: ServerStore, subPaths: Boolean = true) = onMain {
        LaunchViewModel(
            store, HandshakeClient(appUserAgent(5)), { WebViewVersion.isSupported(webView) },
            versionCode = 5, debug = false, subPathsSupported = subPaths,
        )
    }

    private fun LaunchViewModel.await(predicate: (LaunchState) -> Boolean): LaunchState = runBlocking {
        try {
            withTimeout(15_000) { state.first(predicate) }
        } catch (e: Exception) {
            throw AssertionError("timed out; state=${state.value}", e)
        }
    }

    /** Lets a released reply reach the view model, if it still listens. */
    private fun settle() {
        Thread.sleep(500)
        onMain { }
    }

    private fun read(store: ServerStore) = runBlocking { store.read() }

    @Test
    fun staleSuccessAfterChangeServerDoesNotWin() {
        val a = base("a")
        val b = base("b")
        val store = ServerStore(dataStore())
        runBlocking { store.save(a) }
        hold("a")
        val vm = viewModel(store)
        awaitArrival("a")
        assertEquals(LaunchState.Checking(a), vm.state.value)

        onMain { vm.changeServer() }
        assertEquals(LaunchState.Picker(a), vm.state.value)
        onMain { vm.submit(b) }
        vm.await { it is LaunchState.Ready }
        release("a")
        settle()

        assertEquals(LaunchState.Ready(b), vm.state.value)
        assertEquals(b, read(store))
    }

    @Test
    fun changeServerDuringACheckKeepsThePickerAndTheSavedAddress() {
        val a = base("a")
        val b = base("b")
        val store = ServerStore(dataStore())
        runBlocking { store.save(a) }
        val vm = viewModel(store)
        vm.await { it is LaunchState.Ready }

        hold("b")
        onMain { vm.submit(b) }
        awaitArrival("b")
        onMain { vm.changeServer() }
        release("b")
        settle()

        assertEquals(LaunchState.Picker(b), vm.state.value)
        assertEquals(a, read(store))
    }

    @Test
    fun retryAfterAWriteFailureWritesWithoutANewRequest() {
        val b = base("b")
        val real = dataStore()
        val failures = AtomicInteger(1)
        val flaky = object : DataStore<Preferences> by real {
            override suspend fun updateData(transform: suspend (t: Preferences) -> Preferences): Preferences {
                if (failures.getAndDecrement() > 0) throw IOException("disk full")
                return real.updateData(transform)
            }
        }
        val store = ServerStore(flaky)
        val vm = viewModel(store)
        vm.await { it is LaunchState.Picker }

        onMain { vm.submit(b) }
        vm.await { it == LaunchState.Blocked(BlockReason.StorageWrite) }
        onMain { vm.retry() }

        assertEquals(LaunchState.Ready(b), vm.await { it is LaunchState.Ready })
        assertEquals(1, hitsOf("b"))
        assertEquals(b, read(store))
    }

    @Test
    fun webViewGateComesAfterTheSaveAndRetryRechecksOnlyTheProvider() {
        val b = base("b")
        webView = "110.0.5481.153"
        val store = ServerStore(dataStore())
        val vm = viewModel(store)
        vm.await { it is LaunchState.Picker }

        onMain { vm.submit(b) }
        vm.await { it == LaunchState.Blocked(BlockReason.WebView) }
        assertEquals(b, read(store))

        webView = "111.0.0.0"
        onMain { vm.retry() }
        assertEquals(LaunchState.Ready(b), vm.await { it is LaunchState.Ready })
        assertEquals(1, hitsOf("b"))
    }

    @Test
    fun invalidStoredValueOpensThePickerWithoutShowingIt() {
        val store = ServerStore(dataStore())
        runBlocking { store.save("https://bob:hunter2@exa mple.com") }
        val vm = viewModel(store)

        assertEquals(LaunchState.Picker(input = "", invalid = true), vm.await { it !is LaunchState.Reading })
    }

    @Test
    fun aDoubleSubmitSendsOneRequest() {
        val b = base("b")
        hold("b")
        val vm = viewModel(ServerStore(dataStore()))
        vm.await { it is LaunchState.Picker }

        // Two taps, the second once the first request is on the wire.
        onMain { vm.submit(b) }
        awaitArrival("b")
        onMain { vm.submit(b) }
        release("b")
        vm.await { it is LaunchState.Ready }
        settle()

        assertEquals(1, hitsOf("b"))
    }

    @Test
    fun aCorruptStoreOpensThePicker() {
        File(folder.root, "corrupt.preferences_pb").writeBytes(byteArrayOf(0x0a, 0x7f, 0x01, 0x02, 0x03))
        val vm = viewModel(ServerStore(dataStore("corrupt")))

        assertEquals(LaunchState.Picker(), vm.await { it !is LaunchState.Reading })
    }

    @Test
    fun aStoreReadErrorOffersChangeServer() {
        val failing = object : DataStore<Preferences> by dataStore() {
            override val data = kotlinx.coroutines.flow.flow<Preferences> { throw IOException("unreadable") }
        }
        val vm = viewModel(ServerStore(failing))

        val blocked = vm.await { it !is LaunchState.Reading } as LaunchState.Blocked
        assertEquals(BlockReason.StorageRead, blocked.reason)
        assertEquals(true, blocked.reason.canChangeServer)
        onMain { vm.changeServer() }
        assertEquals(LaunchState.Picker(), vm.state.value)
    }

    @Test
    fun aServerUnderASubPathIsRefusedBeforeAnyRequest() {
        val b = base("b")
        val vm = viewModel(ServerStore(dataStore()), subPaths = false)
        vm.await { it is LaunchState.Picker }

        onMain { vm.submit(b) }
        assertEquals(LaunchState.Picker(b, subPath = true), vm.state.value)
        assertEquals(0, hitsOf("b"))
    }

    @Test
    fun aSavedServerUnderASubPathOpensThePicker() {
        val b = base("b")
        val store = ServerStore(dataStore())
        runBlocking { store.save(b) }
        val vm = viewModel(store, subPaths = false)

        assertEquals(LaunchState.Picker(b, subPath = true), vm.await { it !is LaunchState.Reading })
        assertEquals(0, hitsOf("b"))
    }
}
