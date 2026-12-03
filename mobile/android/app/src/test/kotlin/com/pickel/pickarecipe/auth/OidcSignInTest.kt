package com.pickel.pickarecipe.auth

import kotlinx.coroutines.CoroutineStart
import kotlinx.coroutines.async
import kotlinx.coroutines.launch
import kotlinx.coroutines.runBlocking
import okhttp3.OkHttpClient
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

private const val A = "https://a.example.test/recipes"
private const val B = "https://b.example.test"
private const val NOW = 1_796_212_800_000L
private const val STATE = "SYNTHETIC-012345678901234567890123456789012"
private const val AUTH_URL = "https://idp.example.test/authorize?client_id=synthetic-client&state=$STATE"
private const val CODE_URI = "par://auth/callback?code=SYNTHETIC-code&state=$STATE"
private val RETAINED = TokenPair("SYNTHETIC-a0", "SYNTHETIC-r0", "SYNTHETIC-account")
private val ISSUED = TokenPair("SYNTHETIC-a1", "SYNTHETIC-r1", "SYNTHETIC-account")
private val OTHER = TokenPair("SYNTHETIC-a2", "SYNTHETIC-r2", "SYNTHETIC-account")

private class FakeAuth : AuthTransport {
    val challenges = mutableListOf<String>()
    val exchanges = mutableListOf<Triple<String, String, String>>()
    val logouts = mutableListOf<Pair<String, String>>()
    var refreshes = 0
    var loginReply: AuthResult<LoginUrl> = AuthResult.Ok(LoginUrl(AUTH_URL, STATE))
    var exchangeReply: AuthResult<TokenPair> = AuthResult.Ok(ISSUED)
    var holdLoginUrl: Hold? = null
    var holdExchange: Hold? = null

    override suspend fun loginUrl(server: String, challenge: String): AuthResult<LoginUrl> {
        challenges += challenge
        holdLoginUrl?.also { holdLoginUrl = null }?.pass()
        return loginReply
    }

    override suspend fun exchange(server: String, code: String, verifier: String): AuthResult<TokenPair> {
        exchanges += Triple(server, code, verifier)
        holdExchange?.also { holdExchange = null }?.pass()
        return exchangeReply
    }

    override fun refresh(server: String, refreshToken: String): AuthResult<TokenPair> {
        refreshes++
        return AuthResult.Transport
    }

    override suspend fun logout(server: String, refreshToken: String): AuthResult<Unit> {
        logouts += server to refreshToken
        return AuthResult.Ok(Unit)
    }

    override suspend fun login(server: String, username: String, password: String) = error("unused")
    override suspend fun providerName(server: String) = error("unused")
    override suspend fun me(server: String, client: OkHttpClient) = error("unused")
}

class OidcSignInTest {
    private val sessions = MemorySessions()
    private val pending = MemoryPending()
    private val auth = FakeAuth()
    private var now = NOW
    private val manager = SessionManager(sessions, pending, auth) { now }

    /** What `/me` answers the stand-in for LaunchViewModel.acceptPair. */
    private var meReply: AuthResult<MobileIdentity> = AuthResult.Ok(MobileIdentity("cook", isAdmin = false))
    private var holdMe: Hold? = null
    private var identity: MobileIdentity? = null

    /** The PR 3 contract: install, then `/me`; a pair `/me` won't vouch for is revoked, generation-guarded. */
    private suspend fun acceptPair(ticket: AuthTicket, pair: TokenPair) {
        val installed = manager.install(ticket, pair) as? InstallResult.Installed ?: return
        holdMe?.also { holdMe = null }?.pass()
        when (val me = meReply) {
            is AuthResult.Ok -> identity = me.value
            else -> manager.signOut(remote = true, expected = installed.snapshot.generation)
        }
    }

    private val oidc = OidcSignIn(manager, auth, ::acceptPair, clock = { now })

