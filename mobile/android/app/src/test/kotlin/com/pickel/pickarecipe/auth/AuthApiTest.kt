package com.pickel.pickarecipe.auth

import java.util.concurrent.TimeUnit
import kotlinx.coroutines.NonCancellable
import kotlinx.coroutines.async
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.withContext
import kotlinx.coroutines.yield
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.jsonObject
import mockwebserver3.MockResponse
import mockwebserver3.MockWebServer
import mockwebserver3.RecordedRequest
import mockwebserver3.SocketEffect
import okhttp3.Dispatcher
import okhttp3.OkHttpClient
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test

private val PAIR = TokenPair("SYNTHETIC-access", "SYNTHETIC-refresh", "SYNTHETIC-account")

class AuthApiTest {
    private val server = MockWebServer()
    private val api = AuthApi("PickARecipeApp/7 (android; bridge 1)", "Google Pixel 9")
    private val base get() = server.url("/recipes").toString()
    private val tokenFixture = fixtureText("token-pair.v1.json")
    private val loginUrlFixture = fixtureText("login-url.v1.json")

    @Before
    fun setUp() = server.start()

    @After
    fun tearDown() = server.close()

    private fun reply(code: Int, body: String = "", vararg headers: Pair<String, String>) = server.enqueue(
        MockResponse.Builder().code(code).body(body).apply { headers.forEach { (k, v) -> addHeader(k, v) } }.build(),
    )

    private fun RecordedRequest.json() = Json.parseToJsonElement(body!!.utf8()).jsonObject

    private fun RecordedRequest.assertBare(path: String) {
        assertEquals("/recipes$path", url.encodedPath)
        assertNull(headers["Authorization"])
        assertNull(headers["Cookie"])
        assertEquals("PickARecipeApp/7 (android; bridge 1)", headers["User-Agent"])
    }

    private fun tokenBody(vararg changes: Pair<String, JsonElement?>): String {
        val map = Json.parseToJsonElement(tokenFixture).jsonObject.toMutableMap()
        changes.forEach { (key, value) -> if (value == null) map.remove(key) else map[key] = value }
        return JsonObject(map).toString()
    }

    @Test
    fun passwordLoginPostsTheUntrimmedPasswordOnce() = runBlocking {
        reply(200, tokenFixture)
        assertEquals(AuthResult.Ok(PAIR), api.login(base, "ada", " pass word "))
        val request = server.takeRequest()
        request.assertBare(LOGIN_PATH)
        assertEquals("POST", request.method)
        val expected = mapOf("username" to "ada", "password" to " pass word ", "platform" to "android", "device_label" to "Google Pixel 9")
        assertEquals(expected.mapValues { JsonPrimitive(it.value) }, request.json())
    }

    @Test
    fun readsTheTokenFixtureAndRefusesAnyOtherShape() = runBlocking {
        val malformed = listOf(
            "access_token" to null, "refresh_token" to null, "token_type" to null, "expires_in" to null,
            "access_token" to JsonPrimitive(""), "refresh_token" to JsonPrimitive(7), "token_type" to JsonPrimitive("bearer"),
            "expires_in" to JsonPrimitive("900"), "expires_in" to JsonPrimitive(0), "expires_in" to JsonPrimitive(-1),
            "expires_in" to JsonPrimitive(1.5), "expires_in" to JsonPrimitive(true),
        )
        for (change in malformed) {
            reply(200, tokenBody(change))
            assertEquals(change.toString(), AuthResult.Malformed, api.exchange(base, "SYNTHETIC-code", "SYNTHETIC-verifier"))
        }
        reply(200, tokenBody("scope" to JsonPrimitive("extra")))
        assertEquals(AuthResult.Ok(PAIR), api.exchange(base, "SYNTHETIC-code", "SYNTHETIC-verifier"))
        reply(200, "<html>")
        assertEquals(AuthResult.Malformed, api.exchange(base, "SYNTHETIC-code", "SYNTHETIC-verifier"))
    }

