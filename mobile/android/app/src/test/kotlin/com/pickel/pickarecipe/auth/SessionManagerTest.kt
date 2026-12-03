package com.pickel.pickarecipe.auth

import java.io.IOException
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.CoroutineStart
import kotlinx.coroutines.async
import kotlinx.coroutines.currentCoroutineContext
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.yield
import okhttp3.OkHttpClient
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertThrows
import org.junit.Assert.assertTrue
import org.junit.Test

private const val A = "https://a.example.test/recipes"
private const val B = "https://b.example.test"
private const val NOW = 1_796_212_800_000L
private const val ACCOUNT = "SYNTHETIC-account"
private val FIRST = TokenPair("SYNTHETIC-a1", "SYNTHETIC-r1", ACCOUNT)
private val SECOND = TokenPair("SYNTHETIC-a2", "SYNTHETIC-r2", ACCOUNT)

/** Records logouts; [onLogout] runs inside each, before it answers. Like AuthApi, a cancelled caller sends nothing. */
private class FakeTransport : AuthTransport {
    val logouts = mutableListOf<Pair<String, String>>()
    var onLogout: suspend () -> AuthResult<Unit> = { AuthResult.Ok(Unit) }

    override suspend fun logout(server: String, refreshToken: String): AuthResult<Unit> {
        if (!currentCoroutineContext().isActive) return AuthResult.Transport
        logouts += server to refreshToken
        return onLogout()
    }

    override suspend fun login(server: String, username: String, password: String) = error("unused")
    override suspend fun loginUrl(server: String, challenge: String) = error("unused")
    override suspend fun exchange(server: String, code: String, verifier: String) = error("unused")
    override fun refresh(server: String, refreshToken: String) = error("unused")
    override suspend fun providerName(server: String) = error("unused")
    override suspend fun me(server: String, client: OkHttpClient) = error("unused")
}

class SessionManagerTest {
    private val sessions = MemorySessions()
    private val pending = MemoryPending()
    private val transport = FakeTransport()
    private val manager = SessionManager(sessions, pending, transport) { NOW }

    private suspend fun signIn(pair: TokenPair = FIRST, server: String = A): SessionSnapshot {
        manager.selectServer(server)
        val result = manager.install(manager.beginSignIn(server), pair)
        return (result as InstallResult.Installed).snapshot
    }

    private fun attempt(state: String = "SYNTHETIC-state", server: String = A) =
        PendingSignIn(server, state, "SYNTHETIC-verifier", NOW)

    @Test
    fun aSessionGetsItsAccountsProfileAndARotationKeepsIt() = runBlocking {
        val profiles = MemoryProfiles()
        val local = SessionManager(sessions, pending, transport, profiles = profiles) { NOW }
        local.selectServer(A)
        val installed = (local.install(local.beginSignIn(A), TokenPair("SYNTHETIC-a", "SYNTHETIC-r")) as InstallResult.Installed).snapshot
        assertEquals("p_0", sessions.value?.profile)
        local.replace(installed, TokenPair("SYNTHETIC-a2", "SYNTHETIC-r2", ACCOUNT))
        assertEquals(Session(A, TokenPair("SYNTHETIC-a2", "SYNTHETIC-r2"), "p_0"), sessions.value)
        // The account's profile, and a rotation never drops the id.
        local.install(local.beginSignIn(A), FIRST)
        local.replace(local.state.value, TokenPair("SYNTHETIC-a3", "SYNTHETIC-r3"))
        assertEquals(Session(A, TokenPair("SYNTHETIC-a3", "SYNTHETIC-r3", ACCOUNT), "p_1"), sessions.value)
    }

    @Test
    fun aSessionStoredBeforeProfilesGetsOneOnLoad() = runBlocking {
        sessions.value = Session(A, TokenPair("SYNTHETIC-a", "SYNTHETIC-r", ACCOUNT))
        val local = SessionManager(sessions, pending, transport, profiles = MemoryProfiles()) { NOW }
        assertEquals("p_0", local.load().session?.profile)
        assertEquals("p_0", sessions.value?.profile)
    }

