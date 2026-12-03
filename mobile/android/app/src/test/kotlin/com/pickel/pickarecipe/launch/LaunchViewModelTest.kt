package com.pickel.pickarecipe.launch

import androidx.datastore.core.DataStore
import androidx.datastore.preferences.core.PreferenceDataStoreFactory
import androidx.datastore.preferences.core.Preferences
import androidx.lifecycle.viewModelScope
import com.pickel.pickarecipe.auth.AUTH_STATUS_PATH
import com.pickel.pickarecipe.auth.AuthApi
import com.pickel.pickarecipe.auth.AuthCallback
import com.pickel.pickarecipe.auth.BrowserOutcome
import com.pickel.pickarecipe.auth.CallbackProblem
import com.pickel.pickarecipe.auth.Hold
import com.pickel.pickarecipe.auth.LOGIN_PATH
import com.pickel.pickarecipe.auth.LOGIN_URL_PATH
import com.pickel.pickarecipe.auth.LOGOUT_PATH
import com.pickel.pickarecipe.auth.ME_PATH
import com.pickel.pickarecipe.auth.MemoryPending
import com.pickel.pickarecipe.auth.MemorySignOutNote
import com.pickel.pickarecipe.auth.MemorySessions
import com.pickel.pickarecipe.auth.PendingSignIn
import com.pickel.pickarecipe.auth.REFRESH_PATH
import com.pickel.pickarecipe.auth.Session
import com.pickel.pickarecipe.auth.SessionManager
import com.pickel.pickarecipe.auth.SessionPersistence
import com.pickel.pickarecipe.auth.TOKEN_PATH
import com.pickel.pickarecipe.auth.TokenPair
import com.pickel.pickarecipe.auth.authorizedClient
import com.pickel.pickarecipe.server.AuthOptions
import com.pickel.pickarecipe.server.HandshakeClient
import com.pickel.pickarecipe.server.LegacyImport
import com.pickel.pickarecipe.server.ServerStore
import com.pickel.pickarecipe.server.appUserAgent
import com.pickel.pickarecipe.server.fixture
import com.pickel.pickarecipe.server.serverCorruptionHandler
import com.pickel.pickarecipe.webview.WebViewVersion
import java.io.File
import java.io.IOException
import java.util.concurrent.ConcurrentHashMap
import java.util.concurrent.CopyOnWriteArrayList
import java.util.concurrent.CountDownLatch
import java.util.concurrent.Executors
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicInteger
import java.util.concurrent.atomic.AtomicLong
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.asCoroutineDispatcher
import kotlinx.coroutines.cancel
import kotlinx.coroutines.job
import kotlinx.coroutines.joinAll
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.flow.take
import kotlinx.coroutines.flow.toList
import kotlinx.coroutines.launch
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.test.resetMain
import kotlinx.coroutines.test.setMain
import kotlinx.coroutines.withTimeout
import kotlinx.coroutines.withTimeoutOrNull
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import mockwebserver3.Dispatcher
import mockwebserver3.MockResponse
import mockwebserver3.MockWebServer
import mockwebserver3.RecordedRequest
import mockwebserver3.SocketEffect
import okhttp3.OkHttpClient
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder

private const val HANDSHAKE = "/api/app/handshake"
private const val ME = """{"username":"cook","is_admin":false}"""
private val OLD = TokenPair("SYNTHETIC-old-access", "SYNTHETIC-old-refresh", "SYNTHETIC-account")

/** contracts/fixtures/token-pair.v1.json */
private val NEW = TokenPair("SYNTHETIC-access", "SYNTHETIC-refresh", "SYNTHETIC-account")
private val TOKENS = LaunchViewModelTest::class.java.classLoader!!.getResource("token-pair.v1.json")!!.readText()
private val PAIR_B = TokenPair("SYNTHETIC-b-access", "SYNTHETIC-b-refresh")
private val TOKENS_B = """{"access_token":"${PAIR_B.accessToken}","refresh_token":"${PAIR_B.refreshToken}","token_type":"Bearer","expires_in":900}"""

/** contracts/fixtures/login-url.v1.json */
private val LOGIN_URL = LaunchViewModelTest::class.java.classLoader!!.getResource("login-url.v1.json")!!.readText()
private const val STATE = "SYNTHETIC-012345678901234567890123456789012"
private const val STATE_B = "SYNTHETIC-b-12345678901234567890123456789012"
private const val AUTH_URL = "https://idp.example.test/authorize?response_type=code&client_id=synthetic-client" +
    "&redirect_uri=https%3A%2F%2Frecipes.example.test%2Fauth%2Fcallback&scope=openid&state=$STATE"

private typealias Reply = () -> MockResponse

private fun reply(code: Int, body: String = "", vararg headers: Pair<String, String>): Reply = {
    MockResponse.Builder().code(code).body(body).apply { headers.forEach { (k, v) -> addHeader(k, v) } }.build()
}

/** Startup against a real MockWebServer, file and memory stores, and the real session manager; main is one thread. */
@OptIn(ExperimentalCoroutinesApi::class)
class LaunchViewModelTest {
    @get:Rule
    val folder = TemporaryFolder()

    private val mainExecutor = Executors.newSingleThreadExecutor()
    private val main = mainExecutor.asCoroutineDispatcher()
    private val io = CoroutineScope(Dispatchers.IO + SupervisorJob())
    private val server = MockWebServer()

    /** Per key (the base for a handshake, else the path): a gate the reply waits on, "request arrived", and a hit count. */
    private val gates = ConcurrentHashMap<String, CountDownLatch>()
    private val arrived = ConcurrentHashMap<String, CountDownLatch>()
    private val hits = ConcurrentHashMap<String, AtomicInteger>()
    private val routes = ConcurrentHashMap<String, ArrayDeque<Reply>>()
    private val requests = CopyOnWriteArrayList<RecordedRequest>()
    private var webView: String? = "131.0.6778.135"
    private var handshake = fixture()
    private var meTimeoutMillis = 10_000L
    private val now = AtomicLong(1_000_000)

    /** A reply chosen from the request itself, ahead of [routes]; null leaves it to them. */
    @Volatile private var intercept: (RecordedRequest) -> MockResponse? = { null }

    private val sessions = MemorySessions()
    private val pending = MemoryPending()
    private val api = AuthApi(appUserAgent(5), "Pixel 9")
    private val manager = SessionManager(sessions, pending, api)

    @Before
    fun setUp() {
        Dispatchers.setMain(main)
        server.dispatcher = object : Dispatcher() {
            override fun dispatch(request: RecordedRequest): MockResponse {
                requests += request
                val path = request.url.encodedPath
                val key = path.removeSuffix(HANDSHAKE)
                hits.getOrPut(key) { AtomicInteger() }.incrementAndGet()
                arrived[key]?.countDown()
                gates[key]?.await(20, TimeUnit.SECONDS)
                if (path.endsWith(HANDSHAKE)) return MockResponse.Builder().code(200).body(handshake).build()
                intercept(request)?.let { return it }
                val queue = routes[path] ?: return MockResponse(404)
                return synchronized(queue) { if (queue.size > 1) queue.removeFirst() else queue.first() }()
            }
        }
        server.start()
    }

    /** Every view model a test made, so [tearDown] can stop its coroutines. */
    private val made = CopyOnWriteArrayList<LaunchViewModel>()

    /**
     * Stops everything that could still touch Dispatchers.Main before resetting it. A coroutine left running
     * from one test would otherwise dispatch to Main while the next test's setMain writes it, and
     * kotlinx-coroutines-test fails that setMain with "Dispatchers.Main is used concurrently with setting it".
     */
    @After
    fun tearDown() {
        gates.values.forEach(CountDownLatch::countDown)
        server.close()
        val jobs = made.map { it.viewModelScope.coroutineContext.job } + io.coroutineContext.job
        jobs.forEach { it.cancel() }
        runBlocking { withTimeoutOrNull(10_000) { jobs.joinAll() } }
        Dispatchers.resetMain()
        mainExecutor.shutdownNow()
        mainExecutor.awaitTermination(10, TimeUnit.SECONDS)
    }

    private fun base(name: String) = server.url("/$name").toString().trimEnd('/')

    /** Replies for `/<name><path>` in order; the last one repeats. */
    private fun on(name: String, path: String, vararg replies: Reply) {
        routes["/$name$path"] = ArrayDeque(replies.toList())
    }

    private fun hold(key: String) {
        gates["/$key"] = CountDownLatch(1)
        arrived["/$key"] = CountDownLatch(1)
    }

