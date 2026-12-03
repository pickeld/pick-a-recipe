package com.pickel.pickarecipe.auth

import java.io.IOException
import java.util.concurrent.locks.ReentrantLock
import kotlin.concurrent.withLock
import kotlinx.coroutines.NonCancellable
import kotlinx.coroutines.flow.MutableSharedFlow
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.SharedFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asSharedFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withContext

/**
 * The selected server, its signed-in session and the generation, which
 * changes on every sign-in and sign-out but not on a rotation.
 */
data class SessionSnapshot(val server: String?, val session: Session?, val generation: Long)

/** One sign-in attempt. Stale once another starts, the server changes, or a sign-out or install happens. */
class AuthTicket internal constructor(val server: String, val generation: Long, internal val attempt: Long)

data class SignedOut(val reason: Reason, val generation: Long) {
    enum class Reason { User, Expired }
}

sealed interface InstallResult {
    data class Installed(val snapshot: SessionSnapshot) : InstallResult

    /** The attempt was overtaken; the pair was revoked on the same server, or dropped after a switch. */
    data object Superseded : InstallResult
}

data class ClaimedCallback(val pending: PendingSignIn, val ticket: AuthTicket)

/**
 * The only writer of the stored session, shared by everything in the process.
 *
 * Two locks: [lock] guards the in-memory snapshot and attempt and is never
 * held across I/O, so a sign-out can fence a request immediately; [mutation]
 * serializes the disk writes, each of which rechecks the snapshot it expects.
 * A pair is published only after it is on disk.
 *
 * Every sign-out retires its session's WebView profile in [profiles] at once
 * and notes it in [signOutNote]; the note goes only once the stored session
 * is cleared and the retirement is stored, so a process that dies
 * mid-sign-out restores nothing and its successor finishes the retirement.
 * An expiry retires nothing: the account keeps its profile.
 *
 * A fenced browser attempt whose clear fails is fenced on disk too, through
 * [SignOutNote.setPendingFenced], so a process that dies before a retry
 * succeeds can't let its successor accept that attempt's callback. An
 * abandon ([abandonAttempts]) stores its fence before its clear, through
 * [storeAbandoned].
 */