    @Test
    fun anExpiryKeepsTheProfileButASignOutRetiresItBeforeTheNextSignIn() = runBlocking {
        val profiles = MemoryProfiles()
        val live = SessionManager(sessions, pending, transport, MemorySignOutNote(), profiles) { NOW }
        live.selectServer(A)
        live.install(live.beginSignIn(A), FIRST)
        // A refused refresh: the account gets its profile back.
        assertTrue(live.clearIf(live.state.value))
        live.install(live.beginSignIn(A), SECOND)
        assertEquals("p_0", sessions.value?.profile)
        assertEquals(emptySet<String>(), profiles.retired)
        // Signed out and straight back in, in the same process: a profile never used before.
        live.signOut()
        assertEquals(setOf("p_0"), profiles.storedRetired)
        live.install(live.beginSignIn(A), FIRST)
        assertEquals("p_1", sessions.value?.profile)
    }

    @Test
    fun aNotedSignOutIsFinishedByTheNextProcessBeforeAnythingIsRestored() = runBlocking {
        val note = MemorySignOutNote()
        val before = SessionManager(sessions, pending, transport, note, MemoryProfiles()) { NOW }
        before.selectServer(A)
        before.install(before.beginSignIn(A), FIRST)
        before.noteSignOut("p_0")
        // This process still holds the session: its sign-out, not a load, finishes it.
        assertEquals(FIRST, before.load().session?.pair)
        assertEquals(setOf("p_0"), note.value)

        val profiles = MemoryProfiles()
        val after = SessionManager(sessions, pending, transport, note, profiles) { NOW }
        assertNull(after.load().session)
        assertNull(sessions.value)
        assertEquals(setOf("p_0"), profiles.storedRetired)
        assertEquals(emptySet<String>(), note.value)
        assertEquals(emptyList<Pair<String, String>>(), transport.logouts)
    }

    @Test
    fun aNoteKeepsItsProfileUntilTheRetirementIsStoredEvenIfTheProcessDiesBetween() = runBlocking {
        val note = MemorySignOutNote()
        val first = MemoryProfiles().apply { storeFails = true }
        val live = SessionManager(sessions, pending, transport, note, first) { NOW }
        live.selectServer(A)
        live.install(live.beginSignIn(A), FIRST)
        live.signOut()
        // The session is gone, but its retirement isn't stored: the note still names the profile.
        assertNull(sessions.value)
        assertEquals(setOf("p_0"), note.value)

        // A process that died before the ledger write: the next one still retires it.
        val failing = MemoryProfiles().apply { storeFails = true }
        SessionManager(sessions, pending, transport, note, failing) { NOW }.load()
        assertEquals(setOf("p_0"), note.value)
        val next = MemoryProfiles()
        SessionManager(sessions, pending, transport, note, next) { NOW }.load()
        assertEquals(setOf("p_0"), next.storedRetired)
        assertEquals(emptySet<String>(), note.value)
    }

    @Test
    fun aNoteNeverClearsANewerSessionAndAnExpiryNotesNothing() = runBlocking {
        val note = MemorySignOutNote(setOf("p_old"))
        val profiles = MemoryProfiles()
        val live = SessionManager(sessions, pending, transport, note, profiles) { NOW }
        live.selectServer(A)
        live.install(live.beginSignIn(A), FIRST)
        assertTrue(live.clearIf(live.state.value))
        assertEquals(setOf("p_old"), note.value)
        live.install(live.beginSignIn(A), SECOND)
        val restored = SessionManager(sessions, pending, transport, note, MemoryProfiles()) { NOW }.load()
        assertEquals(SECOND, restored.session?.pair)
        assertEquals(emptySet<String>(), note.value)
    }

    @Test
    fun conditionalWritesTouchOnlyTheSnapshotTheyExpect() = runBlocking {
        val first = signIn(FIRST)
        manager.signOut(remote = false)
        assertNull(manager.replace(first, SECOND))
        assertNull(sessions.value)

        val second = signIn(SECOND)
        assertFalse(manager.clearIf(first))
        assertEquals(SECOND, sessions.value?.pair)
        val rotated = manager.replace(second, FIRST)!!
        assertEquals(FIRST, sessions.value?.pair)
        assertFalse(manager.clearIf(second))
        assertTrue(manager.clearIf(rotated))
        assertNull(sessions.value)
    }