    private fun release(key: String) = gates.getValue("/$key").countDown()

    private fun awaitArrival(key: String) = arrived.getValue("/$key").await(10, TimeUnit.SECONDS)

    private fun hitsOf(key: String) = hits["/$key"]?.get() ?: 0

    private fun sent(name: String, path: String) = requests.filter { it.url.encodedPath == "/$name$path" }

    private fun dataStore(name: String = "server") = PreferenceDataStoreFactory.create(
        corruptionHandler = serverCorruptionHandler(),
        scope = io,
    ) { File(folder.root, "$name.preferences_pb") }

    private fun <T> onMain(block: () -> T): T = runBlocking(main) { block() }

    // This server tells the addresses apart by path, so most tests allow sub-paths.
    private fun viewModel(
        store: ServerStore,
        entry: LaunchEntry = LaunchEntry.Start,
        sessionManager: SessionManager = manager,
        subPaths: Boolean = true,
        legacy: LegacyImport = LegacyImport.None,
    ) = onMain {
        val authorized = OkHttpClient.Builder().callTimeout(meTimeoutMillis, TimeUnit.MILLISECONDS).build()
        LaunchViewModel(
            store,
            HandshakeClient(appUserAgent(5)),
            sessionManager,
            api,
            authorizedClient(authorized, sessionManager, api, io),
            { WebViewVersion.isSupported(webView) },
            versionCode = 5,
            debug = false,
            subPathsSupported = subPaths,
            entry = entry,
            clock = now::get,
            onReady = { readied += it },
            signOutGuard = guard,
            legacy = legacy,
        ).also { made += it }
    }

    /** P2-12: [left] offline check-offs stay unsent however often [unsent] tries. */
    private class FakeGuard : SignOutGuard {
        @Volatile var left = 0
        val asked = AtomicInteger()
        val discards = AtomicInteger()

        override suspend fun unsent(): Int = left.also { asked.incrementAndGet() }

        override suspend fun discard() {
            discards.incrementAndGet()
        }
    }

    private val guard = FakeGuard()

    /** P2-12: the servers startup handed off for, in order. */
    private val readied = java.util.Collections.synchronizedList(mutableListOf<String>())

    private fun LaunchViewModel.await(predicate: (LaunchState) -> Boolean): LaunchState = runBlocking {
        try {
            withTimeout(15_000) { state.first(predicate) }
        } catch (e: Exception) {
            throw AssertionError("timed out; state=${state.value}", e)
        }
    }

    private fun LaunchViewModel.awaitForm(url: String) =
        await { it is LaunchState.SignIn && it.baseUrl == url && !it.busy } as LaunchState.SignIn

    /** Lets a released reply reach the view model, if it still listens. */
    private fun settle() {
        Thread.sleep(500)
        onMain { }
    }

    private fun read(store: ServerStore) = runBlocking { store.read() }

    /** One DataStore per file: a test's view models share it. */
    private val sharedStore by lazy { ServerStore(dataStore()) }

    private fun savedStore(url: String) = sharedStore.also { runBlocking { it.save(url) } }

    // Server choice and compatibility

    @Test
    fun staleSuccessAfterChangeServerDoesNotWin() {
        val a = base("a")
        val b = base("b")
        val store = savedStore(a)
        hold("a")
        val vm = viewModel(store)
        awaitArrival("a")
        assertEquals(LaunchState.Checking(a), vm.state.value)

        onMain { vm.changeServer() }
        assertEquals(LaunchState.Picker(a, canCancel = true), vm.await { it is LaunchState.Picker })
        onMain { vm.submit(b) }
        vm.await { it == LaunchState.ConfirmServerChange(a, b) }
        onMain { vm.confirmServerChange() }
        vm.awaitForm(b)
        release("a")
        settle()

        assertEquals(b, (vm.state.value as LaunchState.SignIn).baseUrl)
        assertEquals(b, read(store))
    }

