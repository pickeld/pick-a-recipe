package com.pickel.pickarecipe.session

import com.pickel.pickarecipe.nav.AuthExpiredResult
import com.pickel.pickarecipe.nav.FirstLoad
import com.pickel.pickarecipe.nav.MintWait
import com.pickel.pickarecipe.nav.NavIntercept
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.async
import kotlinx.coroutines.flow.MutableSharedFlow
import kotlinx.coroutines.flow.emptyFlow
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.yield
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import mockwebserver3.MockResponse
import mockwebserver3.MockWebServer
import okhttp3.HttpUrl.Companion.toHttpUrl
import okhttp3.OkHttpClient
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test

class WebSessionHandoffTest {
    private val server = MockWebServer()
    private val base get() = server.url("/recipes").toString()
    private val fixtureCode = javaClass.classLoader!!.getResource("web-session.v1.json")!!.readText()
        .let { Json.parseToJsonElement(it).jsonObject["code"]!!.jsonPrimitive.content }
    private val session = FakeSession()
    private var now = 1_000_000L
    private val sleeps = mutableListOf<Long>()
    private val handoff = WebSessionHandoff(session, clock = { now }, sleep = { sleeps += it })

    private inner class FakeSession : SessionAccess {
        var signOuts = 0
        var gen = 1L
        var client = OkHttpClient()
        override val server get() = base
        override val generation get() = gen
        override fun authorizedClient() = client
        override val signedOut = MutableSharedFlow<Unit>()
        override suspend fun signOut() {
            signOuts++
        }
    }

    @Before
    fun setUp() = server.start()

    @After
    fun tearDown() = server.close()

    private fun minted() = MockResponse.Builder().code(200).body("""{"code":"$fixtureCode"}""").build()

    private fun busy(seconds: String) = MockResponse.Builder().code(429).addHeader("Retry-After", seconds).build()

    private fun firstLoad(next: String): FirstLoad? = runBlocking { handoff.prepareFirstLoad(base, next) }

    @Test
    fun buildsTheHandoffUrlAndHeaderFromTheMintedCode() {
        server.enqueue(minted())
        val load = firstLoad("/library/1?tab=a&b=c")!!
        val url = load.url.toHttpUrl()
        assertEquals("/recipes/auth/app-session", url.encodedPath)
        assertEquals(fixtureCode, url.queryParameter("code"))
        assertEquals("/library/1?tab=a&b=c", url.queryParameter("next"))
        assertEquals(mapOf("X-PAR-Handoff" to "1"), load.headers)

        val request = server.takeRequest()
        assertEquals("POST", request.method)
        assertEquals("/recipes/api/mobile/web-session", request.url.encodedPath)
        assertNull(request.headers["X-PAR-Handoff"])
    }

    @Test
    fun theFirstHandoffCountsOnlyOnceItLandsOnContent() {
        repeat(2) { server.enqueue(minted()) }
        runBlocking {
            val owner = firstLoad("/library")!!
            val waiter = async { handoff.prepareFirstLoad(base, "/shopping") }
            yield()
            assertFalse(handoff.webSignedIn(base))
            // A redirect to the login page, or a load that failed, is not a landing.
            handoff.handoffFinished(base, "$base/login?next=/library", ok = true)
            val again = waiter.await()!!
            assertTrue(again.headers.isNotEmpty())
            assertEquals("/shopping", again.url.toHttpUrl().queryParameter("next"))
            assertTrue(owner.headers.isNotEmpty())
            val third = async { handoff.prepareFirstLoad(base, "/planner") }
            yield()
            handoff.handoffFinished(base, "$base/shopping", ok = true)
            // Landed: a plain load for everyone else, without a third mint.
            assertNull(third.await())
        }
        assertTrue(handoff.webSignedIn(base))
        assertNull(firstLoad("/"))
        assertEquals(2, server.requestCount)
    }