    @Test
    fun theGenerationChangesWithSignInAndSignOutNotARotation() = runBlocking {
        manager.selectServer(A)
        val empty = manager.state.value.generation
        val signedIn = signIn(FIRST)
        assertNotEquals(empty, signedIn.generation)
        val rotated = manager.replace(signedIn, SECOND)!!
        assertEquals(signedIn.generation, rotated.generation)
        assertFalse(manager.clearIf(signedIn))
        assertEquals(signedIn.generation, manager.state.value.generation)
        assertTrue(manager.clearIf(rotated))
        val cleared = manager.state.value.generation
        assertNotEquals(signedIn.generation, cleared)
        manager.signOut(remote = false)
        assertNotEquals(cleared, manager.state.value.generation)
    }

    @Test
    fun signOutEndsTheSessionOnItsServerBeforeClearing() = runBlocking {
        signIn(FIRST)
        var storedDuringLogout: Session? = null
        transport.onLogout = { storedDuringLogout = sessions.value; AuthResult.Ok(Unit) }
        val events = async(start = CoroutineStart.UNDISPATCHED) { manager.signedOut.first() }
        assertTrue(manager.signOut())
        assertEquals(listOf(A to FIRST.refreshToken), transport.logouts)
        assertEquals(FIRST, storedDuringLogout?.pair)
        assertNull(sessions.value)
        assertNull(manager.state.value.session)
        assertEquals(SignedOut.Reason.User, events.await().reason)
    }

    @Test
    fun signOutEndsTheBrowserAttemptAndRefusesItsCallback() = runBlocking {
        signIn(FIRST)
        assertTrue(manager.savePendingIfCurrent(manager.beginSignIn(A), attempt()))
        val inLogout = CompletableDeferred<Unit>()
        val release = CompletableDeferred<Unit>()
        transport.onLogout = { inLogout.complete(Unit); release.await(); AuthResult.Ok(Unit) }
        val signingOut = async { manager.signOut() }
        inLogout.await()
        assertNull(manager.claimCallback(A, "SYNTHETIC-state"))
        release.complete(Unit)
        assertTrue(signingOut.await())
        assertNull(pending.value)
        assertNull(manager.claimCallback(A, "SYNTHETIC-state"))
    }

    @Test
    fun aSignOutWhileACallbackTakesItsRecordWins() = runBlocking {
        manager.selectServer(A)
        assertTrue(manager.savePendingIfCurrent(manager.beginSignIn(A), attempt()))
        val hold = Hold().also { pending.holdNextTake = it }
        val claiming = async(start = CoroutineStart.UNDISPATCHED) { manager.claimCallback(A, "SYNTHETIC-state") }
        hold.entered.await()
        val signingOut = async(start = CoroutineStart.UNDISPATCHED) { manager.signOut(remote = false) }
        hold.release.complete(Unit)
        assertNull(claiming.await())
        assertTrue(signingOut.await())
        assertNull(pending.value)
        assertNull(sessions.value)
    }

    @Test
    fun aSignInWhoseClearFailsDuringASignOutLeavesNoClaimableRecord() = runBlocking {
        signIn(FIRST)
        assertTrue(manager.savePendingIfCurrent(manager.beginSignIn(A), attempt()))
        val hold = Hold()
        transport.onLogout = { hold.pass(); AuthResult.Ok(Unit) }
        val signingOut = async(start = CoroutineStart.UNDISPATCHED) { manager.signOut() }
        hold.entered.await()
        pending.failClears = true
        assertThrows(IOException::class.java) { runBlocking { manager.beginSignIn(A) } }
        pending.failClears = false
        hold.release.complete(Unit)
        assertTrue(signingOut.await())
        assertNull(pending.value)
        assertNull(manager.claimCallback(A, "SYNTHETIC-state"))
    }

    @Test
    fun aFailedAttemptClearStillClearsTheSessionAndKeepsTheAttemptUnclaimable() = runBlocking {
        signIn(FIRST)
        assertTrue(manager.savePendingIfCurrent(manager.beginSignIn(A), attempt()))
        pending.failClears = true
        assertThrows(IOException::class.java) { runBlocking { manager.signOut(remote = false) } }
        assertNull(sessions.value)
        assertNull(manager.claimCallback(A, "SYNTHETIC-state"))
        assertEquals(attempt(), pending.value)
        pending.failClears = false
        assertNull(manager.load().session)
        assertNull(pending.value)
        val nextLaunch = SessionManager(sessions, MemoryPending(), transport).apply { selectServer(A) }
        assertNull(nextLaunch.load().session)
    }