    @Test
    fun changeServerDuringACheckKeepsThePickerAndTheSavedAddress() {
        val a = base("a")
        val b = base("b")
        val store = savedStore(a)
        val vm = viewModel(store)
        vm.awaitForm(a)

        hold("b")
        onMain { vm.submit(b) }
        awaitArrival("b")
        onMain { vm.changeServer() }
        release("b")
        settle()

        assertEquals(LaunchState.Picker(b, canCancel = true), vm.state.value)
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

        vm.awaitForm(b)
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
        vm.awaitForm(b)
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
        vm.awaitForm(b)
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
        assertEquals(LaunchState.Picker(), vm.await { it is LaunchState.Picker })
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

    @Test
    fun aRefusedSavedServerIsNoCancelTarget() {
        val b = base("b")
        val store = ServerStore(dataStore())
        runBlocking { store.save(b) }
        val vm = viewModel(store, LaunchEntry.ChangeServer, subPaths = false)

        assertEquals(LaunchState.Picker(b, subPath = true), vm.await { it !is LaunchState.Reading })
        onMain { vm.submit("not a server") }
        assertEquals(LaunchState.Picker("not a server", invalid = true), vm.state.value)
        onMain { vm.cancelServerChange() }
        assertEquals(false, (vm.state.value as LaunchState.Picker).canCancel)
        assertEquals(0, hitsOf("b"))
    }

    // Auth gate

    @Test
    fun theAuthFlagsGateSignInAndKeepTheSavedPair() {
        val a = base("a")
        sessions.value = Session(a, OLD)
        val cases = mapOf(
            buildJsonObject { put("mobile_auth", false); put("local_auth", true) } to BlockReason.MobileAuthUnavailable,
            buildJsonObject { put("mobile_auth", true); put("local_auth", false); put("oidc", false) } to BlockReason.NoAuthMethods,
            // Only a JSON true turns a flag on.
            buildJsonObject { put("mobile_auth", "true"); put("local_auth", true) } to BlockReason.MobileAuthUnavailable,
            buildJsonObject { put("mobile_auth", true); put("local_auth", 1) } to BlockReason.NoAuthMethods,
        )
        cases.forEach { (features, reason) ->
            handshake = fixture("features" to features)
            val vm = viewModel(savedStore(a))
            assertEquals(LaunchState.Blocked(reason), vm.await { it is LaunchState.Blocked })
        }
        assertEquals(Session(a, OLD), sessions.value)
        assertTrue(requests.none { it.url.encodedPath.contains("/api/mobile/") })
    }

    @Test
    fun aCredentialStorageFailureBlocksAndTryAgainRepeatsIt() {
        val a = base("a")
        val failures = AtomicInteger(1)
        val flaky = object : SessionPersistence by sessions {
            override suspend fun read() = if (failures.getAndDecrement() > 0) throw IOException("disk") else sessions.read()
        }
        val vm = viewModel(savedStore(a), sessionManager = SessionManager(flaky, pending, api))

        assertEquals(LaunchState.Blocked(BlockReason.AuthStorage), vm.await { it is LaunchState.Blocked })
        onMain { vm.retry() }
        vm.awaitForm(a)
    }

    // Restore: the former Flutter app's auth_controller_test restore group

    @Test
    fun startupPrunesAnExpiredBrowserAttemptAndWithoutAPairShowsSignIn() {
        val a = base("a")
        pending.value = PendingSignIn(a, "SYNTHETIC-state", "SYNTHETIC-verifier", System.currentTimeMillis() - 11 * 60_000)
        val vm = viewModel(savedStore(a))

        assertEquals(LaunchState.SignIn(a, AuthOptions(mobileAuth = true, localAuth = true, oidc = false)), vm.awaitForm(a))
        assertNull(pending.value)
        assertTrue(sent("a", ME_PATH).isEmpty())
    }

    @Test
    fun anUnreachableServerIsNamedInItsBlock() {
        // P2-12 shows that server's offline shopping list over this block.
        val dead = "http://127.0.0.1:9"
        val vm = viewModel(savedStore(dead))
        assertEquals(LaunchState.Blocked(BlockReason.Unreachable, server = dead), vm.await { it is LaunchState.Blocked })
    }

    @Test
    fun aStoredPairIsCheckedWithMeAndOpensMain() {
        val a = base("a")
        sessions.value = Session(a, OLD)
        on("a", ME_PATH, reply(200, ME))
        val vm = viewModel(savedStore(a))

        assertEquals(LaunchState.Ready(a), vm.await { it is LaunchState.Ready })
        assertEquals(listOf("Bearer ${OLD.accessToken}"), sent("a", ME_PATH).map { it.headers["Authorization"] })
        assertEquals(listOf(a), readied)
    }

    @Test
    fun aRejectedPairIsClearedLocallyAndSilentRotationKeepsTheSession() {
        val a = base("a")
        sessions.value = Session(a, OLD)
        on("a", ME_PATH, reply(401))
        on("a", REFRESH_PATH, reply(401))
        val rejected = viewModel(savedStore(a))
        assertEquals(null, rejected.awaitForm(a).problem)
        assertNull(sessions.value)
        assertTrue(sent("a", LOGOUT_PATH).isEmpty())

        sessions.value = Session(a, OLD)
        on("a", ME_PATH, reply(401), reply(200, ME))
        on("a", REFRESH_PATH, reply(200, TOKENS))
        val rotated = viewModel(savedStore(a), sessionManager = SessionManager(sessions, pending, api))
        assertEquals(LaunchState.Ready(a), rotated.await { it is LaunchState.Ready })
        assertEquals(Session(a, NEW), sessions.value)
    }

    @Test
    fun anOutageKeepsThePairAndOneTryAgainRestoresIt() {
        val a = base("a")
        sessions.value = Session(a, OLD)
        on("a", ME_PATH, reply(503), reply(200, ME))
        val vm = viewModel(savedStore(a))
        val form = vm.awaitForm(a)
        assertEquals(SignInProblem.RestoreFailed, form.problem)
        assertTrue(form.canRetry)
        assertEquals(Session(a, OLD), sessions.value)

        hold("a$ME_PATH")
        onMain {
            vm.retry()
            vm.retry()
        }
        awaitArrival("a$ME_PATH")
        onMain { vm.retry() }
        release("a$ME_PATH")
        assertEquals(LaunchState.Ready(a), vm.await { it is LaunchState.Ready })
        assertEquals(2, sent("a", ME_PATH).size)
    }

    @Test
    fun anUnreachableMeKeepsThePair() {
        val a = base("a")
        sessions.value = Session(a, OLD)
        on("a", ME_PATH, { MockResponse.Builder().onResponseStart(SocketEffect.ShutdownConnection).build() })
        val vm = viewModel(savedStore(a))

        assertEquals(SignInProblem.RestoreFailed, vm.awaitForm(a).problem)
        assertEquals(Session(a, OLD), sessions.value)
    }

    @Test
    fun aPairFromAnotherServerIsEndedThereNeverSentHere() {
        val a = base("a")
        val b = base("b")
        sessions.value = Session(a, OLD)
        on("a", LOGOUT_PATH, reply(200))
        val vm = viewModel(savedStore(b))

        vm.awaitForm(b)
        assertEquals(listOf("""{"refresh_token":"${OLD.refreshToken}"}"""), sent("a", LOGOUT_PATH).map { it.body!!.utf8() })
        assertTrue(requests.none { it.headers["Authorization"] != null })
        assertNull(sessions.value)
    }

    /** Imports [url] on its first run, with a note until cleared. */
    private class FakeLegacy(private val store: ServerStore, private val url: String) : LegacyImport {
        val runs = AtomicInteger()
        @Volatile var note = false

        override suspend fun runOnce() {
            if (runs.getAndIncrement() == 0) {
                store.save(url)
                note = true
            }
        }

        override suspend fun notePending() = note

        override suspend fun clearNote() {
            note = false
        }
    }

    @Test
    fun anImportedServerShowsTheUpgradeNoteUntilDismissed() {
        val a = base("a")
        val legacy = FakeLegacy(sharedStore, a)
        val vm = viewModel(sharedStore, legacy = legacy)
        assertTrue(vm.awaitForm(a).upgraded)

        onMain { vm.dismissUpgradeNote() }
        assertFalse((vm.state.value as LaunchState.SignIn).upgraded)
        settle()
        assertFalse(legacy.note)
        assertFalse(viewModel(sharedStore, legacy = legacy).awaitForm(a).upgraded)
    }

    @Test
    fun signingInClearsTheUpgradeNote() {
        val a = base("a")
        on("a", LOGIN_PATH, reply(200, TOKENS))
        on("a", ME_PATH, reply(200, ME))
        val legacy = FakeLegacy(sharedStore, a)
        val vm = viewModel(sharedStore, legacy = legacy)
        assertTrue(vm.awaitForm(a).upgraded)
        onMain { vm.submitPassword("cook", "pass") }
        vm.await { it is LaunchState.Ready }
        assertFalse(legacy.note)
    }

    // Password sign-in: the former Flutter app's auth_controller_test signInWithPassword group

    private fun signedIn(a: String, username: String = "cook", password: String = "pass word "): LaunchViewModel {
        val vm = viewModel(savedStore(a))
        vm.awaitForm(a)
        onMain { vm.submitPassword(username, password) }
        return vm
    }

    @Test
    fun aPasswordSignInStoresThePairChecksItAndCommitsAutofill() {
        val a = base("a")
        on("a", LOGIN_PATH, reply(200, TOKENS))
        on("a", ME_PATH, reply(200, ME))
        val vm = signedIn(a)

        assertEquals(LaunchState.Ready(a), vm.await { it is LaunchState.Ready })
        assertEquals(Session(a, NEW), sessions.value)
        assertEquals("Bearer ${NEW.accessToken}", sent("a", ME_PATH).single().headers["Authorization"])
        assertEquals(true, runBlocking { withTimeout(5_000) { vm.autofill.first() } })
    }

    @Test
    fun theLoginSendsThePlatformTheDeviceLabelAndTheUntrimmedPassword() {
        val a = base("a")
        on("a", LOGIN_PATH, reply(200, TOKENS))
        on("a", ME_PATH, reply(200, ME))
        signedIn(a, password = " pass word ").await { it is LaunchState.Ready }

        val body = sent("a", LOGIN_PATH).single().body!!.utf8()
        assertEquals(
            """{"username":"cook","password":" pass word ","platform":"android","device_label":"Pixel 9"}""",
            body,
        )
    }

    @Test
    fun aRejectedPasswordStoresNothingAndCancelsAutofill() {
        val a = base("a")
        val cases = listOf(
            reply(401) to SignInProblem.InvalidCredentials,
            reply(409, """{"setup_required":true}""") to SignInProblem.SetupRequired,
            reply(503) to SignInProblem.Unavailable,
            reply(500, "<html>secret</html>") to SignInProblem.Failed,
        )
        cases.forEach { (response, problem) ->
            on("a", LOGIN_PATH, response)
            val vm = signedIn(a)
            val form = vm.awaitForm(a)
            assertEquals(problem, form.problem)
            assertNull(form.serverText)
            assertEquals(false, runBlocking { withTimeout(5_000) { vm.autofill.first() } })
        }
        assertNull(sessions.value)
        assertTrue(sent("a", ME_PATH).isEmpty())
    }

    @Test
    fun aStorageErrorBeforeTheLoginCancelsAutofill() {
        val a = base("a")
        val vm = viewModel(savedStore(a))
        vm.awaitForm(a)
        pending.failClears = true

        onMain { vm.submitPassword("cook", "pass") }
        assertEquals(LaunchState.Blocked(BlockReason.AuthStorage), vm.await { it is LaunchState.Blocked })
        assertEquals(false, runBlocking { withTimeout(5_000) { vm.autofill.first() } })
        assertTrue(sent("a", LOGIN_PATH).isEmpty())
    }

    @Test
    fun tryAgainOnTheFormCancelsAutofill() {
        val a = base("a")
        sessions.value = Session(a, OLD)
        on("a", ME_PATH, reply(503), reply(200, ME))
        val vm = viewModel(savedStore(a))
        assertEquals(SignInProblem.RestoreFailed, vm.awaitForm(a).problem)

        onMain { vm.retry() }
        vm.await { it is LaunchState.Ready }
        assertEquals(false, runBlocking { withTimeout(5_000) { vm.autofill.first() } })
    }

    @Test
    fun aThrottleShowsTheServerTextAndLocksSubmit() {
        val a = base("a")
        on("a", LOGIN_PATH, reply(429, """{"error":"Slow down: 30 s"}""", "Retry-After" to "30"))
        val vm = signedIn(a)
        val form = vm.awaitForm(a)

        assertEquals(SignInProblem.RateLimited, form.problem)
        assertEquals("Slow down: 30 s", form.serverText)
        assertTrue(form.locked)
        onMain { vm.submitPassword("cook", "again") }
        settle()
        assertEquals(1, sent("a", LOGIN_PATH).size)
    }

    @Test
    fun aThrottleOutlivesTheFormUntilItsRetryAfterPasses() {
        val a = base("a")
        on("a", LOGIN_PATH, reply(429, "", "Retry-After" to "30"))
        val vm = signedIn(a)
        assertTrue(vm.awaitForm(a).locked)

        // Change server, then Cancel, reopens the form.
        onMain { vm.changeServer() }
        onMain { vm.cancelServerChange() }
        assertTrue(vm.awaitForm(a).locked)
        onMain { vm.submitPassword("cook", "again") }
        settle()
        assertEquals(1, sent("a", LOGIN_PATH).size)

        now.addAndGet(30_000)
        onMain { vm.changeServer() }
        onMain { vm.cancelServerChange() }
        assertEquals(false, vm.awaitForm(a).locked)
        onMain { vm.submitPassword("cook", "again") }
        vm.await { it is LaunchState.SignIn && it.problem == SignInProblem.RateLimited && sent("a", LOGIN_PATH).size == 2 }
    }

    @Test
    fun anSsoOnlyRejectionOffersARecheckOfTheFlags() {
        val a = base("a")
        on("a", LOGIN_PATH, reply(400))
        val vm = signedIn(a)
        val form = vm.awaitForm(a)
        assertEquals(SignInProblem.SsoOnly, form.problem)
        assertTrue(form.canRetry)

        onMain { vm.retry() }
        vm.await { it is LaunchState.SignIn && it.problem == null }
        assertEquals(2, hitsOf("a"))
    }

    @Test
    fun aNewPairMeWontVouchForIsRevokedAndDiscarded() {
        val a = base("a")
        listOf(reply(200, """{"username":""}"""), reply(503)).forEach { me ->
            on("a", LOGIN_PATH, reply(200, TOKENS))
            on("a", ME_PATH, me)
            on("a", LOGOUT_PATH, reply(200))
            val vm = signedIn(a)
            assertEquals(SignInProblem.Failed, vm.awaitForm(a).problem)
            assertNull(sessions.value)
        }
        assertEquals(2, sent("a", LOGOUT_PATH).count { it.body!!.utf8().contains(NEW.refreshToken) })
    }

    @Test
    fun aNewSignInRevokesTheRetainedPairEvenWithoutALogoutEndpoint() {
        val a = base("a")
        listOf(200, 404).forEach { logout ->
            sessions.value = Session(a, OLD)
            on("a", ME_PATH, reply(503), reply(200, ME))
            on("a", LOGIN_PATH, reply(200, TOKENS))
            on("a", LOGOUT_PATH, reply(logout))
            val vm = viewModel(savedStore(a), sessionManager = SessionManager(sessions, pending, api))
            assertEquals(SignInProblem.RestoreFailed, vm.awaitForm(a).problem)

            onMain { vm.submitPassword("cook", "pass") }
            assertEquals(LaunchState.Ready(a), vm.await { it is LaunchState.Ready })
            assertEquals(Session(a, NEW), sessions.value)
        }
        assertEquals(2, sent("a", LOGOUT_PATH).count { it.body!!.utf8().contains(OLD.refreshToken) })
    }

    @Test
    fun aNewPairMeWontVouchForIsRevokedAloneAndTheRetainedPairStays() {
        val a = base("a")
        sessions.value = Session(a, OLD)
        on("a", ME_PATH, reply(503))
        on("a", LOGIN_PATH, reply(200, TOKENS))
        on("a", LOGOUT_PATH, reply(200))
        val vm = viewModel(savedStore(a))
        assertEquals(SignInProblem.RestoreFailed, vm.awaitForm(a).problem)

        onMain { vm.submitPassword("cook", "pass") }
        assertEquals(SignInProblem.Failed, vm.awaitForm(a).problem)
        assertEquals("Bearer ${NEW.accessToken}", sent("a", ME_PATH).last().headers["Authorization"])
        assertEquals(listOf("""{"refresh_token":"${NEW.refreshToken}"}"""), sent("a", LOGOUT_PATH).map { it.body!!.utf8() })
        assertEquals(Session(a, OLD), sessions.value)
        assertEquals(Session(a, OLD), manager.state.value.session)
    }

    @Test
    fun aFailedLoginKeepsTheRetainedPair() {
        val a = base("a")
        sessions.value = Session(a, OLD)
        on("a", ME_PATH, reply(503))
        on("a", LOGIN_PATH, reply(401))
        val vm = viewModel(savedStore(a))
        vm.awaitForm(a)

        onMain { vm.submitPassword("cook", "wrong") }
        assertEquals(SignInProblem.InvalidCredentials, vm.awaitForm(a).problem)
        assertEquals(Session(a, OLD), sessions.value)
        assertTrue(sent("a", LOGOUT_PATH).isEmpty())
    }

    @Test
    fun aDoubleSubmitSendsOneLogin() {
        val a = base("a")
        on("a", LOGIN_PATH, reply(200, TOKENS))
        on("a", ME_PATH, reply(200, ME))
        hold("a$LOGIN_PATH")
        val vm = signedIn(a)
        awaitArrival("a$LOGIN_PATH")
        onMain { vm.submitPassword("cook", "pass word ") }
        release("a$LOGIN_PATH")

        vm.await { it is LaunchState.Ready }
        assertEquals(1, sent("a", LOGIN_PATH).size)
    }

    // Sign out and server change

    @Test
    fun signOutEndsTheSessionOnItsServerThenClearsEvenWhenThatFails() {
        val a = base("a")
        listOf(200, 503).forEach { status ->
            sessions.value = Session(a, OLD)
            on("a", LOGOUT_PATH, reply(status))
            val vm = viewModel(savedStore(a), LaunchEntry.SignOut, SessionManager(sessions, pending, api))
            vm.awaitForm(a)
            assertNull(sessions.value)
        }
        val logouts = sent("a", LOGOUT_PATH)
        assertEquals(List(2) { """{"refresh_token":"${OLD.refreshToken}"}""" }, logouts.map { it.body!!.utf8() })
        assertTrue(logouts.none { it.headers["Authorization"] != null })
    }

    @Test
    fun aSignOutWithNothingUnsentDoesNotAsk() {
        val a = base("a")
        sessions.value = Session(a, OLD)
        on("a", LOGOUT_PATH, reply(200))
        val vm = viewModel(savedStore(a), LaunchEntry.SignOut, SessionManager(sessions, pending, api))
        vm.awaitForm(a)
        assertNull(sessions.value)
        assertEquals(1, guard.asked.get())
        assertEquals(1, guard.discards.get())
    }

    @Test
    fun unsentCheckOffsAreConfirmedBeforeTheSignOut() {
        val a = base("a")
        sessions.value = Session(a, OLD)
        on("a", LOGOUT_PATH, reply(200))
        guard.left = 2
        val vm = viewModel(savedStore(a), LaunchEntry.SignOut, SessionManager(sessions, pending, api))
        assertEquals(LaunchState.ConfirmSignOut(2), vm.await { it is LaunchState.ConfirmSignOut })
        // Asking changes nothing yet.
        assertEquals(Session(a, OLD), sessions.value)
        assertEquals(0, guard.discards.get())
        assertTrue(sent("a", LOGOUT_PATH).isEmpty())
        onMain { vm.confirmSignOut() }
        vm.awaitForm(a)
        assertNull(sessions.value)
        assertEquals(1, guard.discards.get())
        assertEquals(1, sent("a", LOGOUT_PATH).size)
    }

    @Test
    fun cancellingTheSignOutKeepsTheSessionAndTheCheckOffs() {
        val a = base("a")
        sessions.value = Session(a, OLD)
        on("a", ME_PATH, reply(200, ME))
        guard.left = 1
        val vm = viewModel(savedStore(a), LaunchEntry.SignOut, SessionManager(sessions, pending, api))
        vm.await { it is LaunchState.ConfirmSignOut }
        onMain { vm.cancelSignOut() }
        assertEquals(LaunchState.Ready(a), vm.await { it is LaunchState.Ready })
        assertEquals(Session(a, OLD), sessions.value)
        assertEquals(0, guard.discards.get())
        assertTrue(sent("a", LOGOUT_PATH).isEmpty())
    }

    @Test
    fun aServerSwitchNamesTheUnsentCheckOffs() {
        val a = base("a")
        val b = base("b")
        sessions.value = Session(a, OLD)
        guard.left = 3
        val vm = viewModel(savedStore(a), LaunchEntry.ChangeServer)
        vm.await { it is LaunchState.Picker }
        onMain { vm.submit(b) }
        assertEquals(LaunchState.ConfirmServerChange(a, b, 3), vm.await { it is LaunchState.ConfirmServerChange })
        onMain { vm.cancelServerChange() }
        vm.await { it !is LaunchState.ConfirmServerChange }
        assertEquals(0, guard.discards.get())
    }

    @Test
    fun changeServerSignsOutOfTheOldServerBeforeSavingTheNewOne() {
        val a = base("a")
        val b = base("b")
        sessions.value = Session(a, OLD)
        val store = savedStore(a)
        val savedAtLogout = CopyOnWriteArrayList<String?>()
        on("a", ME_PATH, reply(200, ME))
        on("a", LOGOUT_PATH, { savedAtLogout += read(store); MockResponse(200) })

        val vm = viewModel(store, LaunchEntry.ChangeServer)
        assertEquals(LaunchState.Picker(a, canCancel = true), vm.await { it is LaunchState.Picker })
        // Cancel, and an equivalent address, recheck the saved server without signing out.
        onMain { vm.cancelServerChange() }
        vm.await { it is LaunchState.Ready }
        onMain { vm.changeServer() }
        vm.await { it is LaunchState.Picker }
        onMain { vm.submit("$a/") }
        vm.await { it is LaunchState.Ready }
        onMain { vm.changeServer() }
        vm.await { it is LaunchState.Picker }
        onMain { vm.submit(b) }
        vm.await { it == LaunchState.ConfirmServerChange(a, b) }
        onMain { vm.cancelServerChange() }
        vm.await { it is LaunchState.Ready }
        assertEquals(Session(a, OLD), sessions.value)
        assertTrue(savedAtLogout.isEmpty())

        onMain { vm.changeServer() }
        vm.await { it is LaunchState.Picker }
        onMain { vm.submit(b) }
        vm.await { it is LaunchState.ConfirmServerChange }
        onMain { vm.confirmServerChange() }
        vm.awaitForm(b)
        assertEquals(listOf<String?>(a), savedAtLogout)
        assertEquals(b, read(store))
        assertNull(sessions.value)
        assertEquals("""{"refresh_token":"${OLD.refreshToken}"}""", sent("a", LOGOUT_PATH).single().body!!.utf8())
    }

    @Test
    fun aColdServerChangeLoadsTheStoredPairAndEndsItOnTheOldServer() {
        val a = base("a")
        val b = base("b")
        sessions.value = Session(a, OLD)
        on("a", LOGOUT_PATH, reply(200))
        // Nothing has loaded the pair: the picker opens before startup reaches restore.
        val vm = viewModel(savedStore(a), LaunchEntry.ChangeServer)
        vm.await { it is LaunchState.Picker }
        assertNull(manager.state.value.session)

        onMain { vm.submit(b) }
        vm.await { it == LaunchState.ConfirmServerChange(a, b) }
        onMain { vm.confirmServerChange() }
        vm.awaitForm(b)

        assertEquals("""{"refresh_token":"${OLD.refreshToken}"}""", sent("a", LOGOUT_PATH).single().body!!.utf8())
        assertNull(sessions.value)
    }

    // Browser sign-in: the OidcSignIn wiring

    private fun oidcHandshake(localAuth: Boolean = true) {
        handshake = fixture("features" to buildJsonObject { put("mobile_auth", true); put("local_auth", localAuth); put("oidc", true) })
    }

    private fun LaunchViewModel.nextEffect(): BrowserEffect = runBlocking { withTimeout(10_000) { browserEffects.first() } }

    /** The SSO button on [a]'s form, through to the browser being open. */
    private fun waitingForBrowser(a: String, sessionManager: SessionManager = manager): LaunchViewModel {
        oidcHandshake()
        on("a", LOGIN_URL_PATH, reply(200, LOGIN_URL))
        val vm = viewModel(savedStore(a), sessionManager = sessionManager)
        vm.awaitForm(a)
        onMain { vm.startSso() }
        assertEquals(LaunchState.Browser(a, AuthOptions(true, true, true), waiting = true), vm.await { it is LaunchState.Browser && it.waiting })
        return vm
    }

    @Test
    fun ssoStoresTheAttemptThenAsksTheActivityToOpenItsUrl() {
        val a = base("a")
        val vm = waitingForBrowser(a)

        val open = vm.nextEffect() as BrowserEffect.Open
        assertEquals(AUTH_URL, open.request.url)
        assertEquals(a, pending.value!!.server)
        assertEquals(STATE, pending.value!!.state)
        assertEquals(1, sent("a", LOGIN_URL_PATH).size)
    }

    @Test
    fun aFailedStartOrLaunchShowsItsProblemOnTheForm() {
        val a = base("a")
        oidcHandshake()
        on("a", LOGIN_URL_PATH, reply(503))
        val vm = viewModel(savedStore(a))
        vm.awaitForm(a)
        onMain { vm.startSso() }
        assertEquals(CallbackProblem.Unavailable, vm.awaitForm(a).ssoProblem)

        on("a", LOGIN_URL_PATH, reply(200, LOGIN_URL))
        onMain { vm.startSso() }
        vm.await { it is LaunchState.Browser && it.waiting }
        val open = vm.nextEffect() as BrowserEffect.Open
        onMain { vm.browserLaunchFailed(open.request) }
        assertEquals(CallbackProblem.BrowserUnavailable, vm.awaitForm(a).ssoProblem)
        assertNull(pending.value)
    }

    @Test
    fun aCancelledBrowserShowsTheFormAndKeepsTheAttemptForALateCallback() {
        val a = base("a")
        val vm = waitingForBrowser(a)
        vm.nextEffect()

        onMain { vm.browserReturned(BrowserOutcome.Cancelled) }
        assertEquals(CallbackProblem.Cancelled, vm.awaitForm(a).ssoProblem)
        assertEquals(STATE, pending.value?.state)
    }

    @Test
    fun theWaitingScreensCancelAbandonsTheAttempt() {
        val a = base("a")
        val vm = waitingForBrowser(a)
        vm.nextEffect()

        onMain { vm.cancelSso() }
        assertNull(vm.awaitForm(a).ssoProblem)
        assertNull(pending.value)
        onMain { vm.callbackArrived(AuthCallback.Code("SYNTHETIC-code", STATE)) }
        assertEquals(BrowserEffect.Handled(false), vm.nextEffect())
        assertTrue(sent("a", TOKEN_PATH).isEmpty())
    }

    @Test
    fun cancelStoresItsFenceBeforeTheQueuedClearSoAProcessDeathStillRefusesTheCallback() {
        val a = base("a")
        val note = MemorySignOutNote()
        val vm = waitingForBrowser(a, SessionManager(sessions, pending, api, note))
        vm.nextEffect()
        val clear = Hold().also { pending.holdNextClear = it }

        onMain { vm.cancelSso() }
        runBlocking { withTimeout(10_000) { clear.entered.await() } }
        // The clear hasn't run, yet the fence is on disk: a process that dies now still refuses the
        // callback (SessionManagerTest.anAbandonIsFencedOnDiskBeforeItsClearRuns covers that restart).
        assertTrue(note.fenced)
        assertTrue(pending.value != null)
        clear.release.complete(Unit)
        until("the clear drops the fence") { !note.fenced }
        assertNull(pending.value)
    }

    @Test
    fun aStaleOrForeignCallbackIsIgnoredAndNotClaimed() {
        val a = base("a")
        val vm = waitingForBrowser(a)
        vm.nextEffect()
        val stored = pending.value

        onMain { vm.callbackArrived(AuthCallback.Code("SYNTHETIC-code", "SYNTHETIC-other-state")) }
        assertEquals(BrowserEffect.Handled(false), vm.nextEffect())
        onMain { vm.callbackArrived(AuthCallback.Error("access_denied", null)) }
        assertEquals(BrowserEffect.Handled(false), vm.nextEffect())
        settle()

        assertEquals(LaunchState.Browser(a, AuthOptions(true, true, true), waiting = true), vm.state.value)
        assertEquals(stored, pending.value)
        assertTrue(sent("a", TOKEN_PATH).isEmpty())
    }

    @Test
    fun anIssuedPairIsCheckedThenHandsOff() {
        val a = base("a")
        on("a", TOKEN_PATH, reply(200, TOKENS))
        on("a", ME_PATH, reply(200, ME))
        val vm = waitingForBrowser(a)
        vm.nextEffect()
        val verifier = pending.value!!.verifier

        onMain { vm.browserReturned(BrowserOutcome.Callback("par://auth/callback?code=SYNTHETIC-code&state=$STATE")) }

        assertEquals(LaunchState.Ready(a), vm.await { it is LaunchState.Ready })
        assertEquals(Session(a, NEW), sessions.value)
        assertEquals("Bearer ${NEW.accessToken}", sent("a", ME_PATH).single().headers["Authorization"])
        assertEquals(
            """{"code":"SYNTHETIC-code","code_verifier":"$verifier","platform":"android","device_label":"Pixel 9"}""",
            sent("a", TOKEN_PATH).single().body!!.utf8(),
        )
    }

    @Test
    fun anOidcOnlyServerGetsTheFormWithOnlyTheBrowserSignIn() {
        val a = base("a")
        oidcHandshake(localAuth = false)
        on("a", AUTH_STATUS_PATH, reply(200, """{"sso_provider_name":"Keycloak"}"""))
        val vm = viewModel(savedStore(a))

        val form = vm.await { it is LaunchState.SignIn && it.ssoName != null } as LaunchState.SignIn
        assertEquals(AuthOptions(mobileAuth = true, localAuth = false, oidc = true), form.options)
        assertEquals("Keycloak", form.ssoName)
        onMain { vm.submitPassword("cook", "pass") }
        assertTrue(sent("a", LOGIN_PATH).isEmpty())
        assertEquals(form, vm.state.value)
    }

    @Test
    fun recreationWhileWaitingKeepsTheAttemptForItsCallback() {
        val a = base("a")
        on("a", TOKEN_PATH, reply(200, TOKENS))
        on("a", ME_PATH, reply(200, ME))
        val first = waitingForBrowser(a)
        first.nextEffect()
        // A recreated activity collects again: the browser is not opened twice.
        assertNull(runBlocking { withTimeoutOrNull(500) { first.browserEffects.first() } })

        // Process death: a new manager and view model over the same stores; the callback cold-starts the app.
        hold("a")
        val restarted = SessionManager(sessions, pending, api)
        val vm = viewModel(savedStore(a), sessionManager = restarted)
        onMain { vm.callbackArrived(AuthCallback.Code("SYNTHETIC-code", STATE)) }
        release("a")

        assertEquals(LaunchState.Ready(a), vm.await { it is LaunchState.Ready })
        assertEquals(BrowserEffect.Handled(true), vm.nextEffect())
        assertEquals(Session(a, NEW), sessions.value)
        assertEquals(1, sent("a", TOKEN_PATH).size)
        assertNull(pending.value)
    }

    // Browser sign-in: stale completions, rotation, cold-start queue, failed Cancel

    private fun until(what: String, condition: () -> Boolean) {
        val deadline = System.currentTimeMillis() + 10_000
        while (!condition()) {
            if (System.currentTimeMillis() > deadline) throw AssertionError("timed out waiting for $what")
            Thread.sleep(20)
        }
    }

    @Test
    fun aCancelTappedWhileACallbackIsBeingClaimedSendsNoCode() {
        val a = base("a")
        on("a", TOKEN_PATH, reply(200, TOKENS))
        on("a", ME_PATH, reply(200, ME))
        val vm = waitingForBrowser(a)
        vm.nextEffect()
        val take = Hold()
        pending.holdNextTake = take

        onMain { vm.callbackArrived(AuthCallback.Code("SYNTHETIC-code", STATE)) }
        runBlocking { withTimeout(10_000) { take.entered.await() } }
        onMain { vm.cancelSso() }
        take.release.complete(Unit)

        assertEquals(BrowserEffect.Handled(false), vm.nextEffect())
        settle()
        assertEquals(LaunchState.SignIn(a, AuthOptions(true, true, true)), vm.state.value)
        assertTrue(sent("a", TOKEN_PATH).isEmpty())
        assertNull(sessions.value)
        assertNull(manager.state.value.session)
    }

    @Test
    fun aClaimFromTheFormOvertakenDuringItsExchangeIsRevokedAndLeavesTheNewCheck() {
        val a = base("a")
        val b = base("b")
        on("a", TOKEN_PATH, reply(200, TOKENS))
        on("a", ME_PATH, reply(200, ME))
        on("a", LOGOUT_PATH, reply(200))
        val vm = waitingForBrowser(a)
        vm.nextEffect()
        // The browser was left: the form is back, and the attempt waits for a late callback.
        onMain { vm.browserReturned(BrowserOutcome.Cancelled) }
        assertEquals(CallbackProblem.Cancelled, vm.awaitForm(a).ssoProblem)

        hold("a$TOKEN_PATH")
        onMain { vm.callbackArrived(AuthCallback.Code("SYNTHETIC-code", STATE)) }
        awaitArrival("a$TOKEN_PATH")
        // The exchange's own screen, with nothing to cancel.
        assertEquals(LaunchState.Working(), vm.state.value)
        onMain { vm.cancelSso() }
        assertEquals(LaunchState.Working(), vm.state.value)

        onMain { vm.changeServer() }
        hold("b")
        onMain { vm.submit(b) }
        // Change server waits for the exchange in flight, whose code is spent.
        release("a$TOKEN_PATH")
        awaitArrival("b")
        until("the new pair's revocation") { sent("a", LOGOUT_PATH).any { it.body!!.utf8().contains(NEW.refreshToken) } }
        settle()

        assertEquals(LaunchState.Checking(b), vm.state.value)
        assertTrue(sent("a", ME_PATH).isEmpty())
        assertNull(sessions.value)
        release("b")
        vm.await { it == LaunchState.ConfirmServerChange(a, b) }
    }

    @Test
    fun anOutcomeForAnOvertakenAttemptLeavesTheScreenAsItIs() {
        val a = base("a")
        val vm = waitingForBrowser(a)
        vm.nextEffect()
        val waiting = vm.state.value
        runBlocking { manager.beginSignIn(a) }

        onMain { vm.browserReturned(BrowserOutcome.Cancelled) }
        settle()
        assertEquals(waiting, vm.state.value)
    }

    @Test
    fun aStrayCallbackDuringTheHandshakeCannotDisplaceTheColdStartOne() {
        val a = base("a")
        oidcHandshake()
        on("a", TOKEN_PATH, reply(200, TOKENS))
        on("a", ME_PATH, reply(200, ME))
        pending.value = PendingSignIn(a, STATE, "SYNTHETIC-verifier", System.currentTimeMillis())
        hold("a")
        val vm = viewModel(savedStore(a))
        awaitArrival("a")
        onMain {
            vm.callbackArrived(AuthCallback.Code("SYNTHETIC-code", STATE))
            vm.callbackArrived(AuthCallback.Code("SYNTHETIC-other-code", "SYNTHETIC-other-state"))
            vm.callbackArrived(AuthCallback.Error("access_denied", null))
        }
        release("a")

        assertEquals(LaunchState.Ready(a), vm.await { it is LaunchState.Ready })
        // The stray is answered once the stored attempt is read, before the valid one is claimed.
        val handled = runBlocking { withTimeout(10_000) { vm.browserEffects.take(3).toList() } }
        assertEquals(listOf(false, false, true), handled.map { (it as BrowserEffect.Handled).claimed })
        assertEquals(Session(a, NEW), sessions.value)
        assertTrue(sent("a", TOKEN_PATH).single().body!!.utf8().contains("\"code\":\"SYNTHETIC-code\""))
    }

    @Test
    fun tryAgainAfterAFailedCancelClearsTheAttemptBeforeTheForm() {
        val a = base("a")
        on("a", TOKEN_PATH, reply(200, TOKENS))
        val vm = waitingForBrowser(a)
        vm.nextEffect()
        pending.failClears = true

        onMain { vm.cancelSso() }
        assertEquals(LaunchState.Blocked(BlockReason.AuthStorage), vm.await { it is LaunchState.Blocked })
        onMain { vm.retry() }
        settle()
        assertEquals(LaunchState.Blocked(BlockReason.AuthStorage), vm.state.value)
        assertEquals(STATE, pending.value?.state)

        pending.failClears = false
        onMain { vm.retry() }
        vm.awaitForm(a)
        assertNull(pending.value)

        // Process death: the in-memory fence is gone, and so is the record a late callback needed.
        val restarted = SessionManager(sessions, pending, api)
        val again = viewModel(savedStore(a), sessionManager = restarted)
        again.awaitForm(a)
        onMain { again.callbackArrived(AuthCallback.Code("SYNTHETIC-code", STATE)) }
        assertEquals(BrowserEffect.Handled(false), again.nextEffect())
        assertTrue(sent("a", TOKEN_PATH).isEmpty())
    }

    // The serialized launch model

    @Test
    fun aCancelBeforeTheNewAttemptPreparesStillEndsTheOneLeftInTheBrowser() {
        val a = base("a")
        on("a", TOKEN_PATH, reply(200, TOKENS))
        on("a", ME_PATH, reply(200, ME))
        waitingForBrowser(a).nextEffect()
        // Process death while the browser is open: the stored attempt is left, with no request for it.
        val vm = viewModel(savedStore(a), sessionManager = SessionManager(sessions, pending, api))
        vm.awaitForm(a)
        onMain {
            vm.startSso()
            vm.cancelSso()
        }

        vm.awaitForm(a)
        assertNull(pending.value)
        onMain { vm.callbackArrived(AuthCallback.Code("SYNTHETIC-code", STATE)) }
        assertEquals(BrowserEffect.Handled(false), vm.nextEffect())
        assertTrue(sent("a", TOKEN_PATH).isEmpty())
        assertNull(sessions.value)
    }

    @Test
    fun changeServerFencesAnInstallWaitingToCommitAndTheRetainedPairStays() {
        val a = base("a")
        sessions.value = Session(a, OLD)
        on("a", ME_PATH, reply(503), reply(200, ME))
        on("a", LOGIN_PATH, reply(200, TOKENS))
        on("a", LOGOUT_PATH, reply(200))
        val vm = viewModel(savedStore(a))
        assertEquals(SignInProblem.RestoreFailed, vm.awaitForm(a).problem)

        hold("a$ME_PATH")
        onMain { vm.submitPassword("cook", "pass") }
        awaitArrival("a$ME_PATH")
        // A load holds the session's lock, so the vouched-for pair's install waits to start its commit.
        val busy = Hold().also { pending.holdNextRead = it }
        io.launch { manager.load() }
        runBlocking { withTimeout(10_000) { busy.entered.await() } }
        release("a$ME_PATH")
        settle()
        onMain { vm.changeServer() }
        busy.release.complete(Unit)

        vm.await { it is LaunchState.Picker }
        until("the new pair's revocation") { sent("a", LOGOUT_PATH).isNotEmpty() }
        settle()
        assertEquals(Session(a, OLD), sessions.value)
        assertEquals(listOf("""{"refresh_token":"${NEW.refreshToken}"}"""), sent("a", LOGOUT_PATH).map { it.body!!.utf8() })
    }

    @Test
    fun aStaleExchangeThatReturnsAfterANewerClaimLeavesThatClaimsPair() {
        val a = base("a")
        val late = CountDownLatch(1)
        intercept = { request ->
            when {
                !request.url.encodedPath.endsWith(TOKEN_PATH) -> null
                request.body!!.utf8().contains("SYNTHETIC-code-b") -> reply(200, TOKENS_B)()
                else -> reply(200, TOKENS)().also { late.await(20, TimeUnit.SECONDS) }
            }
        }
        on("a", ME_PATH, reply(200, ME))
        on("a", LOGOUT_PATH, reply(200))
        val vm = waitingForBrowser(a)
        vm.nextEffect()
        onMain { vm.callbackArrived(AuthCallback.Code("SYNTHETIC-code", STATE)) }
        until("the first exchange") { sent("a", TOKEN_PATH).isNotEmpty() }
        // A newer attempt, begun outside this screen, and its callback, while the first exchange is out.
        runBlocking {
            val ticket = manager.beginSignIn(a)
            assertTrue(manager.savePendingIfCurrent(ticket, PendingSignIn(a, STATE_B, "SYNTHETIC-verifier-b", System.currentTimeMillis())))
        }
        onMain { vm.callbackArrived(AuthCallback.Code("SYNTHETIC-code-b", STATE_B)) }
        settle()
        late.countDown()

        assertEquals(LaunchState.Ready(a), vm.await { it is LaunchState.Ready })
        settle()
        assertEquals(LaunchState.Ready(a), vm.state.value)
        assertEquals(Session(a, PAIR_B), sessions.value)
        assertEquals(listOf("""{"refresh_token":"${NEW.refreshToken}"}"""), sent("a", LOGOUT_PATH).map { it.body!!.utf8() })
    }

    @Test
    fun aCallbackWhileThePickerIsOpenIsNotClaimedWhenItsCancelRechecksTheServer() {
        val a = base("a")
        on("a", TOKEN_PATH, reply(200, TOKENS))
        on("a", ME_PATH, reply(200, ME))
        val vm = waitingForBrowser(a)
        vm.nextEffect()
        // The browser was left: the attempt waits for a late callback.
        onMain { vm.browserReturned(BrowserOutcome.Cancelled) }
        vm.awaitForm(a)
        onMain { vm.changeServer() }
        vm.await { it is LaunchState.Picker }
        onMain { vm.callbackArrived(AuthCallback.Code("SYNTHETIC-code", STATE)) }
        onMain { vm.cancelServerChange() }

        assertEquals(BrowserEffect.Handled(false), vm.nextEffect())
        vm.awaitForm(a)
        settle()
        assertTrue(sent("a", TOKEN_PATH).isEmpty())
        assertNull(sessions.value)
        assertNull(pending.value)
    }

    @Test
    fun strayCallbacksBeforeTheGateOpensCannotCrowdOutTheValidOne() {
        val a = base("a")
        oidcHandshake()
        on("a", TOKEN_PATH, reply(200, TOKENS))
        on("a", ME_PATH, reply(200, ME))
        pending.value = PendingSignIn(a, STATE, "SYNTHETIC-verifier", System.currentTimeMillis())
        hold("a")
        val vm = viewModel(savedStore(a))
        awaitArrival("a")
        // More strays than the unverified cap: each is checked against the stored attempt and answered.
        repeat(9) {
            onMain { vm.callbackArrived(AuthCallback.Code("SYNTHETIC-other-code", "SYNTHETIC-stray-$it")) }
            assertEquals(BrowserEffect.Handled(false), vm.nextEffect())
        }
        onMain { vm.callbackArrived(AuthCallback.Code("SYNTHETIC-code", STATE)) }
        release("a")

        assertEquals(LaunchState.Ready(a), vm.await { it is LaunchState.Ready })
        assertEquals(BrowserEffect.Handled(true), vm.nextEffect())
        assertEquals(Session(a, NEW), sessions.value)
        assertTrue(sent("a", TOKEN_PATH).single().body!!.utf8().contains("\"code\":\"SYNTHETIC-code\""))
    }

    // Review round 3: picker fences, unread admission, hand-off order

    /** A retained pair restored at startup while an older browser attempt for [a] is still stored. */
    private fun restoredWithALiveAttempt(a: String): LaunchViewModel {
        oidcHandshake()
        on("a", TOKEN_PATH, reply(200, TOKENS))
        on("a", ME_PATH, reply(200, ME))
        sessions.value = Session(a, OLD)
        pending.value = PendingSignIn(a, STATE, "SYNTHETIC-verifier", System.currentTimeMillis())
        val vm = viewModel(savedStore(a))
        vm.await { it is LaunchState.Ready }
        return vm
    }

    @Test
    fun mainsChangeServerEndsTheOldAttemptSoThePickersCancelKeepsTheRetainedPair() {
        val a = base("a")
        restoredWithALiveAttempt(a)

        // Main's Change server: a new launch over the same process session.
        val vm = viewModel(savedStore(a), LaunchEntry.ChangeServer)
        vm.await { it is LaunchState.Picker }
        assertNull(pending.value)
        onMain { vm.callbackArrived(AuthCallback.Code("SYNTHETIC-code", STATE)) }
        assertEquals(BrowserEffect.Handled(false), vm.nextEffect())
        onMain { vm.cancelServerChange() }

        assertEquals(LaunchState.Ready(a), vm.await { it is LaunchState.Ready })
        settle()
        assertTrue(sent("a", TOKEN_PATH).isEmpty())
        assertEquals(Session(a, OLD), sessions.value)
    }

    @Test
    fun mainsChangeServerBlocksWhenTheOldAttemptCantBeCleared() {
        val a = base("a")
        restoredWithALiveAttempt(a)
        pending.failClears = true

        val vm = viewModel(savedStore(a), LaunchEntry.ChangeServer)
        assertEquals(LaunchState.Blocked(BlockReason.AuthStorage), vm.await { it is LaunchState.Blocked })
        assertEquals(STATE, pending.value?.state)

        pending.failClears = false
        onMain { vm.retry() }
        assertEquals(LaunchState.Picker(a, canCancel = true), vm.await { it is LaunchState.Picker })
        assertNull(pending.value)
    }

    @Test
    fun changeServerBlocksWhenTheOldAttemptCantBeCleared() {
        val a = base("a")
        val vm = waitingForBrowser(a)
        vm.nextEffect()
        // The browser was left: the attempt waits for a late callback.
        onMain { vm.browserReturned(BrowserOutcome.Cancelled) }
        vm.awaitForm(a)
        pending.failClears = true

        onMain { vm.changeServer() }
        assertEquals(LaunchState.Blocked(BlockReason.AuthStorage), vm.await { it is LaunchState.Blocked })
        assertEquals(STATE, pending.value?.state)

        pending.failClears = false
        onMain { vm.retry() }
        vm.await { it is LaunchState.Picker }
        assertNull(pending.value)
    }

    @Test
    fun callbacksThatArriveWhileTheAttemptIsBeingReadAllWaitForThatRead() {
        val a = base("a")
        oidcHandshake()
        on("a", TOKEN_PATH, reply(200, TOKENS))
        on("a", ME_PATH, reply(200, ME))
        pending.value = PendingSignIn(a, STATE, "SYNTHETIC-verifier", System.currentTimeMillis())
        hold("a")
        val read = Hold().also { pending.holdNextRead = it }
        val vm = viewModel(savedStore(a))
        awaitArrival("a")
        onMain { vm.callbackArrived(AuthCallback.Code("SYNTHETIC-other-code", "SYNTHETIC-stray-0")) }
        runBlocking { withTimeout(10_000) { read.entered.await() } }
        // Eight distinct strays, all unjudged while the read is held, then the valid one.
        onMain {
            (1 until 8).forEach { vm.callbackArrived(AuthCallback.Code("SYNTHETIC-other-code", "SYNTHETIC-stray-$it")) }
            vm.callbackArrived(AuthCallback.Code("SYNTHETIC-code", STATE))
        }
        read.release.complete(Unit)
        release("a")

        val handled = runBlocking { withTimeout(10_000) { vm.browserEffects.take(9).toList() } }
        assertEquals(List(8) { false } + true, handled.map { (it as BrowserEffect.Handled).claimed })
        assertEquals(LaunchState.Ready(a), vm.await { it is LaunchState.Ready })
        assertEquals(Session(a, NEW), sessions.value)
    }

    @Test
    fun aCallbackThatArrivesDuringTheRestoreCheckIsAnsweredBeforeTheHandOff() {
        val a = base("a")
        oidcHandshake()
        on("a", TOKEN_PATH, reply(200, TOKENS))
        on("a", ME_PATH, reply(200, ME))
        on("a", LOGOUT_PATH, reply(200))
        sessions.value = Session(a, OLD)
        pending.value = PendingSignIn(a, STATE, "SYNTHETIC-verifier", System.currentTimeMillis())
        hold("a$ME_PATH")
        val vm = viewModel(savedStore(a))
        awaitArrival("a$ME_PATH")
        val take = Hold().also { pending.holdNextTake = it }
        onMain { vm.callbackArrived(AuthCallback.Code("SYNTHETIC-code", STATE)) }
        release("a$ME_PATH")

        runBlocking { withTimeout(10_000) { take.entered.await() } }
        // The claim is being taken: the retained pair's check did not hand off before it.
        assertEquals(LaunchState.Working(), vm.state.value)
        take.release.complete(Unit)
        assertEquals(LaunchState.Ready(a), vm.await { it is LaunchState.Ready })
        assertEquals(BrowserEffect.Handled(true), vm.nextEffect())
        assertEquals(Session(a, NEW), sessions.value)
    }

    @Test
    fun changeServerDuringACommittingInstallStopsItsHandOff() {
        val a = base("a")
        on("a", TOKEN_PATH, reply(200, TOKENS))
        on("a", ME_PATH, reply(200, ME))
        val vm = waitingForBrowser(a)
        vm.nextEffect()
        onMain { vm.browserReturned(BrowserOutcome.Cancelled) }
        vm.awaitForm(a)
        val write = Hold().also { sessions.holdNextWrite = it }

        onMain { vm.callbackArrived(AuthCallback.Code("SYNTHETIC-code", STATE)) }
        runBlocking { withTimeout(10_000) { write.entered.await() } }
        // The commit has started, so it finishes; the picker's clear is held to show what the commit routed.
        val clear = Hold().also { pending.holdNextClear = it }
        onMain { vm.changeServer() }
        write.release.complete(Unit)
        runBlocking { withTimeout(10_000) { clear.entered.await() } }

        assertEquals(LaunchState.Working(), vm.state.value)
        assertEquals(Session(a, NEW), sessions.value)
        clear.release.complete(Unit)
        vm.await { it is LaunchState.Picker }
    }

    // Review round 4: a claim that hits a storage error keeps its callbacks for Try again

    private fun LaunchViewModel.noEffect() = assertNull(runBlocking { withTimeoutOrNull(500) { browserEffects.first() } })

    @Test
    fun aClaimThatFailsOnStorageKeepsTheQueuedCallbacksForTryAgain() {
        val a = base("a")
        oidcHandshake()
        on("a", TOKEN_PATH, reply(200, TOKENS))
        on("a", ME_PATH, reply(200, ME))
        pending.value = PendingSignIn(a, STATE, "SYNTHETIC-verifier", System.currentTimeMillis())
        // Cold start: the read the callbacks wait on fails, so both stay unjudged for the claim.
        pending.failNextRead = true
        hold("a")
        val vm = viewModel(savedStore(a))
        awaitArrival("a")
        onMain {
            vm.callbackArrived(AuthCallback.Code("SYNTHETIC-other-code", "SYNTHETIC-stray"))
            vm.callbackArrived(AuthCallback.Code("SYNTHETIC-code", STATE))
        }
        until("the failed read") { !pending.failNextRead }
        settle()
        pending.failNextTake = true
        release("a")

        assertEquals(LaunchState.Blocked(BlockReason.AuthStorage), vm.await { it is LaunchState.Blocked })
        // Neither is answered, so the fallback browser's wait can't report a cancel over the block.
        vm.noEffect()
        assertEquals(LaunchState.Blocked(BlockReason.AuthStorage), vm.state.value)
        assertEquals(STATE, pending.value?.state)

        onMain { vm.retry() }
        assertEquals(LaunchState.Ready(a), vm.await { it is LaunchState.Ready })
        val handled = runBlocking { withTimeout(10_000) { vm.browserEffects.take(2).toList() } }
        assertEquals(listOf(false, true), handled.map { (it as BrowserEffect.Handled).claimed })
        assertEquals(Session(a, NEW), sessions.value)
        assertEquals(1, sent("a", TOKEN_PATH).size)
    }

    @Test
    fun anAuthTabCallbackWhoseClaimFailsOnStorageIsClaimedOnTryAgain() {
        val a = base("a")
        on("a", TOKEN_PATH, reply(200, TOKENS))
        on("a", ME_PATH, reply(200, ME))
        val vm = waitingForBrowser(a)
        vm.nextEffect()
        pending.failNextTake = true

        onMain { vm.browserReturned(BrowserOutcome.Callback("par://auth/callback?code=SYNTHETIC-code&state=$STATE")) }
        assertEquals(LaunchState.Blocked(BlockReason.AuthStorage), vm.await { it is LaunchState.Blocked })
        assertTrue(sent("a", TOKEN_PATH).isEmpty())

        onMain { vm.retry() }
        assertEquals(LaunchState.Ready(a), vm.await { it is LaunchState.Ready })
        assertEquals(Session(a, NEW), sessions.value)
        assertEquals(1, sent("a", TOKEN_PATH).size)
    }

    @Test
    fun changeServerAnswersACallbackKeptByAFailedClaimAsUnclaimed() {
        val a = base("a")
        val vm = waitingForBrowser(a)
        vm.nextEffect()
        pending.failNextTake = true

        onMain { vm.callbackArrived(AuthCallback.Code("SYNTHETIC-code", STATE)) }
        assertEquals(LaunchState.Blocked(BlockReason.AuthStorage), vm.await { it is LaunchState.Blocked })
        vm.noEffect()

        onMain { vm.changeServer() }
        assertEquals(BrowserEffect.Handled(false), vm.nextEffect())
        vm.await { it is LaunchState.Picker }
        assertNull(pending.value)
        assertTrue(sent("a", TOKEN_PATH).isEmpty())
    }
}
