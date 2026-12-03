package com.pickel.pickarecipe.auth

import android.content.ActivityNotFoundException
import android.content.Intent
import android.content.pm.PackageManager
import androidx.activity.ComponentActivity
import androidx.browser.auth.AuthTabIntent
import androidx.browser.customtabs.CustomTabsClient
import androidx.browser.customtabs.CustomTabsIntent
import androidx.browser.customtabs.CustomTabsService
import androidx.core.net.toUri
import androidx.core.os.bundleOf
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.LifecycleEventObserver
import java.util.UUID

private const val CHROME = "com.android.chrome"
private const val REDIRECT_SCHEME = "par"
private const val STATE_KEY = "com.pickel.pickarecipe.auth.browser"
private const val AWAITING = "awaiting"
private const val LEFT = "left"
private const val CHECKING = "checking"
private const val PROCESS = "process"

/** This process: a count of callbacks in check means something only to the sign-in that will answer them. */
private val thisProcess = UUID.randomUUID().toString()

/** A Custom Tabs provider to open, and whether to open it as an Auth Tab. */
data class BrowserChoice(val packageName: String, val authTab: Boolean)

/** Chrome when it supports Auth Tab; otherwise the default browser if it is a provider, else the first provider. */
fun chooseBrowser(providers: List<String>, defaultBrowser: String?, supportsAuthTab: (String) -> Boolean): BrowserChoice? {
    if (CHROME in providers && supportsAuthTab(CHROME)) return BrowserChoice(CHROME, authTab = true)
    val chosen = defaultBrowser?.takeIf { it in providers } ?: providers.firstOrNull() ?: return null
    return BrowserChoice(chosen, supportsAuthTab(chosen))
}

/** An Auth Tab result: only OK with a URI is a callback; verification and unknown codes are failures. */
fun authTabOutcome(resultCode: Int, resultUri: String?): BrowserOutcome = when (resultCode) {
    AuthTabIntent.RESULT_OK -> resultUri?.let { BrowserOutcome.Callback(it) } ?: BrowserOutcome.Failed
    AuthTabIntent.RESULT_CANCELED -> BrowserOutcome.Cancelled
    else -> BrowserOutcome.Failed
}

/**
 * The Custom Tabs fallback's wait for its callback. A forwarded callback
 * holds off the cancel until the sign-in has answered it, and ends the wait
 * only if it was claimed: a callback for another attempt leaves it running.
 */
class BrowserWait(awaiting: Boolean = false, left: Boolean = false, checking: Int = 0) {
    /** What recreation keeps: [process] tells a rotation, whose sign-in still answers, from process death. */
    data class Saved(val awaiting: Boolean, val left: Boolean, val checking: Int, val process: String)

    /** A Custom Tab was opened and hasn't answered. */
    var awaiting = awaiting
        private set

    /** The app went to the background since then. */
    var left = left
        private set

    /** Forwarded callbacks the sign-in hasn't answered yet: each gets exactly one [callbackHandled]. */
    var checking = checking
        private set

    fun launched() {
        awaiting = true
        left = false
    }

    fun launchFailed() {
        awaiting = false
    }

    fun stopped() {
        if (awaiting) left = true
    }

    /** True when the browser was left without a callback: report a cancel. */
    fun resumed(): Boolean = (awaiting && left && checking == 0).also { if (it) end() }

    fun callbackArrived() {
        checking++
    }

    /** Ends the wait if [claimed]; otherwise true when a cancel it held off is due, the app being [inForeground]. */
    fun callbackHandled(claimed: Boolean, inForeground: Boolean): Boolean {
        if (checking > 0) checking--
        if (claimed) end()
        return !claimed && inForeground && resumed()
    }

    private fun end() {
        awaiting = false
        left = false
    }

    fun save(process: String) = Saved(awaiting, left, checking, process)

    companion object {
        /** After process death nothing will answer the callbacks that were in check, so they hold off no cancel. */
        fun restore(saved: Saved?, process: String): BrowserWait = saved?.let {
            BrowserWait(it.awaiting, it.left, if (it.process == process) it.checking else 0)
        } ?: BrowserWait()
    }
}