    @Test
    fun aHandoffThatNeverLandsLetsTheNextPageMintAndANewSessionNeedsItsOwn() {
        repeat(3) { server.enqueue(minted()) }
        assertTrue(firstLoad("/library")!!.headers.isNotEmpty())
        handoff.handoffFinished(base, null, ok = false)
        assertTrue(firstLoad("/library")!!.headers.isNotEmpty())
        handoff.handoffFinished(base, "$base/library", ok = false)
        assertFalse(handoff.webSignedIn(base))
        assertTrue(firstLoad("/library")!!.headers.isNotEmpty())
        handoff.handoffFinished(base, "$base/library", ok = true)
        assertTrue(handoff.webSignedIn(base))
        session.gen++
        assertFalse(handoff.webSignedIn(base))
        assertEquals(3, server.requestCount)
    }

    @Test
    fun replacesAnUnsafeNextWithTheRoot() {
        server.enqueue(minted())
        assertEquals("/", firstLoad("//evil.example/x")!!.url.toHttpUrl().queryParameter("next"))
    }

    @Test
    fun keepsOnlySameOriginContentPaths() {
        listOf("/", "/library/1?x=1#top", "/a+b", "/library/ספר", "/a%2e%2e").forEach { assertEquals(it, it, safeNext(it)) }
        listOf(
            "", "library", "//evil", "https://evil.example/", "/auth/app-session?code=x", "/API/x", "/socket.io/",
            "/logout", "/%2f%2fevil", "/a%5Cb", "/a/../logout", "/%2e%2e/x", "/x y", "/x\\y", "/x\u0000", "/x\u200e",
            "/x%00", "/x%zz",
        ).forEach { assertEquals(it, "/", safeNext(it)) }
    }

    @Test
    fun waitsOutRetryAfterThenSucceeds() {
        server.enqueue(busy("3"))
        server.enqueue(minted())
        assertEquals(fixtureCode, firstLoad("/")!!.url.toHttpUrl().queryParameter("code"))
        assertEquals(listOf(3_000L), sleeps)
        assertEquals(2, server.requestCount)
    }

    @Test
    fun givesUpOnceRetryAfterPassesTheCap() {
        repeat(3) { server.enqueue(busy("4")) }
        assertNull(firstLoad("/"))
        assertEquals(listOf(4_000L, 4_000L), sleeps)
        assertEquals(3, server.requestCount)
    }

    @Test
    fun givesUpAtOnceOnARetryAfterLongerThanTheCap() {
        server.enqueue(busy("60"))
        assertNull(firstLoad("/"))
        assertEquals(emptyList<Long>(), sleeps)
    }

    @Test
    fun aRejectedBearerSignsOut() {
        server.enqueue(MockResponse.Builder().code(401).body("""{"error":"Authentication required"}""").build())
        assertNull(firstLoad("/"))
        assertEquals(1, session.signOuts)
    }

    @Test
    fun aMintsRefusedRefreshIsAnExpiryAndKeepsTheProfile() {
        // As RefreshAuthenticator does: the refused refresh ends the session (clearIf), then the 401 surfaces.
        session.client = OkHttpClient.Builder()
            .addInterceptor { chain -> chain.proceed(chain.request()).also { if (it.code == 401) session.gen++ } }
            .build()
        repeat(2) { server.enqueue(MockResponse.Builder().code(401).build()) }
        assertEquals(AuthExpiredResult.NeedsSignIn, runBlocking { handoff.onAuthExpired(base, "/shopping") })
        assertNull(firstLoad("/"))
        assertEquals(0, session.signOuts)
    }

    @Test
    fun aRejectedBearerDuringExpiryReportsSignedOutToEveryCaller() {
        server.enqueue(MockResponse.Builder().code(401).build())
        val (owner, waiter) = runBlocking {
            val a = async { handoff.onAuthExpired(base, "/planner") }
            val b = async { handoff.onAuthExpired(base, "/shopping") }
            a.await() to b.await()
        }
        assertEquals(AuthExpiredResult.SignedOut, owner)
        assertEquals(AuthExpiredResult.SignedOut, waiter)
        assertEquals(1, server.requestCount)
        assertEquals(1, session.signOuts)
    }

    @Test
    fun anythingElseLoadsNextWithoutAHandoff() {
        listOf(
            MockResponse.Builder().code(500).build(),
            MockResponse.Builder().code(302).addHeader("Location", "https://elsewhere.example/").build(),
            MockResponse.Builder().code(200).body("""{"code":""}""").build(),
            MockResponse.Builder().code(200).body("""{"code":7}""").build(),
            MockResponse.Builder().code(200).body("not json").build(),
        ).forEach { server.enqueue(it) }
        repeat(5) { assertNull(firstLoad("/")) }
        assertEquals(0, session.signOuts)
    }

