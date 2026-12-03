package com.pickel.pickarecipe.push

import com.pickel.pickarecipe.auth.SessionSnapshot
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock

/**
 * Keeps a push notice from outliving the session it was opened for. [current] is the generation
 * of the session signed in now, or null. A notice is posted only while the generation it was
 * opened under is still current, and a session's end clears the posted ones under the same
 * lock, so a notice decrypted just before a sign-out or account switch never shows after it.
 */
class NoticeGate(private val current: () -> Long?) {
    private val lock = Mutex()

    /** Runs [post] if [generation] is still current; false when the session has changed. */
    suspend fun show(generation: Long, post: () -> Unit): Boolean = lock.withLock {
        if (current() != generation) return@withLock false
        post()
        true
    }

    /** After a session ended: [cancel] waits for a notice being posted, then clears it with the rest. */
    suspend fun ended(cancel: () -> Unit) = lock.withLock { cancel() }
}

/**
 * Follows [states]: when a session ends or another replaces it, [ended] runs; when one starts
 * (a sign-in, or the stored one loaded), [started] runs. Never returns.
 */
suspend fun watchSessions(states: Flow<SessionSnapshot>, ended: suspend () -> Unit, started: suspend () -> Unit) {
    var last: Long? = null
    states.collect { state ->
        val now = state.generation.takeIf { state.session != null }
        if (now == last) return@collect
        if (last != null) ended()
        if (now != null) started()
        last = now
    }
}