    /** A new process over the same disk: [pending] clears again, and the attempt's callback arrives. */
    private suspend fun nextProcessClaims(note: MemorySignOutNote): ClaimedCallback? {
        pending.failClears = false
        val next = SessionManager(sessions, pending, transport, note, MemoryProfiles()) { NOW }
        next.selectServer(A)
        next.load()
        return next.claimCallback(A, "SYNTHETIC-state")
    }

    @Test
    fun aSignOutsFailedAttemptClearStaysFencedAfterProcessDeath() = runBlocking {
        val note = MemorySignOutNote()
        val live = SessionManager(sessions, pending, transport, note, MemoryProfiles()) { NOW }
        live.selectServer(A)
        live.install(live.beginSignIn(A), FIRST)
        assertTrue(live.savePendingIfCurrent(live.beginSignIn(A), attempt()))
        pending.failClears = true
        assertThrows(IOException::class.java) { runBlocking { live.signOut(remote = false) } }
        assertNull(sessions.value)
        assertTrue(note.fenced)
        // The process dies here, before any retry.
        assertNull(nextProcessClaims(note))
        assertNull(pending.value)
        assertFalse(note.fenced)
    }

    @Test
    fun aSignOutWithNoSessionKeepsItsFailedAttemptClearFencedAfterProcessDeath() = runBlocking {
        val note = MemorySignOutNote()
        val live = SessionManager(sessions, pending, transport, note) { NOW }
        live.selectServer(A)
        assertTrue(live.savePendingIfCurrent(live.beginSignIn(A), attempt()))
        pending.failClears = true
        assertThrows(IOException::class.java) { runBlocking { live.signOut() } }
        assertTrue(note.fenced)
        assertNull(nextProcessClaims(note))
    }

    @Test
    fun anAbandonWhoseClearFailsStaysFencedAfterProcessDeath() = runBlocking {
        val note = MemorySignOutNote()
        val live = SessionManager(sessions, pending, transport, note) { NOW }
        live.selectServer(A)
        val ticket = live.beginSignIn(A)
        assertTrue(live.savePendingIfCurrent(ticket, attempt()))
        pending.failClears = true
        assertThrows(IOException::class.java) { runBlocking { live.abandonSignIn(ticket) } }
        assertTrue(note.fenced)
        assertNull(nextProcessClaims(note))

        note.fenced = false
        assertTrue(live.savePendingIfCurrent(live.beginSignIn(A), attempt()))
        live.abandonAttempts()
        pending.failClears = true
        assertThrows(IOException::class.java) { runBlocking { live.clearAbandoned() } }
        assertTrue(note.fenced)
        assertNull(nextProcessClaims(note))
    }

    @Test
    fun anAbandonIsFencedOnDiskBeforeItsClearRuns() = runBlocking {
        val note = MemorySignOutNote()
        val live = SessionManager(sessions, pending, transport, note, MemoryProfiles()) { NOW }
        live.selectServer(A)
        assertTrue(live.savePendingIfCurrent(live.beginSignIn(A), attempt()))
        live.abandonAttempts()
        live.storeAbandoned()
        assertTrue(note.fenced)
        assertNotNull(pending.value)
        // The process dies here, before any clear: the next one clears the record instead of claiming it.
        assertNull(nextProcessClaims(note))
        assertNull(pending.value)
        assertFalse(note.fenced)
    }

    @Test
    fun anAbandonsStoredFenceGoesWithASuccessfulClear() = runBlocking {
        val note = MemorySignOutNote()
        val live = SessionManager(sessions, pending, transport, note, MemoryProfiles()) { NOW }
        live.selectServer(A)
        assertTrue(live.savePendingIfCurrent(live.beginSignIn(A), attempt()))
        live.abandonAttempts()
        live.storeAbandoned()
        live.clearAbandoned()
        assertNull(pending.value)
        assertFalse(note.fenced)

        // A clear that ran first leaves nothing to store.
        assertTrue(live.savePendingIfCurrent(live.beginSignIn(A), attempt()))
        live.abandonAttempts()
        live.clearAbandoned()
        live.storeAbandoned()
        assertFalse(note.fenced)
        assertTrue(live.savePendingIfCurrent(live.beginSignIn(A), attempt()))
        assertNotNull(nextProcessClaims(note))
    }