    @Test
    fun mintsNothingForAnotherServer() {
        assertNull(runBlocking { handoff.prepareFirstLoad("https://other.example", "/") })
        assertEquals(0, server.requestCount)
    }

    private fun AuthExpiredResult.load() = (this as? AuthExpiredResult.Load)?.load

    private fun expired(path: String) = runBlocking { handoff.onAuthExpired(base, path) }.load()

    private fun plain(path: String) = FirstLoad(base + path, emptyMap())

    @Test
    fun authExpiredMintsAtMostOncePer30Seconds() {
        repeat(2) { server.enqueue(minted()) }
        assertEquals("/planner", expired("/planner")!!.url.toHttpUrl().queryParameter("next"))
        now += WebSessionHandoff.REHANDOFF_INTERVAL_MS - 1
        assertNull(expired("/planner"))
        now += 1
        assertTrue(expired("/planner")!!.headers.isNotEmpty())
        assertEquals(2, server.requestCount)
        assertEquals(0, session.signOuts)
    }

    @Test
    fun simultaneousExpiryReportsShareOneMintAndNeverSignOut() {
        server.enqueue(minted())
        val (first, second) = runBlocking {
            val a = async { handoff.onAuthExpired(base, "/planner") }
            val b = async { handoff.onAuthExpired(base, "/shopping") }
            a.await().load() to b.await().load()
        }
        assertEquals("/planner", first!!.url.toHttpUrl().queryParameter("next"))
        assertEquals(plain("/shopping"), second)
        assertEquals(1, server.requestCount)
        assertEquals(0, session.signOuts)
    }

    @Test
    fun aLoginDuringAMintJoinsItWithoutSigningOut() {
        server.enqueue(busy("1"))
        server.enqueue(minted())
        val gate = CompletableDeferred<Unit>()
        val waiting = WebSessionHandoff(session, clock = { now }, sleep = { gate.await() })
        runBlocking {
            val owner = async { waiting.onAuthExpired(base, "/planner") }
            while (server.requestCount == 0) yield()
            assertEquals(NavIntercept.Rehandoff("/planner"), waiting.classify(base, "$base/login"))
            gate.complete(Unit)
            assertTrue(owner.await().load()!!.headers.isNotEmpty())
        }
        assertEquals(2, server.requestCount)
        assertEquals(0, session.signOuts)
    }

    @Test
    fun aWaitingCallersLoginRedirectBeforeTheCookieLandsNeverSignsOut() {
        server.enqueue(minted())
        val waiter = runBlocking {
            val owner = async { handoff.onAuthExpired(base, "/planner") }
            val waiter = async { handoff.onAuthExpired(base, "/shopping") }
            owner.await()
            waiter.await().load()
        }
        assertEquals(plain("/shopping"), waiter)
        now += 1
        assertEquals(NavIntercept.NeedsSignIn, handoff.classify(base, "$base/login?next=/shopping"))
        assertNull(expired("/shopping"))
        assertEquals(1, server.requestCount)
        assertEquals(0, session.signOuts)
    }

    @Test
    fun aFailedMintNeverSignsOutAndARetryMintsAtOnce() {
        server.enqueue(MockResponse.Builder().code(500).build())
        val (owner, waiter) = runBlocking {
            val a = async { handoff.onAuthExpired(base, "/planner") }
            val b = async { handoff.onAuthExpired(base, "/shopping") }
            a.await() to b.await()
        }
        assertEquals(AuthExpiredResult.NeedsSignIn, owner)
        assertEquals(AuthExpiredResult.NeedsSignIn, waiter)
        // Nothing was minted, so nothing throttles the retry.
        now += 1
        assertEquals(NavIntercept.Rehandoff("/shopping"), handoff.classify(base, "$base/login"))
        server.enqueue(minted())
        assertTrue(expired("/planner")!!.headers.isNotEmpty())
        assertEquals(2, server.requestCount)
        assertEquals(0, session.signOuts)
    }

    private fun expiredWaiting(path: String, gate: WebSessionHandoff = handoff, onWait: (MintWait) -> Unit) =
        runBlocking { gate.onAuthExpired(base, path, onWait) }.load()