/**
 * Opens the login URL in an Auth Tab when the chosen browser supports one,
 * else in a Custom Tab whose callback comes back through
 * [AuthRedirectActivity]. Construct it in `onCreate`, after
 * `super.onCreate`: it registers the Auth Tab result launcher, which must
 * exist before the activity starts, and restores the fallback's wait.
 *
 * [onOutcome] gets the Auth Tab result, or [BrowserOutcome.Cancelled] when
 * the fallback browser was left without a callback: on the first resume
 * after the app went to the background, never before the launch.
 */
class BrowserSignInLauncher(
    private val activity: ComponentActivity,
    private val onOutcome: (BrowserOutcome) -> Unit,
) {
    private val authTab = AuthTabIntent.registerActivityResultLauncher(activity) {
        onOutcome(authTabOutcome(it.resultCode, it.resultUri?.toString()))
    }

    /** Kept across recreation, with the callbacks still in check, so a rotation mid-check reports no cancel. */
    private val wait = BrowserWait.restore(
        activity.savedStateRegistry.consumeRestoredStateForKey(STATE_KEY)?.let {
            BrowserWait.Saved(it.getBoolean(AWAITING), it.getBoolean(LEFT), it.getInt(CHECKING), it.getString(PROCESS).orEmpty())
        },
        thisProcess,
    )

    init {
        activity.savedStateRegistry.registerSavedStateProvider(STATE_KEY) {
            val saved = wait.save(thisProcess)
            bundleOf(AWAITING to saved.awaiting, LEFT to saved.left, CHECKING to saved.checking, PROCESS to saved.process)
        }
        activity.lifecycle.addObserver(
            LifecycleEventObserver { _, event ->
                when (event) {
                    Lifecycle.Event.ON_STOP -> wait.stopped()
                    Lifecycle.Event.ON_RESUME -> if (wait.resumed()) onOutcome(BrowserOutcome.Cancelled)
                    else -> Unit
                }
            },
        )
    }

    /** Opens [url]; false if no compatible browser could. */
    fun launch(url: String): Boolean {
        val choice = resolveBrowser() ?: return false
        val uri = url.toUri()
        return try {
            if (choice.authTab) {
                AuthTabIntent.Builder().build()
                    .apply { intent.setPackage(choice.packageName) }
                    .launch(authTab, uri, REDIRECT_SCHEME)
            } else {
                wait.launched()
                CustomTabsIntent.Builder().build()
                    .apply { intent.setPackage(choice.packageName) }
                    .launchUrl(activity, uri)
            }
            true
        } catch (e: ActivityNotFoundException) {
            wait.launchFailed()
            false
        }
    }

    /**
     * The callback [AuthRedirectActivity] forwarded in [intent], or null.
     * Call it from `onCreate` and `onNewIntent`, before `onResume`: no cancel
     * is reported until [callbackHandled]. Takes the extras off the intent so
     * the callback is handed over once.
     */
    fun callbackFrom(intent: Intent?): AuthCallback? {
        val callback = intent?.let { callbackFromExtras(it::getStringExtra) }
        CALLBACK_EXTRAS.forEach { intent?.removeExtra(it) }
        if (callback != null) wait.callbackArrived()
        return callback
    }

    /**
     * The sign-in answered [callbackFrom]'s callback: [claimed] unless it was
     * ignored. A claimed callback ends the wait; any other leaves it, and
     * reports the cancel it held off if the browser was left meanwhile.
     */
    fun callbackHandled(claimed: Boolean) {
        if (wait.callbackHandled(claimed, activity.lifecycle.currentState.isAtLeast(Lifecycle.State.RESUMED))) {
            onOutcome(BrowserOutcome.Cancelled)
        }
    }

    /** Visible HTTPS handlers that also serve Custom Tabs, with the probe pinned to each package. */
    private fun resolveBrowser(): BrowserChoice? {
        val pm = activity.packageManager
        val view = Intent(Intent.ACTION_VIEW, "https://".toUri()).addCategory(Intent.CATEGORY_BROWSABLE)
        val providers = pm.queryIntentActivities(view, PackageManager.MATCH_ALL)
            .map { it.activityInfo.packageName }
            .distinct()
            .filter { pm.resolveService(Intent(CustomTabsService.ACTION_CUSTOM_TABS_CONNECTION).setPackage(it), 0) != null }
        val default = pm.resolveActivity(view, PackageManager.MATCH_DEFAULT_ONLY)?.activityInfo?.packageName
        return chooseBrowser(providers, default) { CustomTabsClient.isAuthTabSupported(activity, it) }
    }
}