    @Test
    fun anAbandonWhoseFenceCantBeStoredStaysFencedInMemory() = runBlocking {
        val note = MemorySignOutNote().apply { failFenceWrites = true }
        val live = SessionManager(sessions, pending, transport, note, MemoryProfiles()) { NOW }
        live.selectServer(A)
        assertTrue(live.savePendingIfCurrent(live.beginSignIn(A), attempt()))
        live.abandonAttempts()
        live.storeAbandoned()
        assertFalse(note.fenced)
        assertEquals(false, live.attemptMatches("SYNTHETIC-state"))
        assertNull(live.claimCallback(A, "SYNTHETIC-state"))
        assertNotNull(pending.value)
        live.clearAbandoned()
        assertNull(pending.value)
    }

    @Test
    fun aStoredFenceStaysUntilAClearSucceedsAndThenSparesTheNextSignIn() = runBlocking {
        val note = MemorySignOutNote()
        val live = SessionManager(sessions, pending, transport, note) { NOW }
        live.selectServer(A)
        assertTrue(live.savePendingIfCurrent(live.beginSignIn(A), attempt()))
        pending.failClears = true
        assertThrows(IOException::class.java) { runBlocking { live.signOut() } }
        val next = SessionManager(sessions, pending, transport, note) { NOW }.apply { selectServer(A) }
        // The next process can't clear it either: it reports the failure and the fence stays.
        assertThrows(IOException::class.java) { runBlocking { next.load() } }
        assertTrue(note.fenced)
        assertNull(next.claimCallback(A, "SYNTHETIC-state"))
        pending.failClears = false
        next.load()
        assertFalse(note.fenced)
        assertNull(pending.value)
        assertTrue(next.savePendingIfCurrent(next.beginSignIn(A), attempt()))
        assertTrue(nextProcessClaims(note) != null)
    }

    @Test
    fun aFenceThatCantBeStoredStillReportsTheClearAndFencesInMemory() = runBlocking {
        val note = MemorySignOutNote().apply { failFenceWrites = true }
        val live = SessionManager(sessions, pending, transport, note) { NOW }
        live.selectServer(A)
        assertTrue(live.savePendingIfCurrent(live.beginSignIn(A), attempt()))
        pending.failClears = true
        val failure = runCatching { live.signOut() }.exceptionOrNull()
        assertEquals("disk full", (failure as IOException).message)
        assertFalse(note.fenced)
        assertNull(live.claimCallback(A, "SYNTHETIC-state"))
    }

    @Test
    fun aFailedRemoteLogoutStillClearsTheDevice() = runBlocking {
        signIn(FIRST)
        transport.onLogout = { AuthResult.Transport }
        assertTrue(manager.signOut())
        assertNull(sessions.value)
    }

    @Test
    fun aDiskFailureOnSignOutIsReportedAndTheNextLoadFinishesIt() = runBlocking {
        signIn(FIRST)
        sessions.failClears = true
        assertThrows(IOException::class.java) { runBlocking { manager.signOut(remote = false) } }
        assertNull(manager.state.value.session)
        assertEquals(FIRST, sessions.value?.pair)
        sessions.failClears = false
        assertTrue(manager.savePendingIfCurrent(manager.beginSignIn(A), attempt()))
        assertNull(manager.load().session)
        assertNull(sessions.value)
        assertEquals(attempt(), pending.value)
    }

    @Test
    fun signOutSignalsOncePerSessionAndNotWithoutOne() = runBlocking {
        signIn(FIRST)
        val events = mutableListOf<SignedOut>()
        val collecting = launch(start = CoroutineStart.UNDISPATCHED) { manager.signedOut.collect { events += it } }
        val hold = Hold()
        transport.onLogout = { hold.pass(); AuthResult.Ok(Unit) }
        val first = async(start = CoroutineStart.UNDISPATCHED) { manager.signOut() }
        hold.entered.await()
        assertTrue(manager.signOut())
        hold.release.complete(Unit)
        assertTrue(first.await())
        assertTrue(manager.signOut())
        yield()
        collecting.cancel()
        assertEquals(listOf(SignedOut.Reason.User), events.map { it.reason })
    }

