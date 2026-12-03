package com.pickel.pickarecipe.auth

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
 */
class SessionManager(
    private val sessions: SessionPersistence,
    private val pending: PendingPersistence,
    private val transport: AuthTransport,
    private val clock: () -> Long = System::currentTimeMillis,
) {
    private val lock = ReentrantLock()
    private val mutation = Mutex()
    private val mutableState = MutableStateFlow(SessionSnapshot(null, null, 0))
    private val mutableSignedOut = MutableSharedFlow<SignedOut>(extraBufferCapacity = 16)
    private var attempt = 0L
    private var closing = 0

    /** True when memory dropped a session the disk may still hold. */
    private var uncleared = false

    /** The source of truth: route on a null [SessionSnapshot.session] and on the generation. */
    val state: StateFlow<SessionSnapshot> = mutableState.asStateFlow()

    /**
     * Why a session ended, once per fenced session; a sign-out with no session
     * emits nothing. Not replayed: an event emitted while nobody collects is
     * dropped, so routing reads [state] and this flow only adds the reason.
     */
    val signedOut: SharedFlow<SignedOut> = mutableSignedOut.asSharedFlow()

    /**
     * Reads the stored session. A record that had to be reset clears both
     * records and invalidates the session in memory; an expired browser
     * attempt is dropped. A session a failed clear left on disk is removed
     * first, without touching a browser attempt started since. Throws
     * IOException on a disk failure.
     */
    suspend fun load(): SessionSnapshot = mutation.withLock {
        if (lock.withLock { uncleared }) clearSession()
        val stored = sessions.read()
        val attemptRecord = pending.read()
        val recovered = stored == StoreRead.Recovered || attemptRecord == StoreRead.Recovered
        if (recovered) {
            clearBoth()
        } else if (attemptRecord is StoreRead.Found && attemptRecord.value.isExpiredAt(clock())) {
            pending.clear()
        }
        val session = (stored as? StoreRead.Found)?.value
        lock.withLock {
            val current = mutableState.value
            // A sign-out that started while this read is still clearing the disk.
            if (closing == 0 && (recovered || current.session != session)) {
                mutableState.value = current.copy(session = session, generation = current.generation + 1)
            }
            mutableState.value
        }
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
        if (previous != null && previous != server) pending.clear()
    }

    /** A new attempt for [server]: the previous browser attempt ends, a retained pair stays. */
    suspend fun beginSignIn(server: String): AuthTicket = mutation.withLock {
        val ticket = lock.withLock { AuthTicket(server, mutableState.value.generation, ++attempt) }
        pending.clear()
        ticket
    }

    /** Stores [record] only while [ticket] is current; false if it was overtaken. */
    suspend fun savePendingIfCurrent(ticket: AuthTicket, record: PendingSignIn): Boolean = mutation.withLock {
        if (!isCurrent(ticket) || record.server != ticket.server) return@withLock false
        pending.save(record)
        isCurrent(ticket)
    }

    /** Takes the matching live record for the selected [server], with a ticket to finish it under. */
    suspend fun claimCallback(server: String, state: String, nowMillis: Long = clock()): ClaimedCallback? =
        mutation.withLock {
            if (lock.withLock { closing > 0 || mutableState.value.server != server }) return@withLock null
            val record = pending.takeIfMatch(server, state, nowMillis) ?: return@withLock null
            ClaimedCallback(record, lock.withLock { AuthTicket(server, mutableState.value.generation, ++attempt) })
        }

    /**
     * Stores [pair] as the session for [ticket] and publishes it under a new
     * generation. A retained pair is ended on its server first. A pair that
     * can't be installed is revoked, except after a server switch, when it is
     * dropped. Runs to the end even if the caller is cancelled, so the pair is
     * never left both unstored and unrevoked. Throws IOException if the write fails.
     */
    suspend fun install(ticket: AuthTicket, pair: TokenPair): InstallResult = withContext(NonCancellable) {
        val installed = try {
            mutation.withLock {
                if (!isCurrent(ticket)) return@withLock null
                lock.withLock { mutableState.value.session }?.let { transport.logout(it.server, it.pair.refreshToken) }
                if (!isCurrent(ticket)) return@withLock null
                val session = Session(ticket.server, pair)
                sessions.write(session)
                lock.withLock {
                    // A sign-out during the write fences this; its clear removes the file.
                    if (!isCurrentLocked(ticket)) return@withLock null
                    attempt++
                    uncleared = false
                    SessionSnapshot(ticket.server, session, mutableState.value.generation + 1).also { mutableState.value = it }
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
        val rotated = expected.copy(session = session.copy(pair = next))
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
     * when [expected] is no longer the generation. Throws IOException if the
     * device can't be cleared; calling again retries.
     */
    suspend fun signOut(remote: Boolean = true, expected: Long? = null): Boolean {
        val (captured, fenced, fencedAttempt) = lock.withLock {
            val current = mutableState.value
            if (expected != null && current.generation != expected) return false
            closing++
            Triple(current.session, fence(current), ++attempt)
        }
        if (captured != null) mutableSignedOut.tryEmit(SignedOut(SignedOut.Reason.User, fenced))
        try {
            withContext(NonCancellable) {
                if (remote && captured != null) transport.logout(captured.server, captured.pair.refreshToken)
                mutation.withLock {
                    if (lock.withLock { attempt == fencedAttempt }) pending.clear()
                    clearSessionIf(fenced)
                }
            }
        } finally {
            lock.withLock { closing-- }
        }
        return true
    }

    private fun isCurrent(ticket: AuthTicket) = lock.withLock { isCurrentLocked(ticket) }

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

    private suspend fun clearBoth() {
        clearSession()
        pending.clear()
    }

    private suspend fun revokeUnless(ticket: AuthTicket, pair: TokenPair) {
        if (mutableState.value.server == ticket.server) transport.logout(ticket.server, pair.refreshToken)
    }
}
