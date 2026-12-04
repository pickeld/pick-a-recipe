package com.pickel.pickarecipe.push

import android.content.BroadcastReceiver
import android.content.Context
import com.google.firebase.messaging.FirebaseMessagingService
import com.google.firebase.messaging.RemoteMessage
import com.pickel.pickarecipe.appGraph
import com.pickel.pickarecipe.diagnostics.AppLog
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.runBlocking
import org.unifiedpush.android.connector.FailedReason
import org.unifiedpush.android.connector.MessagingReceiver
import org.unifiedpush.android.connector.data.PublicKeySet
import org.unifiedpush.android.connector.data.PushEndpoint
import org.unifiedpush.android.connector.data.PushMessage
import org.unifiedpush.android.connector.keys.KeyManager

private const val TAG = "Push"

/**
 * Opens [body] with this device's keys and shows it, only for the session signed in now, and
 * only while that session lasts ([NoticeGate]). A process started for the push loads the stored
 * session first.
 */
internal suspend fun deliver(context: Context, transport: PushTransport, body: ByteArray) {
    val graph = context.appGraph
    val session = graph.pushSession() ?: return
    val server = session.session?.server ?: return
    val plaintext = graph.push.open(transport, body) ?: run {
        AppLog.i(TAG, "dropped a push this session cannot open")
        return
    }
    val notice = JobNotice.parse(plaintext) ?: run {
        AppLog.i(TAG, "dropped a push that is not a notice")
        return
    }
    if (!graph.noticeGate.show(session.generation) { JobNotices.show(context, server, notice) }) {
        AppLog.i(TAG, "dropped a push: its session ended while it was opened")
    }
}

/**
 * FCM through the relay: `data.p` is the unread aes128gcm body, base64url. Runs on Firebase's
 * own worker thread, which may block for a few seconds. `data.c` without `p` is the relay's
 * token-ownership challenge (PAR-059): it goes to the waiting registration, never to a
 * notification or a log, and is dropped when nothing waits.
 */
class PushFirebaseService : FirebaseMessagingService() {
    override fun onMessageReceived(message: RemoteMessage) {
        if ("p" !in message.data) {
            message.data["c"]?.let { appGraph.pushChallenges.offer(it) }
            return
        }
        val body = message.data["p"]?.let { runCatching { fromBase64Url(it) }.getOrNull() } ?: return
        runBlocking { deliver(this@PushFirebaseService, PushTransport.Fcm, body) }
    }

    override fun onNewToken(token: String) {
        runBlocking {
            runCatching { appGraph.pushSession()?.let { appGraph.push.tokenChanged(token) } }.onFailure { AppLog.w(TAG, "could not move the subscription to the new FCM token", it) }
        }
    }
}

/**
 * The UnifiedPush library's keys, which are this app's [PushRecord]: it publishes them with
 * the endpoint, but never decrypts, so every message reaches [PushMessagingReceiver.onMessage]
 * still sealed and opens through [PushRegistrar.open] like an FCM one.
 */
class PushKeyManager(private val registrar: () -> PushRegistrar) : KeyManager {
    private fun record(): PushRecord? = registrar().let { it.current() ?: runBlocking(Dispatchers.IO) { runCatching { it.record() }.getOrNull() } }
        ?.takeIf { it.transport == PushTransport.UnifiedPush }

    override fun decrypt(instance: String, sealed: ByteArray): ByteArray? = null

    override fun generate(instance: String) = Unit

    override fun getPublicKeySet(instance: String): PublicKeySet? = record()?.let { PublicKeySet(it.publicKey, it.auth) }

    override fun exists(instance: String): Boolean = record() != null

    override fun delete(instance: String) = Unit
}

/** The distributor's broadcasts. The library checks each carries this app's registration token. */
class PushMessagingReceiver : MessagingReceiver() {
    override fun getKeyManager(context: Context): KeyManager = context.appGraph.pushKeys

    override fun onNewEndpoint(context: Context, endpoint: PushEndpoint, instance: String) {
        if (UnifiedPushEvents.endpoint(endpoint.url)) return
        async { runCatching { context.appGraph.pushSession()?.let { context.appGraph.push.endpointChanged(endpoint.url) } } }
    }

    override fun onRegistrationFailed(context: Context, reason: FailedReason, instance: String) {
        UnifiedPushEvents.failed(if (reason == FailedReason.NETWORK) PushFailure.NETWORK else PushFailure.UNAVAILABLE)
    }

    override fun onUnregistered(context: Context, instance: String) {
        // Without a session the row can't be deleted now; unregistered() still owes it for later.
        async { runCatching { context.appGraph.pushSession(); context.appGraph.push.unregistered() } }
    }

    override fun onMessage(context: Context, message: PushMessage, instance: String) {
        async { deliver(context, PushTransport.UnifiedPush, message.content) }
    }

    /** Off the main thread, keeping the broadcast alive until [work] ends (about 10 s at most). */
    private fun async(work: suspend () -> Unit) {
        val pending: BroadcastReceiver.PendingResult = goAsync()
        Thread {
            try {
                runBlocking { work() }
            } finally {
                pending.finish()
            }
        }.start()
    }
}