    @Test
    fun aCancelledSignOutStillClearsTheDevice() = runBlocking {
        signIn(FIRST)
        val hold = Hold()
        transport.onLogout = { hold.pass(); AuthResult.Ok(Unit) }
        val signingOut = launch(start = CoroutineStart.UNDISPATCHED) { manager.signOut() }
        hold.entered.await()
        signingOut.cancel()
        hold.release.complete(Unit)
        signingOut.join()
        assertNull(sessions.value)
        val nextLaunch = SessionManager(sessions, MemoryPending(), transport).apply { selectServer(A) }
        assertNull(nextLaunch.load().session)
    }

    /** Replaces a retained FIRST with SECOND, and cancels the caller while FIRST's family is being ended. */
    private suspend fun CoroutineScope.cancelReplacementDuringTheRetainedLogout() {
        sessions.value = Session(A, FIRST)
        manager.selectServer(A)
        manager.load()
        val hold = Hold()
        transport.onLogout = { hold.pass(); AuthResult.Ok(Unit) }
        val installing = launch(start = CoroutineStart.UNDISPATCHED) {
            runCatching { manager.install(manager.beginSignIn(A), SECOND) }
        }
        hold.entered.await()
        installing.cancel()
        hold.release.complete(Unit)
        installing.join()
    }

    @Test
    fun aCancelledInstallStillStoresThePair() = runBlocking {
        cancelReplacementDuringTheRetainedLogout()
        assertEquals(Session(A, SECOND), sessions.value)
        assertEquals(SECOND, manager.state.value.session?.pair)
    }

    @Test
    fun aCancelledInstallWhoseWriteFailsStillRevokesThePair() = runBlocking {
        sessions.failWrites = true
        cancelReplacementDuringTheRetainedLogout()
        assertEquals(listOf(A to FIRST.refreshToken, A to SECOND.refreshToken), transport.logouts)
        assertEquals(Session(A, FIRST), sessions.value)
    }

    @Test
    fun aSignOutDuringARotationsWriteKeepsTheSessionEnded() = runBlocking {
        val signedIn = signIn(FIRST)
        val hold = Hold().also { sessions.holdNextWrite = it }
        val replacing = async(start = CoroutineStart.UNDISPATCHED) { manager.replace(signedIn, SECOND) }
        hold.entered.await()
        val signingOut = async(start = CoroutineStart.UNDISPATCHED) { manager.signOut(remote = false) }
        hold.release.complete(Unit)
        assertNull(replacing.await())
        assertTrue(signingOut.await())
        assertNull(manager.state.value.session)
        assertNull(sessions.value)
    }

    @Test
    fun aSignOutsLateClearLeavesTheNextAccountOnDisk() = runBlocking {
        signIn(FIRST)
        val hold = Hold()
        transport.onLogout = { hold.pass(); AuthResult.Ok(Unit) }
        val signingOut = async(start = CoroutineStart.UNDISPATCHED) { manager.signOut() }
        hold.entered.await()
        val next = manager.install(manager.beginSignIn(A), SECOND) as InstallResult.Installed
        hold.release.complete(Unit)
        assertTrue(signingOut.await())
        assertEquals(Session(A, SECOND), sessions.value)
        assertEquals(next.snapshot, manager.state.value)
    }

    @Test
    fun aSignOutDuringAnInstallsWriteSupersedesIt() = runBlocking {
        manager.selectServer(A)
        val ticket = manager.beginSignIn(A)
        val hold = Hold().also { sessions.holdNextWrite = it }
        val installing = async(start = CoroutineStart.UNDISPATCHED) { manager.install(ticket, FIRST) }
        hold.entered.await()
        val signingOut = async(start = CoroutineStart.UNDISPATCHED) { manager.signOut(remote = false) }
        hold.release.complete(Unit)
        assertEquals(InstallResult.Superseded, installing.await())
        assertTrue(signingOut.await())
        assertEquals(listOf(A to FIRST.refreshToken), transport.logouts)
        assertNull(sessions.value)
        assertNull(manager.state.value.session)
    }