    @Test
    fun aRecoveryWaitsOutRetryAfterUpToAMinuteAndSaysSo() {
        server.enqueue(busy("55"))
        server.enqueue(minted())
        val waits = mutableListOf<Long>()
        assertTrue(expiredWaiting("/planner") { waits += it.ms }!!.headers.isNotEmpty())
        assertEquals(listOf(55_000L), waits)
        assertEquals(listOf(55_000L), sleeps)
        assertEquals(2, server.requestCount)
    }

    @Test
    fun aRecoveryGivesUpAtOncePastAMinuteAndNeverSignsOut() {
        server.enqueue(busy("61"))
        val waits = mutableListOf<Long>()
        assertNull(expiredWaiting("/planner") { waits += it.ms })
        assertEquals(emptyList<Long>(), waits)
        assertEquals(emptyList<Long>(), sleeps)
        assertEquals(0, session.signOuts)
    }

    @Test
    fun retryMintsNowAndCancelGivesUpWithoutThrottling() {
        val stuck = WebSessionHandoff(session, clock = { now }, sleep = { CompletableDeferred<Unit>().await() })
        server.enqueue(busy("30"))
        assertNull(expiredWaiting("/planner", stuck) { it.cancel() })
        assertEquals(1, server.requestCount)
        // A cancelled wait minted nothing, so nothing throttles the next recovery, and Retry doesn't wait.
        server.enqueue(busy("30"))
        server.enqueue(minted())
        assertTrue(expiredWaiting("/planner", stuck) { it.retryNow() }!!.headers.isNotEmpty())
        assertEquals(3, server.requestCount)
        assertEquals(0, session.signOuts)
    }

    @Test
    fun aRetryThatCutsTheWaitShortSpendsOnlyTheTimeWaited() {
        // 40 s announced, Retry after 5 s, then 35 s more: 40 s of the minute spent, so it still waits.
        val stuck = WebSessionHandoff(session, clock = { now }, sleep = { CompletableDeferred<Unit>().await() })
        server.enqueue(busy("40"))
        server.enqueue(busy("35"))
        server.enqueue(minted())
        val waits = mutableListOf<Long>()
        val load = expiredWaiting("/planner", stuck) {
            waits += it.ms
            now += 5_000
            it.retryNow()
        }
        assertTrue(load!!.headers.isNotEmpty())
        assertEquals(listOf(40_000L, 35_000L), waits)
        assertEquals(3, server.requestCount)
    }

    @Test
    fun aCallerJoiningAWaitingMintIsToldOfTheWait() {
        server.enqueue(busy("20"))
        server.enqueue(minted())
        val gate = CompletableDeferred<Unit>()
        val waiting = WebSessionHandoff(session, clock = { now }, sleep = { gate.await() })
        val joined = mutableListOf<MintWait>()
        runBlocking {
            val owner = async { waiting.onAuthExpired(base, "/planner") }
            while (server.requestCount == 0) yield()
            yield()
            val waiter = async { waiting.onAuthExpired(base, "/shopping") { joined += it } }
            while (joined.isEmpty()) yield()
            assertEquals(20_000L, joined.single().ms)
            joined.single().retryNow()
            assertTrue(owner.await().load()!!.headers.isNotEmpty())
            assertEquals(plain("/shopping"), waiter.await().load())
        }
    }

    @Test
    fun theThrottleAndTheLastPathBelongToOneSession() {
        server.enqueue(minted())
        assertEquals(NavIntercept.Proceed, handoff.classify(base, "$base/library/7"))
        assertTrue(expired("/library/7")!!.headers.isNotEmpty())
        // Signed out and in again within 30 s: the new session neither inherits the throttle nor the old path.
        session.gen++
        now += 1
        assertEquals(NavIntercept.Rehandoff("/"), handoff.classify(base, "$base/login"))
        server.enqueue(minted())
        assertTrue(expired("/shopping")!!.headers.isNotEmpty())
        assertEquals(2, server.requestCount)
    }

