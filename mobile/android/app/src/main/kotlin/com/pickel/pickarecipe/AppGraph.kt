package com.pickel.pickarecipe

import android.app.Activity
import android.app.Application
import android.content.Context
import android.os.Build
import android.os.Bundle
import android.os.SystemClock
import android.util.Log
import com.pickel.pickarecipe.auth.AuthApi
import com.pickel.pickarecipe.auth.AuthTransport
import com.pickel.pickarecipe.auth.PendingSignInStore
import com.pickel.pickarecipe.auth.PrefsSignOutNote
import com.pickel.pickarecipe.auth.SessionManager
import com.pickel.pickarecipe.auth.SessionSnapshot
import com.pickel.pickarecipe.auth.SessionStore
import com.pickel.pickarecipe.auth.authorizedClient
import com.pickel.pickarecipe.auth.deviceLabel
import com.pickel.pickarecipe.diagnostics.AppLog
import com.pickel.pickarecipe.locale.AppLocales
import com.pickel.pickarecipe.nav.feel.DownloadSaver
import com.pickel.pickarecipe.nav.feel.NetworkState
import com.pickel.pickarecipe.push.EncryptedPushStore
import com.pickel.pickarecipe.push.ChallengeWaiter
import com.pickel.pickarecipe.push.FcmEvents
import com.pickel.pickarecipe.push.FirebaseTokens
import com.pickel.pickarecipe.push.HttpPushApi
import com.pickel.pickarecipe.push.JobNotices
import com.pickel.pickarecipe.push.NoticeGate
import com.pickel.pickarecipe.push.PushKeyManager
import com.pickel.pickarecipe.push.PushOwner
import com.pickel.pickarecipe.push.PushRegistrar
import com.pickel.pickarecipe.push.UnifiedPushDistributors
import com.pickel.pickarecipe.push.watchSessions
import com.pickel.pickarecipe.server.AndroidFlutterStore
import com.pickel.pickarecipe.server.FlutterServerImport
import com.pickel.pickarecipe.server.LegacyImport
import com.pickel.pickarecipe.server.PrefsImportLedger
import com.pickel.pickarecipe.server.ServerStore
import com.pickel.pickarecipe.server.appUserAgent
import com.pickel.pickarecipe.server.serverDataStore
import com.pickel.pickarecipe.session.LoadedProfiles
import com.pickel.pickarecipe.session.PrefsProfileLedger
import com.pickel.pickarecipe.session.ProfileJanitor
import com.pickel.pickarecipe.session.SessionAccess
import com.pickel.pickarecipe.session.SessionEnds
import com.pickel.pickarecipe.session.SessionManagerAccess
import com.pickel.pickarecipe.session.WebSessionHandoff
import com.pickel.pickarecipe.share.selectedSession
import com.pickel.pickarecipe.shopping.AppPrivateFile
import com.pickel.pickarecipe.shopping.HttpShoppingRemote
import com.pickel.pickarecipe.shopping.OfflineShopping
import com.pickel.pickarecipe.shopping.OfflineShoppingStore
import com.pickel.pickarecipe.shortcuts.AndroidShortcutSink
import com.pickel.pickarecipe.shortcuts.HttpCookLog
import com.pickel.pickarecipe.shortcuts.RecentShortcuts
import com.pickel.pickarecipe.shortcuts.ShortcutOwner
import com.pickel.pickarecipe.widget.ObservedShoppingFile
import com.pickel.pickarecipe.widget.Widgets
import java.io.File
import com.pickel.pickarecipe.session.deleteWebProfile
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
    private val pushScope = CoroutineScope(Dispatchers.IO + SupervisorJob())

    val userAgent = appUserAgent(BuildConfig.VERSION_CODE)
    val authApi: AuthTransport = AuthApi(userAgent, deviceLabel(Build.MANUFACTURER, Build.MODEL))
    /** P1-3c: per-account WebView profiles; retired ones are deleted at a later start, before anything loads them. */
    val profiles: ProfileJanitor = ProfileJanitor(
        PrefsProfileLedger(app),
        CoroutineScope(Dispatchers.Main + SupervisorJob()),
        io = Dispatchers.IO,
        main = Dispatchers.Main,
        loaded = LoadedProfiles::contains,
        delete = ::deleteWebProfile,
        keep = { sessionManager.state.value.session?.profile },
    ) { Log.w("WebProfiles", it) }

    val sessionManager = SessionManager(
        SessionStore.create(app, storeScope),
        PendingSignInStore.create(app, storeScope),
        authApi,
        PrefsSignOutNote(app),
        // A user sign-out, a server switch or a revoked device retires; an expiry keeps the profile for the account's return.
        profiles = profiles,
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

    /** One per process, so two launches never import at once. */
    val flutterImport: LegacyImport by lazy {
        FlutterServerImport(ServerStore(app.serverDataStore), AndroidFlutterStore(app), PrefsImportLedger(app))
    }

    /** P1-4e: accepted downloads outlive the activity that accepted them. */
    val downloads by lazy { DownloadSaver(app) }

    val session: SessionAccess = SessionManagerAccess(sessionManager, ::authorizedClient)


    /** One per process, so the 30 s re-handoff limit holds across activity restarts. */
    val sessionGate = WebSessionHandoff(session, lang = { AppLocales.forWeb().code }) // P1-9

    /** Feature wave 1: the home-screen widgets' redraws, in a scope of their own. */
    val widgets = Widgets(app, CoroutineScope(Dispatchers.Default + SupervisorJob()))

    /** P2-12: the last shopping list, for a cold start without network. Its writes redraw the shopping widget. */
    val offlineShopping = OfflineShopping(
        OfflineShoppingStore(ObservedShoppingFile(AppPrivateFile(File(app.filesDir, "offline/shopping.json")), widgets::shoppingChanged)),
        HttpShoppingRemote(::authorizedClient, userAgent),
        shoppingScope,
        signedInServer = { session.server },
        online = { !NetworkState.sample(app) },
    )

    /** PAR-059: the relay's token-ownership challenge, from the FCM service to the registration that waits. */
    val pushChallenges = ChallengeWaiter()

    /** P2-9: the one push subscription, for the signed-in session; FCM through the relay, or UnifiedPush. */
    val push: PushRegistrar by lazy {
        val plain = OkHttpClient.Builder().connectTimeout(10, TimeUnit.SECONDS).callTimeout(30, TimeUnit.SECONDS).build()
        val api = HttpPushApi(::authorizedClient, plain, userAgent)
        PushRegistrar(
            store = EncryptedPushStore.create(app, storeScope),
            api = api,
            relay = api,
            fcm = FirebaseTokens(app),
            distributors = UnifiedPushDistributors(app, pushKeys),
            relayOrigin = BuildConfig.PUSH_RELAY_ORIGIN,
            appId = BuildConfig.APPLICATION_ID,
            challenges = pushChallenges,
            owner = {
                sessionManager.state.value.let { state ->
                    val current = state.session?.takeIf { it.server == state.server }
                    PushOwner(current?.server, current?.profile, current?.pair?.accountId)
                }
            },
        )
    }

    /** PAR-059: the FCM service's token changes and challenges, handled off its one intent thread. */
    val fcmEvents by lazy { FcmEvents(pushScope, pushChallenges) { token -> pushSession()?.let { push.tokenChanged(token) } } }

    /** The UnifiedPush library reads this app's push keys through it. */
    val pushKeys by lazy { PushKeyManager { push } }

    /** P2-9: a push notice shows only while the session it was opened for is signed in. */
    val noticeGate = NoticeGate { sessionManager.state.value.takeIf { it.session != null && it.session.server == it.server }?.generation }

    /**
     * The signed-in session, for a push receiver. A process a push or a token change started
     * has run no startup, so the stored session is loaded here, for the saved server, as startup
     * would. Null when nobody is signed in or the disk can't be read.
     */
    suspend fun pushSession(): SessionSnapshot? {
        if (!sessionManager.loaded.value) {
            runCatching { selectedSession(sessionManager, ServerStore(app.serverDataStore)) }
                .onFailure { AppLog.w("Push", "could not load the stored session", it) }
        }
        return sessionManager.state.value.takeIf { it.session != null && it.session.server == it.server }
    }

    private val sessionEnds = SessionEnds()

    /**
     * Calls [listener] each time the signed-in session ends: a sign-out, an expiry or revocation,
     * a server switch, or a new sign-in over it (see `watchSessionEnds`). Never for the state the
     * process starts with, nor for a token rotation. One collector serves every listener, from
     * [startSessionEnds]; a listener runs on its coroutine, so it must not block, and launches any
     * suspending work in a scope of its own. A listener that throws is logged; the others still run.
     */
    fun onSessionEnded(listener: () -> Unit) {
        sessionEnds.add(listener)
    }

    /**
     * Calls [listener] each time a session starts (a sign-in, one over a held session, or the stored
     * one restored), after [onSessionEnded]'s listeners for the one it replaced. Same rules as
     * [onSessionEnded]; a token rotation is no start.
     */
    fun onSessionStarted(listener: () -> Unit) {
        sessionEnds.addStart(listener)
    }

    /** Starts the one collector behind [onSessionEnded]; PickARecipeApplication.onCreate calls it. */
    fun startSessionEnds() = sessionEnds.start(storeScope, sessionManager.state)

    private val shortcutSink by lazy { AndroidShortcutSink(app) }

    /** Feature wave 1: recently cooked recipes as launcher shortcuts, for the signed-in session. */
    val shortcuts by lazy {
        RecentShortcuts(
            HttpCookLog(::authorizedClient, userAgent),
            shortcutSink,
            storeScope,
            owner = {
                sessionManager.state.value.let { state ->
                    state.session?.takeIf { it.server == state.server }?.let { ShortcutOwner(it.server, it.pair.accountId, state.generation) }
                }
            },
            clock = SystemClock::elapsedRealtime,
        )
    }

    init {
        // Feature wave 1: no widget shows an ended session's data.
        onSessionEnded(widgets::sessionEnded)
        onSessionStarted(widgets::sessionStarted)
        // Feature wave 1: an ended session's recipe shortcuts go, pinned ones disabled.
        onSessionEnded { shortcuts.ended() }
        onSessionStarted { shortcuts.sessionStarted() } // a session's first recipe shortcuts, unthrottled
        storeScope.launch { shortcutSink.publishShare() }
        shoppingScope.launch { sessionManager.signedOut.collect { offlineShopping.signedOut(it.reason) } }
        // P2-9: an ended session's notices go; a session that starts pays the push deletes its account owes.
        storeScope.launch {
            watchSessions(
                sessionManager.state,
                ended = { noticeGate.ended { JobNotices.cancelAll(app) } },
                started = { storeScope.launch { runCatching { push.resume() }.onFailure { AppLog.w("Push", "could not resume", it) } } },
            )
        }
        (app as? Application)?.registerActivityLifecycleCallbacks(Foreground(offlineShopping::foregrounded))
        // The plan widget's refresh, on a start and when the app is left (an edit just made shows).
        (app as? Application)?.registerActivityLifecycleCallbacks(Foreground(widgets::foregrounded, left = widgets::backgrounded))
        (app as? Application)?.registerActivityLifecycleCallbacks(Foreground({ shortcuts.foregrounded() })) // recent-recipe shortcuts
    }
}

/**
 * Calls [started] whenever an activity of this process starts, and [left] when the last started
 * one stops for good (not a configuration change's recreation).
 */
private class Foreground(private val started: () -> Unit, private val left: () -> Unit = {}) : Application.ActivityLifecycleCallbacks {
    private var running = 0

    override fun onActivityStarted(activity: Activity) {
        running++
        started()
    }

    override fun onActivityStopped(activity: Activity) {
        running = (running - 1).coerceAtLeast(0)
        if (running == 0 && !activity.isChangingConfigurations) left()
    }

    override fun onActivityCreated(activity: Activity, savedInstanceState: Bundle?) = Unit

    override fun onActivityResumed(activity: Activity) = Unit

    override fun onActivityPaused(activity: Activity) = Unit

    override fun onActivitySaveInstanceState(activity: Activity, outState: Bundle) = Unit

    override fun onActivityDestroyed(activity: Activity) = Unit
}