    private suspend fun selected(server: String = A, retained: TokenPair? = null) {
        manager.selectServer(server)
        if (retained != null) manager.install(manager.beginSignIn(server), retained)
    }

    private suspend fun launched(server: String = A): BrowserRequest =
        (oidc.begin(server) as BeginResult.Launch).request

    // signIn

    @Test
    fun beginStoresTheAttemptBeforeHandingOverTheExactUrl() = runBlocking {
        selected()
        val request = launched()
        assertEquals(AUTH_URL, request.url)
        assertEquals(A, pending.value?.server)
        assertEquals(STATE, pending.value?.state)
        assertEquals(NOW, pending.value?.createdAtMillis)
        assertEquals(A, request.ticket.server)
    }

    @Test
    fun theChallengeIsDerivedFromTheStoredVerifier() = runBlocking {
        selected()
        launched()
        val verifier = pending.value!!.verifier
        assertEquals(43, verifier.length)
        assertEquals(listOf(s256Challenge(verifier)), auth.challenges)
    }

    @Test
    fun withoutTheS256AcknowledgmentOrAValidUrlNothingOpens() = runBlocking {
        selected()
        auth.loginReply = AuthResult.PkceUnsupported
        assertEquals(BeginResult.Failed(CallbackProblem.Unavailable), oidc.begin(A))
        assertNull(pending.value)
        for (url in listOf("par://auth/callback", "https://user@idp.example.test/", "https://idp.example.test/#f")) {
            auth.loginReply = AuthResult.Ok(LoginUrl(url, STATE))
            assertEquals(url, BeginResult.Failed(CallbackProblem.Failed), oidc.begin(A))
            assertNull(pending.value)
        }
    }

    @Test
    fun disabledMobileAuthIsExplained() = runBlocking {
        selected()
        auth.loginReply = AuthResult.Rejected(503)
        assertEquals(BeginResult.Failed(CallbackProblem.Unavailable), oidc.begin(A))
        auth.loginReply = AuthResult.Transport
        assertEquals(BeginResult.Failed(CallbackProblem.Failed), oidc.begin(A))
        assertNull(pending.value)
    }

    @Test
    fun noBrowserReportsAnErrorAndDropsThatAttempt() = runBlocking {
        selected()
        val request = launched()
        assertEquals(SignInCompletion.Ended(CallbackProblem.BrowserUnavailable), oidc.browserLaunchFailed(request))
        assertNull(pending.value)
        assertEquals(SignInCompletion.Ignored, oidc.completeSignIn(CODE_URI))
        assertTrue(auth.exchanges.isEmpty())
        // A later attempt's record is not the failed launch's to clear.
        launched()
        assertEquals(SignInCompletion.Ignored, oidc.browserLaunchFailed(request))
        assertNotNull(pending.value)
    }

    @Test
    fun aDuplicateTapSpendsOneNonce() = runBlocking {
        selected()
        val hold = Hold().also { auth.holdLoginUrl = it }
        val first = async { oidc.begin(A) }
        hold.entered.await()
        assertEquals(BeginResult.Ignored, oidc.begin(A))
        hold.release.complete(Unit)
        assertTrue(first.await() is BeginResult.Launch)
        assertEquals(1, auth.challenges.size)
    }

    // completeSignIn

    @Test
    fun exchangesWithTheStoredVerifierAndAdoptsTheIdentity() = runBlocking {
        selected()
        launched()
        val verifier = pending.value!!.verifier
        assertTrue(oidc.completeSignIn(CODE_URI) is SignInCompletion.Issued)
        assertEquals(listOf(Triple(A, "SYNTHETIC-code", verifier)), auth.exchanges)
        assertEquals(Session(A, ISSUED), manager.state.value.session)
        assertEquals(Session(A, ISSUED), sessions.value)
        assertEquals("cook", identity?.username)
        assertNull(pending.value)
    }

