package com.pickel.pickarecipe

import android.app.Activity
import android.app.Application
import android.content.Context
import android.os.Build
import android.os.Bundle
import android.util.Log
import com.pickel.pickarecipe.auth.AuthApi
import com.pickel.pickarecipe.auth.AuthTransport
import com.pickel.pickarecipe.auth.PendingSignInStore
import com.pickel.pickarecipe.auth.PrefsSignOutNote
import com.pickel.pickarecipe.auth.SessionManager
import com.pickel.pickarecipe.auth.SessionStore
import com.pickel.pickarecipe.auth.authorizedClient
import com.pickel.pickarecipe.auth.deviceLabel
import com.pickel.pickarecipe.nav.feel.DownloadSaver
import com.pickel.pickarecipe.nav.feel.NetworkState
import com.pickel.pickarecipe.server.appUserAgent
import com.pickel.pickarecipe.session.PrefsProfileLedger
import com.pickel.pickarecipe.session.ProfileJanitor
import com.pickel.pickarecipe.session.SessionAccess
import com.pickel.pickarecipe.session.SessionManagerAccess
import com.pickel.pickarecipe.session.WebSessionHandoff
import com.pickel.pickarecipe.shopping.AppPrivateFile
import com.pickel.pickarecipe.shopping.HttpShoppingRemote
import com.pickel.pickarecipe.shopping.OfflineShopping
import com.pickel.pickarecipe.shopping.OfflineShoppingStore
import java.io.File
import com.pickel.pickarecipe.session.WebViewCensus
import com.pickel.pickarecipe.session.deleteWebProfile
import com.pickel.pickarecipe.session.profileOf
import java.util.concurrent.TimeUnit
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.launch
import okhttp3.OkHttpClient

/**
 * One per process, owned by [PickARecipeApplication]: every activity, and the
 * P2-5 share activity, use this graph's [sessionManager] as the only writer of
 * the stored session. Never run a component in another process.
 */
class AppGraph(context: Context) {
    private val app = context.applicationContext
    private val storeScope = CoroutineScope(Dispatchers.IO + SupervisorJob())
    private val revokeScope = CoroutineScope(Dispatchers.IO + SupervisorJob())
    private val shoppingScope = CoroutineScope(Dispatchers.IO + SupervisorJob())

    val userAgent = appUserAgent(BuildConfig.VERSION_CODE)
    val authApi: AuthTransport = AuthApi(userAgent, deviceLabel(Build.MANUFACTURER, Build.MODEL))
    val sessionManager = SessionManager(
        SessionStore.create(app, storeScope),
        PendingSignInStore.create(app, storeScope),
        authApi,
        PrefsSignOutNote(app),
        // A user sign-out, a server switch or a revoked device; an expiry keeps the profile for the account's return.
        onSignedOut = { ended -> profileOf(ended)?.let { profiles.retire(it) } },
    )

    private val authorized by lazy {
        val base = OkHttpClient.Builder()
            .connectTimeout(10, TimeUnit.SECONDS)
            .callTimeout(30, TimeUnit.SECONDS)
            .build()
        authorizedClient(base, sessionManager, authApi, revokeScope)
    }

    /**
     * For API calls to the selected server: bearer attached, refreshed once on a
     * 401. Derive other clients from it with `newBuilder()` so they share its refresh.
     */
    fun authorizedClient(): OkHttpClient = authorized

    /** P1-4e: accepted downloads outlive the activity that accepted them. */
    val downloads by lazy { DownloadSaver(app) }

    val session: SessionAccess = SessionManagerAccess(sessionManager, ::authorizedClient)

    /** P1-3c: per-account WebView profiles; old ones are deleted once no WebView uses them. */
    val profiles: ProfileJanitor = ProfileJanitor(
        PrefsProfileLedger(app),
        CoroutineScope(Dispatchers.Main + SupervisorJob()),
        io = Dispatchers.IO,
        main = Dispatchers.Main,
        inUse = { webViews.inUse(it) },
        delete = ::deleteWebProfile,
        keep = { sessionManager.state.value.session?.let(::profileOf) },
    ) { Log.w("WebProfiles", it) }

    /** Every app WebView from build to destroy; the last of a profile to go retries its deletion. */
    val webViews: WebViewCensus = WebViewCensus { profiles.sweep() }

    /** One per process, so the 30 s re-handoff limit holds across activity restarts. */
    val sessionGate = WebSessionHandoff(session)

    /** P2-12: the last shopping list, for a cold start without network. */
    val offlineShopping = OfflineShopping(
        OfflineShoppingStore(AppPrivateFile(File(app.filesDir, "offline/shopping.json"))),
        HttpShoppingRemote(::authorizedClient, userAgent),
        shoppingScope,
        signedInServer = { session.server },
        online = { !NetworkState.sample(app) },
    )

    init {
        shoppingScope.launch { sessionManager.signedOut.collect { offlineShopping.signedOut(it.reason) } }
        (app as? Application)?.registerActivityLifecycleCallbacks(Foreground(offlineShopping::foregrounded))
    }
}

/** Calls [started] whenever an activity of this process starts. */
private class Foreground(private val started: () -> Unit) : Application.ActivityLifecycleCallbacks {
    override fun onActivityStarted(activity: Activity) = started()

    override fun onActivityCreated(activity: Activity, savedInstanceState: Bundle?) = Unit

    override fun onActivityResumed(activity: Activity) = Unit

    override fun onActivityPaused(activity: Activity) = Unit

    override fun onActivityStopped(activity: Activity) = Unit

    override fun onActivitySaveInstanceState(activity: Activity, outState: Bundle) = Unit

    override fun onActivityDestroyed(activity: Activity) = Unit
}
