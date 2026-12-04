package com.pickel.pickarecipe.push

import android.app.Activity
import android.content.Context
import com.google.firebase.FirebaseApp
import com.google.firebase.FirebaseOptions
import com.google.firebase.messaging.FirebaseMessaging
import com.pickel.pickarecipe.BuildConfig
import kotlin.coroutines.resume
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.TimeoutCancellationException
import kotlinx.coroutines.suspendCancellableCoroutine
import kotlinx.coroutines.withTimeout
import org.unifiedpush.android.connector.UnifiedPush
import org.unifiedpush.android.connector.data.ResolvedDistributor

/**
 * Firebase from build-time values, not google-services.json: a build without them (every
 * fork, and every build until the project exists) compiles and runs, with FCM unavailable.
 * The values come from the `par.firebase.*` Gradle properties (mobile/android/README.md).
 */
object FirebaseSetup {
    fun options(): FirebaseOptions? {
        val values = listOf(BuildConfig.FIREBASE_APP_ID, BuildConfig.FIREBASE_API_KEY, BuildConfig.FIREBASE_PROJECT_ID, BuildConfig.FIREBASE_SENDER_ID)
        if (values.any(String::isEmpty)) return null
        return FirebaseOptions.Builder()
            .setApplicationId(BuildConfig.FIREBASE_APP_ID)
            .setApiKey(BuildConfig.FIREBASE_API_KEY)
            .setProjectId(BuildConfig.FIREBASE_PROJECT_ID)
            .setGcmSenderId(BuildConfig.FIREBASE_SENDER_ID)
            .build()
    }

    /** Initializes the default app once; false when this build carries no Firebase project. */
    @Synchronized
    fun ready(context: Context): Boolean {
        if (FirebaseApp.getApps(context).isNotEmpty()) return true
        val options = options() ?: return false
        FirebaseApp.initializeApp(context.applicationContext, options)
        return true
    }
}

class FirebaseTokens(private val context: Context) : FcmTokens {
    override val configured: Boolean get() = FirebaseSetup.ready(context)

    override suspend fun token(): String {
        if (!configured) throw PushFailure(PushFailure.UNAVAILABLE)
        return suspendCancellableCoroutine<String?> { continuation ->
            FirebaseMessaging.getInstance().token.addOnCompleteListener { task ->
                // No Play services, or no network: either way no token now.
                val token = task.takeIf { it.isSuccessful }?.result
                continuation.resume(token)
            }
        } ?: throw PushFailure(PushFailure.NETWORK)
    }

    override suspend fun renew(): String {
        if (!configured) throw PushFailure(PushFailure.UNAVAILABLE)
        val deleted = suspendCancellableCoroutine { continuation ->
            FirebaseMessaging.getInstance().deleteToken().addOnCompleteListener { continuation.resume(it.isSuccessful) }
        }
        if (!deleted) throw PushFailure(PushFailure.NETWORK)
        return token()
    }
}

/**
 * The UnifiedPush connector, with this app's keys ([PushKeyManager]). The endpoint arrives later,
 * in [PushMessagingReceiver], which hands it to [UnifiedPushEvents].
 */
class UnifiedPushDistributors(private val context: Context, private val keys: PushKeyManager) : Distributors {
    override fun available(): Boolean = UnifiedPush.resolveDefaultDistributor(context) != ResolvedDistributor.NoneAvailable

    override suspend fun register(activity: Activity?, vapidKey: String): String {
        val picked = CompletableDeferred<Boolean>()
        when (val resolved = UnifiedPush.resolveDefaultDistributor(context)) {
            is ResolvedDistributor.Found -> {
                UnifiedPush.saveDistributor(context, resolved.packageName)
                picked.complete(true)
            }
            ResolvedDistributor.ToSelect -> activity?.let { UnifiedPush.tryUseCurrentOrDefaultDistributor(it) { ok -> picked.complete(ok) } }
                ?: picked.complete(false)
            ResolvedDistributor.NoneAvailable -> picked.complete(false)
        }
        val endpoint = UnifiedPushEvents.expect()
        return try {
            withTimeout(REGISTER_TIMEOUT_MILLIS) {
                if (!picked.await()) throw PushFailure(PushFailure.UNAVAILABLE)
                UnifiedPush.register(context, INSTANCE, messageForDistributor = null, vapid = vapidKey, keyManager = keys)
                endpoint.await()
            }
        } catch (e: TimeoutCancellationException) {
            throw PushFailure(PushFailure.NETWORK)
        } finally {
            UnifiedPushEvents.forget(endpoint)
        }
    }

    override fun unregister() = UnifiedPush.unregister(context, INSTANCE, keys)

    companion object {
        const val INSTANCE = "default"
        private const val REGISTER_TIMEOUT_MILLIS = 60_000L
    }
}

/** The one registration waiting for its endpoint, completed by [PushMessagingReceiver]. */
object UnifiedPushEvents {
    @Volatile private var waiting: CompletableDeferred<String>? = null

    fun expect(): CompletableDeferred<String> = CompletableDeferred<String>().also { waiting = it }

    fun forget(deferred: CompletableDeferred<String>) {
        if (waiting === deferred) waiting = null
    }

    /** True when a registration was waiting for this endpoint. */
    fun endpoint(url: String): Boolean = waiting?.complete(url) == true

    fun failed(code: String): Boolean = waiting?.completeExceptionally(PushFailure(code)) == true
}