    @Test
    fun signOutForAnOldGenerationDoesNothing() = runBlocking {
        val old = signIn(FIRST)
        val current = signIn(SECOND)
        assertFalse(manager.signOut(expected = old.generation))
        assertEquals(current, manager.state.value)
        assertTrue(transport.logouts.none { it.second == SECOND.refreshToken })
    }

    @Test
    fun loadResetsBothRecordsAfterARecoveryAndDropsAnExpiredAttempt() = runBlocking {
        sessions.value = Session(A, FIRST)
        assertEquals(Session(A, FIRST), manager.load().session)
        val before = manager.state.value.generation
        sessions.nextRead = StoreRead.Recovered
        pending.value = attempt()
        val recovered = manager.load()
        assertNull(recovered.session)
        assertNotEquals(before, recovered.generation)
        assertNull(sessions.value)
        assertNull(pending.value)

        pending.value = attempt().copy(createdAtMillis = NOW - PENDING_LIFETIME_MILLIS)
        manager.load()
        assertNull(pending.value)
        pending.value = attempt()
        manager.load()
        assertEquals(attempt(), pending.value)
    }

    @Test
    fun aRecoveredAttemptRecordPublishesNoSession() = runBlocking {
        sessions.value = Session(A, FIRST)
        pending.nextRead = StoreRead.Recovered
        assertNull(manager.load().session)
        assertNull(sessions.value)
    }

    @Test
    fun aRecoveryReportedTwiceIsSpentByOneLoadAndSparesTheNextSignIn() = runBlocking {
        // readAttempt notes a reset browser record; the load that follows also finds a reset session record.
        pending.nextRead = StoreRead.Recovered
        manager.readAttempt()
        sessions.nextRead = StoreRead.Recovered
        assertNull(manager.load().session)

        val signedIn = signIn(SECOND)
        assertEquals(signedIn, manager.load())
        assertEquals(Session(A, SECOND), sessions.value)
    }

    @Test
    fun aRecoveryWhoseSessionClearFailsIsFinishedByTheNextLoad() = runBlocking {
        sessions.value = Session(A, FIRST)
        pending.nextRead = StoreRead.Recovered
        sessions.failClears = true
        assertThrows(IOException::class.java) { runBlocking { manager.load() } }
        sessions.failClears = false
        assertNull(manager.load().session)
        assertNull(sessions.value)
    }

    @Test
    fun anExpiryDuringALoadKeepsTheSessionEnded() = runBlocking {
        val signedIn = signIn(FIRST)
        val hold = Hold().also { pending.holdNextRead = it }
        val loading = async(start = CoroutineStart.UNDISPATCHED) { manager.load() }
        hold.entered.await()
        val clearing = async(start = CoroutineStart.UNDISPATCHED) { manager.clearIf(signedIn) }
        hold.release.complete(Unit)
        assertNull(loading.await().session)
        assertTrue(clearing.await())
        assertNull(manager.state.value.session)
        assertNull(sessions.value)
    }

    @Test
    fun beginSignInKeepsTheRetainedPairAndEndsThePreviousAttempt() = runBlocking {
        sessions.value = Session(A, FIRST)
        manager.selectServer(A)
        val loaded = manager.load()
        val first = manager.beginSignIn(A)
        assertTrue(manager.savePendingIfCurrent(first, attempt()))
        val second = manager.beginSignIn(A)
        assertNull(pending.value)
        assertFalse(manager.savePendingIfCurrent(first, attempt()))
        assertEquals(loaded, manager.state.value)
        assertEquals(loaded.generation, second.generation)
    }

    @Test
    fun aBeginCancelledDuringItsClearStillEndsThePreviousAttempt() = runBlocking {
        manager.selectServer(A)
        assertTrue(manager.savePendingIfCurrent(manager.beginSignIn(A), attempt()))
        val hold = Hold().also { pending.holdNextClear = it }
        val beginning = launch(start = CoroutineStart.UNDISPATCHED) { manager.beginSignIn(A) }
        hold.entered.await()
        beginning.cancel()
        hold.release.complete(Unit)
        beginning.join()
        assertNull(pending.value)
        assertNull(manager.claimCallback(A, "SYNTHETIC-state"))
    }