    @Test
    fun replacingARetainedPairSendsNoBearerAndThenRevokesTheOldPair() = runBlocking {
        selected(retained = RETAINED)
        launched()
        assertEquals(RETAINED, manager.state.value.session?.pair)
        oidc.completeSignIn(CODE_URI)
        // The exchange carries only server, code and verifier: no bearer to attach.
        assertEquals(1, auth.exchanges.size)
        assertEquals(listOf(A to RETAINED.refreshToken), auth.logouts)
        assertEquals(ISSUED, sessions.value?.pair)
    }

    @Test
    fun aRejectedCodeLeavesTheRetainedPair() = runBlocking {
        selected(retained = RETAINED)
        launched()
        auth.exchangeReply = AuthResult.Rejected(400)
        assertEquals(SignInCompletion.Ended(CallbackProblem.Incomplete), oidc.completeSignIn(CODE_URI))
        assertEquals(RETAINED, manager.state.value.session?.pair)
        assertEquals(RETAINED, sessions.value?.pair)
        assertTrue(auth.logouts.isEmpty())
    }

    @Test
    fun anExchange401NeverRefreshes() = runBlocking {
        selected(retained = RETAINED)
        launched()
        auth.exchangeReply = AuthResult.Rejected(401)
        assertEquals(SignInCompletion.Ended(CallbackProblem.Incomplete), oidc.completeSignIn(CODE_URI))
        assertEquals(0, auth.refreshes)
        assertEquals(RETAINED, sessions.value?.pair)
    }

    @Test
    fun aTimeoutIsNeverRetriedAndANewAttemptWorks() = runBlocking {
        selected()
        launched()
        auth.exchangeReply = AuthResult.Transport
        assertEquals(SignInCompletion.Ended(CallbackProblem.Failed), oidc.completeSignIn(CODE_URI))
        assertEquals(1, auth.exchanges.size)
        assertEquals(SignInCompletion.Ignored, oidc.completeSignIn(CODE_URI))
        auth.exchangeReply = AuthResult.Ok(ISSUED)
        launched()
        assertTrue(oidc.completeSignIn(CODE_URI) is SignInCompletion.Issued)
        assertEquals(2, auth.exchanges.size)
    }

    @Test
    fun aFailedExchangeANewerAttemptOvertookReportsNothing() = runBlocking {
        selected()
        launched()
        auth.exchangeReply = AuthResult.Rejected(400)
        val hold = Hold().also { auth.holdExchange = it }
        val completing = async(start = CoroutineStart.UNDISPATCHED) { oidc.completeSignIn(CODE_URI) }
        hold.entered.await()
        val newer = launched()
        hold.release.complete(Unit)

        assertEquals(SignInCompletion.Ignored, completing.await())
        assertTrue(manager.isCurrent(newer.ticket))
        assertNotNull(pending.value)
    }

    @Test
    fun aMatchingProviderErrorEndsTheAttempt() = runBlocking {
        selected()
        launched()
        val uri = "par://auth/callback?error=not_authorized&state=$STATE"
        assertEquals(SignInCompletion.Ended(CallbackProblem.NotAuthorized), oidc.completeSignIn(uri))
        assertNull(pending.value)
        assertTrue(auth.exchanges.isEmpty())
    }

    @Test
    fun foreignCallbacksLeaveTheLiveAttempt() = runBlocking {
        selected()
        launched()
        val foreign = listOf(
            "par://auth/callback?code=c&state=SYNTHETIC-other",
            "par://auth/callback?error=access_denied&state=SYNTHETIC-other",
            "par://auth/callback?code=c",
            "par://auth/callback?code=c&state=$STATE#x",
            "par://auth/callback#access_token=SYNTHETIC-access",
            "par://recipes/42",
            "https://auth/callback?code=c&state=$STATE",
        )
        for (uri in foreign) assertEquals(uri, SignInCompletion.Ignored, oidc.completeSignIn(uri))
        assertTrue(auth.exchanges.isEmpty())
        assertEquals(STATE, pending.value?.state)
        assertTrue(oidc.completeSignIn(CODE_URI) is SignInCompletion.Issued)
    }