    @Test
    fun theAccountIdIsOptionalAndOnlyAShortString() = runBlocking {
        val bare = PAIR.copy(accountId = null)
        for (value in listOf(null, JsonPrimitive(""), JsonPrimitive(7), JsonPrimitive("x".repeat(257)))) {
            reply(200, tokenBody("account_id" to value))
            assertEquals(value.toString(), AuthResult.Ok(bare), api.exchange(base, "SYNTHETIC-code", "SYNTHETIC-verifier"))
        }
        reply(200, tokenBody("account_id" to JsonPrimitive("SYNTHETIC-other")))
        assertEquals(AuthResult.Ok(PAIR.copy(accountId = "SYNTHETIC-other")), api.refresh(base, "SYNTHETIC-refresh"))
    }

    @Test
    fun aReplyMayFillSixtyFourKibibytesButNotPassThem() = runBlocking {
        val unpadded = tokenBody("pad" to JsonPrimitive("")).length
        for ((size, expected) in listOf(65_536 to AuthResult.Ok(PAIR), 65_537 to AuthResult.Malformed)) {
            val body = tokenBody("pad" to JsonPrimitive("x".repeat(size - unpadded)))
            assertEquals(size, body.encodeToByteArray().size)
            reply(200, body)
            assertEquals(size.toString(), expected, api.exchange(base, "SYNTHETIC-code", "SYNTHETIC-verifier"))
        }
    }

    @Test
    fun passwordRejectionsAreTypedAndOnlyThrottlingShowsServerText() = runBlocking {
        reply(401, """{"error":"Invalid username or password"}""")
        assertEquals(AuthResult.Rejected(401), api.login(base, "ada", "wrong"))
        reply(409, """{"error":"No account yet","setup_required":true}""")
        assertEquals(AuthResult.Rejected(409, setupRequired = true), api.login(base, "ada", "pw"))
        reply(429, """{"error":"Too many attempts.\u202e Wait."}""", "Retry-After" to "30")
        assertEquals(AuthResult.Rejected(429, "Too many attempts. Wait.", 30), api.login(base, "ada", "pw"))
        reply(429, """{"error":"${"x".repeat(300)}"}""", "Retry-After" to "+5")
        assertEquals(AuthResult.Rejected(429, "x".repeat(200), null), api.login(base, "ada", "pw"))
        reply(429, """{"error":"Wait."}""")
        assertEquals(AuthResult.Rejected(429, "Wait.", null), api.login(base, "ada", "pw"))
        reply(429, """{"error":"Wait."}""", "Retry-After" to "Wed, 21 Oct 2026 07:28:00 GMT")
        assertEquals(AuthResult.Rejected(429, "Wait.", null), api.login(base, "ada", "pw"))
        reply(503, """{"error":"Mobile auth is not configured"}""")
        assertEquals(AuthResult.Rejected(503), api.login(base, "ada", "pw"))
        reply(400, """{"error":"This server uses single sign-on"}""")
        assertEquals(AuthResult.Rejected(400), api.login(base, "ada", "pw"))
    }

    @Test
    fun exchangeSendsTheCodeAndVerifierWithoutABearer() = runBlocking {
        reply(200, tokenFixture)
        assertEquals(AuthResult.Ok(PAIR), api.exchange(base, "SYNTHETIC-code", "SYNTHETIC-verifier"))
        val request = server.takeRequest()
        request.assertBare(TOKEN_PATH)
        val expected = mapOf("code" to "SYNTHETIC-code", "code_verifier" to "SYNTHETIC-verifier", "platform" to "android", "device_label" to "Google Pixel 9")
        assertEquals(expected.mapValues { JsonPrimitive(it.value) }, request.json())
        reply(400, """{"error":"invalid_grant"}""")
        assertEquals(AuthResult.Rejected(400), api.exchange(base, "SYNTHETIC-code", "SYNTHETIC-verifier"))
    }

    @Test
    fun credentialCallsFollowNoRedirectAndAreNeverResent() = runBlocking {
        reply(307, "", "Location" to "${server.url("/elsewhere")}")
        assertEquals(AuthResult.Rejected(307), api.exchange(base, "SYNTHETIC-code", "SYNTHETIC-verifier"))
        reply(408)
        assertEquals(AuthResult.Rejected(408), api.login(base, "ada", "pw"))
        reply(401, "", "WWW-Authenticate" to "Basic")
        assertEquals(AuthResult.Rejected(401), api.refresh(base, "SYNTHETIC-refresh"))
        server.enqueue(MockResponse.Builder().onResponseStart(SocketEffect.ShutdownConnection).build())
        assertEquals(AuthResult.Transport, api.exchange(base, "SYNTHETIC-code", "SYNTHETIC-verifier"))
        assertEquals(4, server.requestCount)
    }