    @Test
    fun abandoningFencesEveryTicketButLetsACommitFinish() = runBlocking {
        manager.selectServer(A)
        val stale = manager.beginSignIn(A)
        assertTrue(manager.savePendingIfCurrent(stale, attempt()))
        manager.abandonAttempts()
        assertEquals(false, manager.attemptMatches("SYNTHETIC-state"))
        assertNull(manager.claimCallback(A, "SYNTHETIC-state"))
        assertEquals(InstallResult.Superseded, manager.install(stale, FIRST))
        manager.clearAbandoned()
        assertNull(pending.value)

        val write = Hold().also { sessions.holdNextWrite = it }
        val installing = async(start = CoroutineStart.UNDISPATCHED) { manager.install(manager.beginSignIn(A), SECOND) }
        write.entered.await()
        manager.abandonAttempts()
        write.release.complete(Unit)
        assertTrue(installing.await() is InstallResult.Installed)
        assertEquals(Session(A, SECOND), sessions.value)
    }

    @Test
    fun selectingAnotherServerInvalidatesTicketsAndItsAttempt() = runBlocking {
        manager.selectServer(A)
        val ticket = manager.beginSignIn(A)
        manager.selectServer(A)
        assertTrue(manager.savePendingIfCurrent(ticket, attempt()))
        manager.selectServer(B)
        assertNull(pending.value)
        assertFalse(manager.savePendingIfCurrent(ticket, attempt()))
        assertEquals(InstallResult.Superseded, manager.install(ticket, FIRST))
    }

    @Test
    fun aColdStartClaimsOnlyTheSelectedServersMatchingAttempt() = runBlocking {
        pending.value = attempt()
        manager.selectServer(A)
        manager.load()
        assertNull(manager.claimCallback(B, "SYNTHETIC-state"))
        assertNull(manager.claimCallback(A, "other-state"))
        assertEquals(attempt(), pending.value)
        val claimed = manager.claimCallback(A, "SYNTHETIC-state")!!
        assertEquals(attempt(), claimed.pending)
        assertNull(pending.value)
        assertTrue(manager.install(claimed.ticket, FIRST) is InstallResult.Installed)
        assertNull(manager.claimCallback(A, "SYNTHETIC-state"))
    }

    @Test
    fun replacingARetainedPairEndsItsFamilyFirst() = runBlocking {
        sessions.value = Session(B, FIRST)
        manager.selectServer(A)
        val retained = manager.load()
        var storedDuringLogout: Session? = null
        transport.onLogout = { storedDuringLogout = sessions.value; AuthResult.Ok(Unit) }
        val installed = manager.install(manager.beginSignIn(A), SECOND) as InstallResult.Installed
        assertEquals(listOf(B to FIRST.refreshToken), transport.logouts)
        assertEquals(Session(B, FIRST), storedDuringLogout)
        assertEquals(Session(A, SECOND), sessions.value)
        assertEquals(retained.generation + 1, installed.snapshot.generation)
    }

    @Test
    fun aLatePairAfterSignOutIsRevokedAndNotStored() = runBlocking {
        manager.selectServer(A)
        val ticket = manager.beginSignIn(A)
        manager.signOut(remote = false)
        assertEquals(InstallResult.Superseded, manager.install(ticket, FIRST))
        assertEquals(listOf(A to FIRST.refreshToken), transport.logouts)
        assertNull(sessions.value)
    }

    @Test
    fun aLatePairAfterAServerSwitchIsDroppedUnsent() = runBlocking {
        manager.selectServer(A)
        val ticket = manager.beginSignIn(A)
        manager.selectServer(B)
        assertEquals(InstallResult.Superseded, manager.install(ticket, FIRST))
        assertEquals(emptyList<Pair<String, String>>(), transport.logouts)
        assertNull(sessions.value)
    }

    @Test
    fun aFailedInstallWriteRevokesTheNewPairAndPublishesNothing() = runBlocking {
        manager.selectServer(A)
        val before = manager.state.value
        sessions.failWrites = true
        assertThrows(IOException::class.java) { runBlocking { manager.install(manager.beginSignIn(A), FIRST) } }
        assertEquals(listOf(A to FIRST.refreshToken), transport.logouts)
        assertEquals(before, manager.state.value)
    }
}
