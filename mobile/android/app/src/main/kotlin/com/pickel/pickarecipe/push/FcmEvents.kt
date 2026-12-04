package com.pickel.pickarecipe.push

import com.pickel.pickarecipe.diagnostics.AppLog
import kotlin.coroutines.cancellation.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.launch
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock

/**
 * What [PushFirebaseService] hands over. FirebaseMessagingService runs onNewToken and
 * onMessageReceived one after another on a single thread ("Firebase-Messaging-Intent-Handle"),
 * and a re-registration waits for a challenge that arrives through onMessageReceived. Blocking
 * that thread on the proof, or on the registrar's lock while `push.enable` holds it (enable's
 * own first or renewed token fires onNewToken), would hold back the very message it waits for.
 * So a new token only starts its re-registration in [scope] and returns at once.
 */
class FcmEvents(
    private val scope: CoroutineScope,
    private val challenges: ChallengeWaiter,
    private val tokenChanged: suspend (String) -> Unit,
) {
    private val changes = Mutex()

    @Volatile private var latest: String? = null

    /** onNewToken: never blocks. Tokens that a newer one replaced while they waited are skipped. */
    fun newToken(token: String) {
        latest = token
        scope.launch {
            changes.withLock {
                // Each re-registration spends a challenge of the relay's 6 an hour: only the newest token is worth one.
                if (latest != token) return@withLock
                try {
                    tokenChanged(token)
                } catch (e: CancellationException) {
                    throw e
                } catch (e: Exception) {
                    AppLog.w(TAG, "could not move the subscription to the new FCM token", e)
                }
            }
        }
    }

    /**
     * onMessageReceived: true when [data] is the relay's token-ownership challenge (`c`
     * without `p`), which goes to the waiting registration, never to a notification or a log,
     * and is dropped when nothing waits.
     */
    fun challenge(data: Map<String, String>): Boolean {
        if ("p" in data) return false
        data["c"]?.let { challenges.offer(it) }
        return true
    }

    private companion object {
        const val TAG = "Push"
    }
}