    @Test
    fun aRetryAfterZeroDoesNotResendTheCredential() = runBlocking {
        reply(503, "", "Retry-After" to "0")
        reply(200, tokenFixture)
        assertEquals(AuthResult.Rejected(503), api.login(base, "ada", "pw"))
        assertEquals(1, server.requestCount)
    }

    @Test
    fun loginUrlSendsTheChallengeAndReadsTheFixture() = runBlocking {
        reply(200, loginUrlFixture)
        val fixture = Json.parseToJsonElement(loginUrlFixture).jsonObject
        val expected = LoginUrl(fixture.str("auth_url"), fixture.str("state"))
        assertEquals(AuthResult.Ok(expected), api.loginUrl(base, "E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM"))
        val request = server.takeRequest()
        request.assertBare(LOGIN_URL_PATH)
        assertEquals(AUTH_CALLBACK_URI, request.url.queryParameter("redirect"))
        assertEquals("E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM", request.url.queryParameter("code_challenge"))
        assertEquals("S256", request.url.queryParameter("code_challenge_method"))
    }

    @Test
    fun loginUrlWithoutTheS256AcknowledgmentOpensNothing() = runBlocking {
        val fixture = Json.parseToJsonElement(loginUrlFixture).jsonObject
        reply(200, JsonObject(fixture - "code_challenge_method").toString())
        assertEquals(AuthResult.PkceUnsupported, api.loginUrl(base, "challenge"))
        reply(200, JsonObject(fixture + ("code_challenge_method" to JsonPrimitive("plain"))).toString())
        assertEquals(AuthResult.PkceUnsupported, api.loginUrl(base, "challenge"))
        reply(503, """{"error":"Single sign-on is not configured on this server."}""")
        assertEquals(AuthResult.Rejected(503), api.loginUrl(base, "challenge"))
        reply(200, "<html>")
        assertEquals(AuthResult.Malformed, api.loginUrl(base, "challenge"))
    }

    @Test
    fun loginUrlRefusesUnsafeBrowserAddresses() = runBlocking {
        val fixture = Json.parseToJsonElement(loginUrlFixture).jsonObject
        val bad = listOf(
            "auth_url" to "https://user@idp.example.test/authorize", "auth_url" to "https://idp.example.test/authorize#x",
            "auth_url" to "javascript:alert(1)", "auth_url" to "/authorize", "auth_url" to "par://auth/callback",
            "state" to "",
        )
        for ((key, value) in bad) {
            reply(200, JsonObject(fixture + (key to JsonPrimitive(value))).toString())
            assertEquals(value, AuthResult.Malformed, api.loginUrl(base, "challenge"))
        }
    }

    @Test
    fun refreshBlocksAndSendsOnlyTheRefreshToken() {
        reply(200, tokenFixture)
        assertEquals(AuthResult.Ok(PAIR), api.refresh(base, "SYNTHETIC-refresh"))
        val request = server.takeRequest()
        request.assertBare(REFRESH_PATH)
        assertEquals(mapOf("refresh_token" to JsonPrimitive("SYNTHETIC-refresh")), request.json())
        val url = base
        server.close()
        assertEquals(AuthResult.Transport, api.refresh(url, "SYNTHETIC-refresh"))
    }

    @Test
    fun refreshReportsRefusalsMalformedRepliesAndTimeouts() {
        reply(400, """{"error":"invalid_grant"}""")
        assertEquals(AuthResult.Rejected(400), api.refresh(base, "SYNTHETIC-refresh"))
        reply(200, tokenBody("refresh_token" to null))
        assertEquals(AuthResult.Malformed, api.refresh(base, "SYNTHETIC-refresh"))
        server.enqueue(MockResponse.Builder().code(200).body(tokenFixture).headersDelay(2, TimeUnit.SECONDS).build())
        val impatient = AuthApi("PickARecipeApp/7 (android; bridge 1)", null, bareAuthClient().newBuilder().callTimeout(300, TimeUnit.MILLISECONDS).build())
        assertEquals(AuthResult.Transport, impatient.refresh(base, "SYNTHETIC-refresh"))
    }