    @Test
    fun aCancelledMintLeavesItsWaitersWithNull() {
        server.enqueue(busy("1"))
        val waiting = WebSessionHandoff(session, clock = { now }, sleep = { CompletableDeferred<Unit>().await() })
        runBlocking {
            val owner = async { waiting.onAuthExpired(base, "/planner") }
            while (server.requestCount == 0) yield()
            val waiter = async { waiting.onAuthExpired(base, "/shopping") }
            yield()
            owner.cancel()
            assertEquals(AuthExpiredResult.NeedsSignIn, waiter.await())
        }
        assertEquals(NavIntercept.Rehandoff("/shopping"), waiting.classify(base, "$base/login"))
        assertEquals(0, session.signOuts)
    }

    @Test
    fun repeatedExpiryWithinTheWindowFallsBackWithoutSigningOut() {
        server.enqueue(minted())
        assertTrue(expired("/planner")!!.headers.isNotEmpty())
        now += 5_000
        assertNull(expired("/planner"))
        assertNull(expired("/library"))
        assertEquals(1, server.requestCount)
        assertEquals(0, session.signOuts)
    }

    @Test
    fun loginRehandsOffToTheLastContentPathThenProceeds() {
        assertEquals(NavIntercept.Proceed, handoff.classify(base, "$base/library/1?x=2"))
        assertEquals(NavIntercept.Rehandoff("/library/1?x=2"), handoff.classify(base, "$base/login?next=/x"))
        server.enqueue(minted())
        val load = runBlocking { handoff.rehandoff(base, "/library/1?x=2") }!!
        assertEquals("/library/1?x=2", load.url.toHttpUrl().queryParameter("next"))
        assertTrue(load.headers.isNotEmpty())
        now += 1
        assertNull(runBlocking { handoff.rehandoff(base, "/library/1?x=2") })
        assertEquals(NavIntercept.NeedsSignIn, handoff.classify(base, "$base/login"))
        now += WebSessionHandoff.REHANDOFF_INTERVAL_MS
        assertEquals(NavIntercept.Rehandoff("/library/1?x=2"), handoff.classify(base, "$base/login/"))
    }

    @Test
    fun matchesPathsAsTheServerDecodesThem() {
        listOf("/%6Cogout", "/%6cogout", "//logout", "/%2Flogout", "/%2flogout", "/library%2F..%2Flogout", "/a%5C..%5Clogout")
            .forEach { assertEquals(it, NavIntercept.SignOut, handoff.classify(base, "$base$it")) }
        // OkHttp sends a stray % as %25, so the server routes /logout%zz literally.
        // Flask routes only /logout itself: a trailing slash or a decoded %3F is a 404 there, never a sign-out.
        listOf("/library%2F..%2Fauth", "/library%5Cx", "/logout%zz", "/logout/", "/logout%3Fall=1", "/logout%3f", "/logout/x")
            .forEach { assertEquals(it, NavIntercept.Proceed, handoff.classify(base, "$base$it")) }
        assertEquals(NavIntercept.Rehandoff("/"), handoff.classify(base, "$base/%6Cogin"))
    }

    @Test
    fun refusesEncodedAuthAppLinks() {
        val root = "https://h"
        listOf(
            "/%61uth/app-session?code=x", "//auth/app-session?code=x", "/auth%2Fapp-session", "/auth%2fapp-session",
            "/library%2F..%2Fauth", "/%2E%2E/auth", "/a%5Cb", "/a%5cb",
        ).forEach { assertFalse(it, handoff.acceptsAppLink(root, "$root$it")) }
        val recipes = "https://h/recipes"
        listOf("/recipes/%61uth/app-session?code=x", "/recipes//auth/app-session", "/%72ecipes/%61uth", "/recipes%2Fauth")
            .forEach { assertFalse(it, handoff.acceptsAppLink(recipes, "https://h$it")) }
        assertTrue(handoff.acceptsAppLink(recipes, "https://h/recipes/%6Cibrary/3"))
    }

    @Test
    fun classifiesLogoutAuthAndOtherOrigins() {
        assertEquals(NavIntercept.SignOut, handoff.classify(base, "$base/logout"))
        assertEquals(NavIntercept.SignOut, handoff.classify(base, "$base/logout?all=1"))
        assertEquals(NavIntercept.Proceed, handoff.classify(base, "$base/auth/oidc/start"))
        assertEquals(NavIntercept.Proceed, handoff.classify(base, "https://elsewhere.example/recipes/login"))
        val root = server.url("/login").toString()
        assertEquals(NavIntercept.Proceed, handoff.classify(base, root))
        // An /auth link is never remembered as the page to come back to.
        assertEquals(NavIntercept.Rehandoff("/"), handoff.classify(base, "$base/login"))
        assertEquals(NavIntercept.Proceed, handoff.classify(base, "$base/loginx"))
    }