    @Test
    fun neverRedeemsAtAnotherServer() = runBlocking {
        selected()
        launched()
        manager.selectServer(B)
        assertEquals(SignInCompletion.Ignored, oidc.completeSignIn(CODE_URI))
        assertTrue(auth.exchanges.isEmpty())
        assertNull(sessions.value)
    }

    @Test
    fun aMatchingCallbackWithoutACodeEndsTheAttempt() = runBlocking {
        selected()
        launched()
        assertEquals(
            SignInCompletion.Ended(CallbackProblem.Incomplete),
            oidc.completeSignIn("par://auth/callback?state=$STATE"),
        )
        assertNull(pending.value)
        assertTrue(auth.exchanges.isEmpty())
    }

    @Test
    fun anExchange503ExplainsDisabledMobileAuth() = runBlocking {
        selected()
        launched()
        auth.exchangeReply = AuthResult.Rejected(503)
        assertEquals(SignInCompletion.Ended(CallbackProblem.Unavailable), oidc.completeSignIn(CODE_URI))
    }

    @Test
    fun aSignOutDuringTheClaimWins() = runBlocking {
        selected(retained = RETAINED)
        launched()
        val hold = Hold().also { pending.holdNextTake = it }
        val completing = async { oidc.completeSignIn(CODE_URI) }
        hold.entered.await()
        val signingOut = async(start = CoroutineStart.UNDISPATCHED) { manager.signOut() }
        hold.release.complete(Unit)
        assertEquals(SignInCompletion.Ignored, completing.await())
        assertTrue(signingOut.await())
        assertTrue(auth.exchanges.isEmpty())
        assertNull(sessions.value)
        assertEquals(SignInCompletion.Ignored, oidc.completeSignIn(CODE_URI))
    }

    @Test
    fun anExpiredAttemptIsDropped() = runBlocking {
        selected()
        launched()
        now = NOW + 10 * 60 * 1000
        assertEquals(SignInCompletion.Ignored, oidc.completeSignIn(CODE_URI))
        assertNull(pending.value)
        assertTrue(auth.exchanges.isEmpty())
    }

    @Test
    fun aDoubleDeliveryExchangesOnce() = runBlocking {
        selected()
        val request = launched()
        val viaAuthTab = async { oidc.browserReturned(request, BrowserOutcome.Callback(CODE_URI)) }
        val viaRedirect = async { oidc.completeSignIn(CODE_URI) }
        val results = listOf(viaAuthTab.await(), viaRedirect.await())
        assertEquals(1, results.count { it is SignInCompletion.Issued })
        assertEquals(1, results.count { it == SignInCompletion.Ignored })
        assertEquals(1, auth.exchanges.size)
        // A fallback "cancel" after the callback was claimed changes nothing.
        assertEquals(SignInCompletion.Ignored, oidc.browserReturned(request, BrowserOutcome.Cancelled))
    }

    @Test
    fun aColdStartCallbackLoadsStorage() = runBlocking {
        selected()
        launched()
        // A new process: the record is only on disk.
        val restarted = SessionManager(sessions, pending, auth) { now }
        val coldOidc = OidcSignIn(restarted, auth, { ticket, pair -> restarted.install(ticket, pair) }, clock = { now })
        assertEquals(SignInCompletion.Ignored, coldOidc.completeSignIn(CODE_URI))
        restarted.load()
        restarted.selectServer(A)
        assertTrue(coldOidc.completeSignIn(CODE_URI) is SignInCompletion.Issued)
        assertEquals(ISSUED, restarted.state.value.session?.pair)
    }