    @Test
    fun logoutPostsTheRefreshTokenAndGivesUpAfterFiveSeconds() = runBlocking {
        reply(204)
        assertEquals(AuthResult.Ok(Unit), api.logout(base, "SYNTHETIC-refresh"))
        val request = server.takeRequest()
        request.assertBare(LOGOUT_PATH)
        assertEquals(mapOf("refresh_token" to JsonPrimitive("SYNTHETIC-refresh")), request.json())
        reply(404)
        assertEquals(AuthResult.Rejected(404), api.logout(base, "SYNTHETIC-refresh"))
        server.enqueue(MockResponse.Builder().onResponseStart(SocketEffect.ShutdownConnection).build())
        assertEquals(AuthResult.Transport, api.logout(base, "SYNTHETIC-refresh"))
        server.enqueue(MockResponse.Builder().code(204).headersDelay(6, TimeUnit.SECONDS).build())
        val started = System.nanoTime()
        assertEquals(AuthResult.Transport, api.logout(base, "SYNTHETIC-refresh"))
        assertTrue(TimeUnit.NANOSECONDS.toMillis(System.nanoTime() - started) in 4_500..5_900)
    }

    @Test
    fun theLogoutDeadlineCoversTimeQueuedBehindOtherCalls() = runBlocking {
        val oneAtATime = OkHttpClient.Builder().dispatcher(Dispatcher().apply { maxRequestsPerHost = 1 }).build()
        val queued = AuthApi("PickARecipeApp/7 (android; bridge 1)", null, oneAtATime)
        server.enqueue(MockResponse.Builder().code(200).headersDelay(8, TimeUnit.SECONDS).build())
        reply(204)
        val hanging = async { queued.providerName(base) }
        while (oneAtATime.dispatcher.runningCallsCount() == 0) yield()
        val started = System.nanoTime()
        // Inside NonCancellable, as SessionManager.signOut calls it.
        assertEquals(AuthResult.Transport, withContext(NonCancellable) { queued.logout(base, "SYNTHETIC-refresh") })
        assertTrue(TimeUnit.NANOSECONDS.toMillis(System.nanoTime() - started) in 4_500..5_900)
        hanging.cancel()
    }

    @Test
    fun providerNameIsDisplayOnlyAndFallsBackToNull() = runBlocking {
        reply(200, """{"sso_provider_name":" \u2067Keycloak\u2069 ","sso_enabled":true}""")
        assertEquals("Keycloak", api.providerName(base))
        assertEquals("/recipes$AUTH_STATUS_PATH", server.takeRequest().url.encodedPath)
        for (body in listOf("""{"sso_provider_name":""}""", """{"sso_provider_name":7}""", "{}", "<html>")) {
            reply(200, body)
            assertNull(body, api.providerName(base))
        }
        reply(500)
        assertNull(api.providerName(base))
    }

    @Test
    fun meReadsTheIdentityThroughTheGivenClient() = runBlocking {
        val client = OkHttpClient.Builder().addInterceptor { it.proceed(it.request().newBuilder().header("X-Client", "authorized").build()) }.build()
        reply(200, """{"username":"ada","is_admin":false,"extra":1}""")
        assertEquals(AuthResult.Ok(MobileIdentity("ada", false)), api.me(base, client))
        val request = server.takeRequest()
        assertEquals("/recipes$ME_PATH", request.url.encodedPath)
        assertEquals("authorized", request.headers["X-Client"])
        for (body in listOf("""{"username":"ada","is_admin":"false"}""", """{"username":"ada"}""", """{"is_admin":true}""", "<html>")) {
            reply(200, body)
            assertEquals(body, AuthResult.Malformed, api.me(base, client))
        }
        reply(401)
        assertEquals(AuthResult.Rejected(401), api.me(base, client))
    }

    @Test
    fun cleansTheDeviceLabelAsTheServerDoes() {
        assertEquals("Google Pixel 9", deviceLabel("  Goo\u0000gle\u200e", "Pixel 9\n "))
        assertEquals("A".repeat(64), deviceLabel("A".repeat(70), null))
        assertEquals("\uD83C\uDF73".repeat(64), deviceLabel("\uD83C\uDF73".repeat(70), ""))
        assertEquals("x".repeat(63), deviceLabel("x".repeat(63), "y"))
        assertEquals("ab", deviceLabel("a\uD800b", null))
        assertNull(deviceLabel(null, " \u200f "))
    }

    private fun JsonObject.str(key: String) = (getValue(key) as JsonPrimitive).content
}
