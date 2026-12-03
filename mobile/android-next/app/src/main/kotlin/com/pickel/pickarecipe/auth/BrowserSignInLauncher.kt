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

private const val CHROME = "com.android.chrome"
private const val REDIRECT_SCHEME = "par"
private const val STATE_KEY = "com.pickel.pickarecipe.auth.browser"
private const val AWAITING = "awaiting"
private const val LEFT = "left"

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

    /** A Custom Tab was opened and hasn't answered. Kept across recreation. */
    private var awaiting = false

    /** The app went to the background since then. */
    private var left = false

    init {
        activity.savedStateRegistry.consumeRestoredStateForKey(STATE_KEY)?.let {
            awaiting = it.getBoolean(AWAITING)
            left = it.getBoolean(LEFT)
        }
        activity.savedStateRegistry.registerSavedStateProvider(STATE_KEY) { bundleOf(AWAITING to awaiting, LEFT to left) }
        activity.lifecycle.addObserver(
            LifecycleEventObserver { _, event ->
                when (event) {
                    Lifecycle.Event.ON_STOP -> if (awaiting) left = true
                    Lifecycle.Event.ON_RESUME -> if (awaiting && left) {
                        awaiting = false
                        left = false
                        onOutcome(BrowserOutcome.Cancelled)
                    }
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
                awaiting = true
                left = false
                CustomTabsIntent.Builder().build()
                    .apply { intent.setPackage(choice.packageName) }
                    .launchUrl(activity, uri)
            }
            true
        } catch (e: ActivityNotFoundException) {
            awaiting = false
            false
        }
    }

    /**
     * The callback [AuthRedirectActivity] forwarded in [intent], or null.
     * Call it from `onCreate` and `onNewIntent`, before `onResume`: it ends the
     * fallback's wait, so no cancel follows a callback. Takes the extra off
     * the intent so it is handed over once.
     */
    fun callbackFrom(intent: Intent?): String? {
        val uri = intent?.getStringExtra(EXTRA_AUTH_CALLBACK) ?: return null
        intent.removeExtra(EXTRA_AUTH_CALLBACK)
        awaiting = false
        left = false
        return uri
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