    @Test
    fun aLatePairAfterSignOutIsRevokedNotStored() = runBlocking {
        selected()
        launched()
        val hold = Hold().also { auth.holdExchange = it }
        val completing = async { oidc.completeSignIn(CODE_URI) }
        hold.entered.await()
        manager.signOut()
        hold.release.complete(Unit)
        completing.await()
        assertEquals(listOf(A to ISSUED.refreshToken), auth.logouts)
        assertNull(sessions.value)
        assertNull(manager.state.value.session)
    }

    @Test
    fun aLatePairAfterAServerSwitchIsDropped() = runBlocking {
        selected()
        launched()
        val hold = Hold().also { auth.holdExchange = it }
        val completing = async { oidc.completeSignIn(CODE_URI) }
        hold.entered.await()
        manager.selectServer(B)
        hold.release.complete(Unit)
        completing.await()
        assertTrue(auth.logouts.isEmpty())
        assertNull(sessions.value)
    }

    @Test
    fun aFailedStaleMeCannotClearANewerAccount() = runBlocking {
        selected()
        launched()
        val hold = Hold().also { holdMe = it }
        meReply = AuthResult.Transport
        val completing = async { oidc.completeSignIn(CODE_URI) }
        hold.entered.await()
        manager.signOut(remote = false)
        manager.install(manager.beginSignIn(A), OTHER)
        hold.release.complete(Unit)
        completing.await()
        assertEquals(OTHER, manager.state.value.session?.pair)
        assertEquals(OTHER, sessions.value?.pair)
    }

    @Test
    fun aFreshPairMeWontVouchForIsDiscarded() = runBlocking {
        selected()
        launched()
        meReply = AuthResult.Rejected(401)
        assertTrue(oidc.completeSignIn(CODE_URI) is SignInCompletion.Issued)
        assertEquals(listOf(A to ISSUED.refreshToken), auth.logouts)
        assertNull(sessions.value)
        assertNull(identity)
    }

    // Browser lifecycle

    @Test
    fun aBrowserCancelKeepsTheAttemptForALateCallback() = runBlocking {
        selected()
        val request = launched()
        assertEquals(
            SignInCompletion.Ended(CallbackProblem.Cancelled),
            oidc.browserReturned(request, BrowserOutcome.Cancelled),
        )
        assertEquals(
            SignInCompletion.Ended(CallbackProblem.Failed),
            oidc.browserReturned(request, BrowserOutcome.Failed),
        )
        assertNotNull(pending.value)
        assertTrue(oidc.completeSignIn(CODE_URI) is SignInCompletion.Issued)
    }

    @Test
    fun anInAppCancelEndsTheAttempt() = runBlocking {
        selected()
        val request = launched()
        assertTrue(oidc.cancel(request))
        assertFalse(oidc.cancel(request))
        assertNull(pending.value)
        assertEquals(SignInCompletion.Ignored, oidc.completeSignIn(CODE_URI))
        assertEquals(SignInCompletion.Ignored, oidc.browserReturned(request, BrowserOutcome.Cancelled))
    }

    @Test
    fun aCancelInterruptedDuringTheClearStillEndsTheAttempt() = runBlocking {
        selected()
        val request = launched()
        val hold = Hold().also { pending.holdNextClear = it }
        val cancelling = launch(start = CoroutineStart.UNDISPATCHED) { runCatching { oidc.cancel(request) } }
        hold.entered.await()
        cancelling.cancel()
        hold.release.complete(Unit)
        cancelling.join()

        assertNull(pending.value)
        assertEquals(SignInCompletion.Ignored, oidc.completeSignIn(CODE_URI))
        assertTrue(auth.exchanges.isEmpty())
    }

    @Test
    fun anAuthTabResultForAnotherStateEndsOnlyTheWait() = runBlocking {
        selected()
        val request = launched()
        val foreign = BrowserOutcome.Callback("par://auth/callback?code=c&state=SYNTHETIC-other")
        assertEquals(SignInCompletion.Ended(CallbackProblem.Incomplete), oidc.browserReturned(request, foreign))
        assertEquals(STATE, pending.value?.state)
    }
}