class SessionManager(
    private val sessions: SessionPersistence,
    private val pending: PendingPersistence,
    private val transport: AuthTransport,
    private val signOutNote: SignOutNote = SignOutNote.None,
    private val profiles: SessionProfiles = SessionProfiles.None,
    private val clock: () -> Long = System::currentTimeMillis,
) {
    private val lock = ReentrantLock()
    private val mutation = Mutex()
    private val mutableState = MutableStateFlow(SessionSnapshot(null, null, 0))
    private val mutableSignedOut = MutableSharedFlow<SignedOut>(extraBufferCapacity = 16)
    private var attempt = 0L
    private var closing = 0

    /** True when the disk may still hold a session that memory dropped or a recovery reset. */
    private var uncleared = false

    /** True when the disk may still hold a browser attempt a sign-out or recovery ended: no callback may claim it. */
    private var attemptUncleared = false

    /** True once the fence on [attemptUncleared] is stored in [signOutNote], until a clear drops it. */
    private var fenceStored = false

    /** The attempt whose browser record was last stored. */
    private var savedAttempt = 0L

    /** True while an install is committing: [abandonAttempts] then leaves it to finish, and its end fences every ticket. */
    private var committing = false

    /** What [attemptMatches] knows: [storedState] is the stored attempt's state, or null for none, once [attemptRead]. */
    private var attemptRead = false
    private var storedState: String? = null

    /** [readAttempt] found a reset record: the next [load] reports it, as if it had read it. */
    private var attemptRecovered = false

    /** The source of truth: route on a null [SessionSnapshot.session] and on the generation. */
    val state: StateFlow<SessionSnapshot> = mutableState.asStateFlow()

    /**
     * Why a session ended, once per fenced session; a sign-out with no session
     * emits nothing. Not replayed: an event emitted while nobody collects is
     * dropped, so routing reads [state] and this flow only adds the reason.
     */
    val signedOut: SharedFlow<SignedOut> = mutableSignedOut.asSharedFlow()

    private val mutableLoaded = MutableStateFlow(false)

    /** True once a [load] has finished: until then [state] does not show the stored session. */
    val loaded: StateFlow<Boolean> = mutableLoaded.asStateFlow()

    /**
     * Reads the stored session. A record that had to be reset clears both
     * records and publishes no session, even one that read intact; an expired
     * browser attempt is dropped. A session or browser attempt a failed
     * sign-out left on disk is removed first, without touching a browser
     * attempt started since; so is a reset whose clear failed. A read that a
     * sign-out or expiry fenced meanwhile is discarded. Throws IOException on
     * a disk failure.
     */
    suspend fun load(): SessionSnapshot = mutation.withLock {
        val (before, idle) = lock.withLock { mutableState.value.let { it.generation to (it.session == null) } }
        // A fence a failed clear stored, maybe in a process that is gone: the record goes before anything reads it.
        if (signOutNote.pendingFenced()) lock.withLock { attemptUncleared = true; fenceStored = true }
        // Sign-outs noted in a process that is gone: their session is never restored, and their
        // profiles are retired. In this process, the sign-out that noted one finishes it.
        val noted = if (idle) signOutNote.read() else emptySet()
        // Read once: a Recovered is reported only the first time.
        val first = if (noted.isEmpty()) null else sessions.read()
        if ((first as? StoreRead.Found)?.value?.profile in noted) lock.withLock { uncleared = true; attemptUncleared = true }
        val clearing = lock.withLock { uncleared }
        if (clearing) clearSession()
        if (lock.withLock { attemptUncleared }) clearPending()
        // Only now: a note dropped before its session is cleared could let that session back.
        if (idle) settle(noted)
        val stored = first?.takeUnless { clearing } ?: sessions.read()
        val attemptRecord = pending.read()
        // Consumed on every load, before anything short-circuits: a flag left set would reset a later sign-in.
        val readRecovered = lock.withLock { attemptRecovered.also { attemptRecovered = false } }
        val recovered = readRecovered || stored == StoreRead.Recovered || attemptRecord == StoreRead.Recovered
        if (recovered) {
            // Recovered is reported once: until both clears succeed, the next load repeats them.
            lock.withLock { uncleared = true; attemptUncleared = true }
            clearBoth()
        } else if (attemptRecord is StoreRead.Found && attemptRecord.value.isExpiredAt(clock())) {
            clearPending()
        } else {
            lock.withLock { known((attemptRecord as? StoreRead.Found)?.value?.state) }
        }
        var session = (stored as? StoreRead.Found)?.value.takeUnless { recovered }
        // Stored before profiles existed: it gets one now.
        if (session != null && session.profile == null) {
            profiles.profileFor(session.server, session.pair.accountId)?.let { session = session?.copy(profile = it)?.also { sessions.write(it) } }
        }
        lock.withLock {
            val current = mutableState.value
            // A sign-out still clearing the disk, or a sign-out or expiry that fenced since this load began.
            if (closing == 0 && current.generation == before && (recovered || current.session != session)) {
                mutableState.value = current.copy(session = session, generation = current.generation + 1)
            }
            mutableState.value
        }.also { mutableLoaded.value = true }
    }

    /** Invalidates every ticket when the base changes, and the previous server's browser attempt. */
    suspend fun selectServer(server: String) = mutation.withLock {
        val previous = lock.withLock {
            val current = mutableState.value
            if (current.server != server) {
                attempt++
                mutableState.value = current.copy(server = server)
            }
            current.server
        }
        if (previous != null && previous != server) clearPending()
    }

    /**
     * A new attempt for [server]: the previous browser attempt ends, a retained pair stays. It is fenced
     * before its record is cleared, and the clear finishes even if the caller is cancelled.
     */
    suspend fun beginSignIn(server: String): AuthTicket = mutation.withLock {
        val ticket = lock.withLock {
            attemptUncleared = true
            AuthTicket(server, mutableState.value.generation, ++attempt)
        }
        withContext(NonCancellable) { clearPending() }
        ticket
    }

    /**
     * Ends every browser attempt and ticket at once, whether or not anything was prepared for them:
     * none can save, claim or install after this. An install that is already committing finishes, and
     * fences every ticket when it ends. [storeAbandoned] puts the fence on disk, and [clearAbandoned]
     * removes the stored record.
     */
    fun abandonAttempts() = lock.withLock {
        if (!committing) attempt++
        attemptUncleared = true
    }

    /**
     * Stores the fence [abandonAttempts] set, through [SignOutNote.setPendingFenced], so a process
     * that dies before [clearAbandoned] succeeds still clears the record at its next [load]. Start it
     * right after [abandonAttempts]; once a clear has succeeded there is nothing to store, and that
     * clear drops a fence stored before it. Never throws: a failed write keeps the fence in memory.
     */
    suspend fun storeAbandoned() = withContext(NonCancellable) {
        mutation.withLock { if (lock.withLock { attemptUncleared }) storeFence() }
    }

    /**
     * Whether a callback with [state] can match the stored browser attempt: null until the record has
     * been read, by [load], [readAttempt] or a save. Matching here claims nothing.
     */
    fun attemptMatches(state: String): Boolean? = lock.withLock {
        when {
            attemptUncleared -> false
            !attemptRead -> null
            else -> storedState == state
        }
    }

    /** Reads the stored attempt for [attemptMatches], claiming and clearing nothing. Throws IOException. */
    suspend fun readAttempt() = mutation.withLock {
        if (lock.withLock { attemptRead || attemptUncleared }) return@withLock
        val read = pending.read()
        lock.withLock {
            if (read == StoreRead.Recovered) attemptRecovered = true
            known((read as? StoreRead.Found)?.value?.takeUnless { it.isExpiredAt(clock()) }?.state)
        }
    }

    /** Stores [record] only while [ticket] is current; false if it was overtaken. */
    suspend fun savePendingIfCurrent(ticket: AuthTicket, record: PendingSignIn): Boolean = mutation.withLock {
        if (!isCurrent(ticket) || record.server != ticket.server) return@withLock false
        pending.save(record)
        lock.withLock {
            savedAttempt = ticket.attempt
            known(record.state)
        }
        isCurrent(ticket)
    }

    /**
     * Ends [ticket]'s browser attempt if it is still the current one, for a
     * launch that failed or an in-app cancel. False, touching nothing, if it
     * was overtaken. Fenced before the clear, which finishes even if the
     * caller is cancelled. Throws IOException if the record can't be cleared;
     * until a clear succeeds, no callback can claim it.
     */
    suspend fun abandonSignIn(ticket: AuthTicket): Boolean = mutation.withLock {
        val current = lock.withLock {
            isCurrentLocked(ticket).also {
                if (it) {
                    attempt++
                    attemptUncleared = true
                }
            }
        }
        if (!current) return@withLock false
        withContext(NonCancellable) { clearPending() }
        true
    }

    /**
     * Repeats the clear that [abandonAttempts], or a failed [abandonSignIn] or sign-out, left undone,
     * so the fenced record is gone from disk too, not only fenced in memory.
     * Does nothing when no such clear is due. Throws IOException if it fails again.
     */
    suspend fun clearAbandoned() = mutation.withLock {
        if (lock.withLock { attemptUncleared }) withContext(NonCancellable) { clearPending() }
    }

    /**
     * Takes the matching live record for the selected [server], with a ticket
     * to finish it under. A sign-out that fences while the record is being
     * taken wins: the record stays taken and no ticket is issued.
     */
    suspend fun claimCallback(server: String, state: String, nowMillis: Long = clock()): ClaimedCallback? =
        mutation.withLock {
            val before = lock.withLock {
                attempt.takeUnless { closing > 0 || attemptUncleared || mutableState.value.server != server }
            } ?: return@withLock null
            val record = pending.takeIfMatch(server, state, nowMillis) ?: return@withLock null
            lock.withLock {
                known(null)
                if (attempt != before) return@withLock null
                ClaimedCallback(record, AuthTicket(server, mutableState.value.generation, ++attempt))
            }
        }

    /**
     * Stores [pair] as the session for [ticket] and publishes it under a new
     * generation. A retained pair is ended on its server first. A pair that
     * can't be installed is revoked, except after a server switch, when it is
     * dropped. Runs to the end even if the caller is cancelled, so the pair is
     * never left both unstored and unrevoked. The commit starts once [ticket]
     * is checked under the mutex: a ticket fenced before then never touches the
     * retained pair, and [abandonAttempts] doesn't stop one that has started.
     * Throws IOException if the write fails.
     */
    suspend fun install(ticket: AuthTicket, pair: TokenPair): InstallResult = withContext(NonCancellable) {
        val installed = try {
            mutation.withLock {
                if (!lock.withLock { isCurrentLocked(ticket).also { committing = it } }) return@withLock null
                try {
                    lock.withLock { mutableState.value.session }?.let { transport.logout(it.server, it.pair.refreshToken) }
                    if (!isCurrent(ticket)) return@withLock null
                    // Never a profile a sign-out retired: the note can't match this session.
                    val session = Session(ticket.server, pair, profiles.profileFor(ticket.server, pair.accountId))
                    sessions.write(session)
                    lock.withLock {
                        // A sign-out during the write fences this; its clear removes the file.
                        if (!isCurrentLocked(ticket)) return@withLock null
                        uncleared = false
                        SessionSnapshot(ticket.server, session, mutableState.value.generation + 1).also { mutableState.value = it }
                    }
                } finally {
                    lock.withLock {
                        committing = false
                        attempt++
                    }
                }
            }
        } catch (e: Exception) {
            revokeUnless(ticket, pair)
            throw e
        }
        if (installed != null) return@withContext InstallResult.Installed(installed)
        revokeUnless(ticket, pair)
        InstallResult.Superseded
    }

    /**
     * Stores a rotated pair if [expected] is still the snapshot, keeping the
     * generation. Null if it changed. Throws IOException if the write fails.
     */
    suspend fun replace(expected: SessionSnapshot, next: TokenPair): SessionSnapshot? = mutation.withLock {
        val session = expected.session ?: return@withLock null
        if (mutableState.value != expected) return@withLock null
        // The account and profile stay the session's: a rotation never moves it to another profile.
        val rotated = expected.copy(session = session.copy(pair = next.copy(accountId = session.pair.accountId)))
        sessions.write(rotated.session!!)
        lock.withLock { if (mutableState.value == expected) rotated.also { mutableState.value = it } else null }
    }

    /**
     * Ends [expected]'s session locally, for a refused refresh: no remote
     * logout. Fences it at once, emits [SignedOut.Reason.Expired], then clears
     * the disk. False if the snapshot had changed.
     */
    suspend fun clearIf(expected: SessionSnapshot): Boolean {
        val fenced = lock.withLock {
            if (expected.session == null || mutableState.value != expected) return false
            fence(expected)
        }
        mutableSignedOut.tryEmit(SignedOut(SignedOut.Reason.Expired, fenced))
        withContext(NonCancellable) { mutation.withLock { clearSessionIf(fenced) } }
        return true
    }

    /**
     * Fences the session and any attempt at once, then ends the session on its
     * server ([remote]) before clearing the device, which happens even if that
     * fails. Once fenced, both finish even if the caller is cancelled. False
     * when [expected] is no longer the generation. The session and the browser
     * attempt are cleared independently; throws IOException if either can't
     * be, and an attempt left on disk can't be claimed. Calling again retries.
     */
    suspend fun signOut(remote: Boolean = true, expected: Long? = null): Boolean {
        val (captured, fenced, fencedAttempt) = lock.withLock {
            val current = mutableState.value
            if (expected != null && current.generation != expected) return false
            closing++
            Triple(current.session, fence(current), ++attempt)
        }
        // Before anything suspends: a sign-in from here on never gets this profile back.
        val retired = captured?.profile?.also(profiles::retire)
        if (captured != null) mutableSignedOut.tryEmit(SignedOut(SignedOut.Reason.User, fenced))
        try {
            withContext(NonCancellable) {
                // Unchecked: the clear below still runs, and still throws if it fails.
                retired?.let { runCatching { signOutNote.add(it) } }
                if (remote && captured != null) transport.logout(captured.server, captured.pair.refreshToken)
                mutation.withLock {
                    val attemptFailure = try {
                        // Spare only a record stored since the fence, not one a newer attempt failed to clear.
                        if (lock.withLock { savedAttempt <= fencedAttempt }) clearPending()
                        null
                    } catch (e: IOException) {
                        lock.withLock { attemptUncleared = true }
                        storeFence()
                        e
                    }
                    try {
                        clearSessionIf(fenced)
                    } catch (e: IOException) {
                        attemptFailure?.let(e::addSuppressed)
                        throw e
                    }
                    attemptFailure?.let { throw it }
                }
                settle(setOfNotNull(retired))
            }
        } finally {
            lock.withLock { closing-- }
        }
        return true
    }

    /**
     * A sign-out tapped in a shell using [profile], before the shell closes:
     * retired at once and noted on disk, so a process that dies before
     * [signOut] runs restores nothing at its next [load] and still retires
     * it. Throws IOException if the note can't be stored.
     */
    suspend fun noteSignOut(profile: String) {
        profiles.retire(profile)
        withContext(NonCancellable) { signOutNote.add(profile) }
    }

    /**
     * Retires every noted profile and [also], and drops the note's names once
     * that is stored. Call only after the sessions they name are cleared.
     * Never throws: a note that stays is settled by the next sign-out or load.
     */
    private suspend fun settle(also: Set<String>) {
        val names = runCatching { signOutNote.read() }.getOrDefault(emptySet()) + also
        if (names.isEmpty()) return
        names.forEach(profiles::retire)
        if (runCatching { profiles.stored() }.getOrDefault(false)) runCatching { signOutNote.remove(names) }
    }

    /** True while no newer attempt, claim, install, sign-out or server change has overtaken [ticket]. */
    fun isCurrent(ticket: AuthTicket) = lock.withLock { isCurrentLocked(ticket) }

    private fun isCurrentLocked(ticket: AuthTicket) = ticket.attempt == attempt && ticket.server == mutableState.value.server

    /** Under [lock]: drops the session from memory under a new generation. */
    private fun fence(current: SessionSnapshot): Long {
        uncleared = true
        mutableState.value = current.copy(session = null, generation = current.generation + 1)
        return current.generation + 1
    }

    /** Under [mutation]: a newer sign-in owns the file once the generation has moved on. */
    private suspend fun clearSessionIf(fenced: Long) {
        if (lock.withLock { mutableState.value.generation } != fenced) return
        sessions.clear()
        lock.withLock { if (mutableState.value.generation == fenced) uncleared = false }
    }

    private suspend fun clearSession() {
        sessions.clear()
        lock.withLock { uncleared = false }
    }

    /** Under [mutation]: a fenced record that failed to clear is fenced on disk too. */
    private suspend fun clearPending() {
        try {
            pending.clear()
        } catch (e: IOException) {
            if (lock.withLock { attemptUncleared }) storeFence()
            throw e
        }
        val dropFence = lock.withLock {
            attemptUncleared = false
            known(null)
            fenceStored
        }
        // A fence left stored only makes the next process clear a record again; a later clear retries.
        if (dropFence) unlessDiskFails { signOutNote.setPendingFenced(false); lock.withLock { fenceStored = false } }
    }

    /** Under [mutation]. Never throws: the clear that failed reports the failure, and memory keeps the fence. */
    private suspend fun storeFence() {
        if (lock.withLock { fenceStored }) return
        unlessDiskFails { signOutNote.setPendingFenced(true); lock.withLock { fenceStored = true } }
    }

    private inline fun unlessDiskFails(work: () -> Unit) {
        try {
            work()
        } catch (e: IOException) {
            // Kept for the next try.
        }
    }

    /** Under [lock]: the stored attempt's state is [state], or there is none. */
    private fun known(state: String?) {
        attemptRead = true
        storedState = state
    }

    private suspend fun clearBoth() {
        clearSession()
        clearPending()
    }

    private suspend fun revokeUnless(ticket: AuthTicket, pair: TokenPair) {
        if (mutableState.value.server == ticket.server) transport.logout(ticket.server, pair.refreshToken)
    }
}