    @Test
    fun withoutANativeSessionOnlyLoginIsRefused() {
        val anonymous = WebSessionHandoff(
            object : SessionAccess {
                override val server: String? = null
                override val generation = 0L
                override fun authorizedClient() = OkHttpClient()
                override val signedOut = emptyFlow<Unit>()
                override suspend fun signOut() = Unit
            },
        )
        // Never the web login page: it would sign some account into this WebView's profile.
        assertEquals(NavIntercept.NeedsSignIn, anonymous.classify(base, "$base/login"))
        assertEquals(NavIntercept.Proceed, anonymous.classify(base, "$base/logout"))
        assertEquals(AuthExpiredResult.NeedsSignIn, runBlocking { anonymous.onAuthExpired(base, "/") })
        assertNull(runBlocking { anonymous.rehandoff(base, "/") })
        assertEquals(0, server.requestCount)
    }

    @Test
    fun theHeaderNeverLeavesAMintedLoad() {
        val urls = listOf("/auth/app-session?code=someone-elses", "/login", "/logout", "/library", "/auth/app-session")
        urls.forEach { assertFalse(handoff.classify(base, "$base$it").toString().contains("X-PAR-Handoff")) }
        assertEquals(0, server.requestCount)
    }

    @Test
    fun neverRoutesAuthAppLinksIntoTheWebView() {
        assertTrue(handoff.acceptsAppLink(base, "$base/library/3"))
        assertFalse(handoff.acceptsAppLink(base, "$base/auth/app-session?code=x"))
        assertFalse(handoff.acceptsAppLink(base, "$base/auth"))
        assertFalse(handoff.acceptsAppLink(base, "https://elsewhere.example/recipes/library"))
    }

    @Test
    fun theWebLoginPageNeverLoadsEvenInsideTheCooldown() {
        server.enqueue(minted())
        assertTrue(expired("/planner")!!.headers.isNotEmpty())
        // The code was refused (the family was revoked meanwhile): the server redirects to /login.
        now += 1
        listOf("/login", "/login?next=/planner", "/%6Cogin", "/library%2F..%2Flogin").forEach {
            assertEquals(it, NavIntercept.NeedsSignIn, handoff.classify(base, "$base$it"))
        }
        now += WebSessionHandoff.REHANDOFF_INTERVAL_MS
        assertEquals(NavIntercept.Rehandoff("/planner"), handoff.classify(base, "$base/library%2F..%2Flogin"))
        assertEquals(1, server.requestCount)
        assertEquals(0, session.signOuts)
    }

    @Test
    fun aShellsGateNeverCarriesAnotherSessionsCode() {
        val shell = handoff.bound(session.gen)
        // Another account signs in while the mint is out: its bearer minted this code.
        session.client = OkHttpClient.Builder().addInterceptor { chain -> chain.proceed(chain.request()).also { session.gen++ } }.build()
        server.enqueue(minted())
        assertNull(runBlocking { shell.prepareFirstLoad(base, "/library") })
        assertEquals(AuthExpiredResult.NeedsSignIn, runBlocking { shell.onAuthExpired(base, "/library") })
        assertNull(runBlocking { shell.rehandoff(base, "/library") })
        assertEquals(NavIntercept.NeedsSignIn, shell.classify(base, "$base/login"))
        shell.handoffFinished(base, "$base/library", ok = true)
        assertFalse(shell.webSignedIn(base))
        // Only the one request: a stale shell mints nothing more.
        assertEquals(1, server.requestCount)
        // The current session's own shell still signs in.
        session.client = OkHttpClient()
        now += WebSessionHandoff.REHANDOFF_INTERVAL_MS
        server.enqueue(minted())
        assertTrue(runBlocking { handoff.bound(session.gen).prepareFirstLoad(base, "/library") }!!.headers.isNotEmpty())
    }
}
