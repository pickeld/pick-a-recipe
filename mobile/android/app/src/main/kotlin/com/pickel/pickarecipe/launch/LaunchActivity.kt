package com.pickel.pickarecipe.launch

import android.annotation.SuppressLint
import android.content.ActivityNotFoundException
import android.content.Context
import android.content.Intent
import android.os.Bundle
import android.os.SystemClock
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.activity.viewModels
import androidx.appcompat.app.AppCompatActivity
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.material3.Button
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.res.stringResource
import androidx.core.net.toUri
import androidx.core.splashscreen.SplashScreen.Companion.installSplashScreen
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.lifecycleScope
import androidx.lifecycle.repeatOnLifecycle
import androidx.lifecycle.viewmodel.initializer
import androidx.lifecycle.viewmodel.viewModelFactory
import com.pickel.pickarecipe.BuildConfig
import com.pickel.pickarecipe.R
import com.pickel.pickarecipe.update.AppUpdateLink
import com.pickel.pickarecipe.appGraph
import com.pickel.pickarecipe.auth.BrowserSignInLauncher
import com.pickel.pickarecipe.main.MainActivity
import com.pickel.pickarecipe.nav.feel.SplashHold
import com.pickel.pickarecipe.nav.feel.WebFeel
import com.pickel.pickarecipe.nav.feel.keepSplash
import com.pickel.pickarecipe.server.HandshakeClient
import com.pickel.pickarecipe.server.ServerStore
import com.pickel.pickarecipe.server.serverDataStore
import com.pickel.pickarecipe.shopping.OfflineShoppingGate
import com.pickel.pickarecipe.shopping.UnsyncedWarning
import com.pickel.pickarecipe.timers.TimerTap
import com.pickel.pickarecipe.ui.BlockingScreen
import com.pickel.pickarecipe.ui.ServerPickerScreen
import com.pickel.pickarecipe.ui.SignInScreen
import com.pickel.pickarecipe.ui.messages
import com.pickel.pickarecipe.ui.theme.PickARecipeTheme
import com.pickel.pickarecipe.update.SessionUpdates
import com.pickel.pickarecipe.webview.WebViewVersion
import java.util.UUID
import kotlinx.coroutines.launch

/** Owns startup: server choice, compatibility and sign-in, then hands off once. */
@SuppressLint("CustomSplashScreen") // Installs the system splash; draws none of its own.
class LaunchActivity : AppCompatActivity() {
    private val viewModel: LaunchViewModel by viewModels {
        viewModelFactory {
            initializer {
                val graph = applicationContext.appGraph
                LaunchViewModel(
                    store = ServerStore(applicationContext.serverDataStore),
                    client = HandshakeClient(graph.userAgent),
                    sessions = graph.sessionManager,
                    auth = graph.authApi,
                    authorized = graph.authorizedClient(),
                    webViewSupported = { WebViewVersion.isSupported(applicationContext) },
                    versionCode = BuildConfig.VERSION_CODE,
                    debug = BuildConfig.DEBUG,
                    entry = entryOf(intent),
                    onReady = graph.offlineShopping::ready,
                    signOutGuard = graph.offlineShopping,
                    legacy = graph.flutterImport,
                    // A sign-in over the running Main keeps its pages, so their build and offers stay.
                    onCompatible = { server, handshake -> SessionUpdates.started(server, handshake, keepPages = signInMode) },
                    // P2-9: the server stops pushing to this device before the session ends.
                    beforeSignOut = { runCatching { graph.push.leaving() } },
                )
            }
        }
    }

    private var handedOff = false
    private lateinit var browser: BrowserSignInLauncher

    /** P2-7: a timer tap from a cold start, held in the intent until the gate opens; only from this process. */
    private val heldTap by lazy { TimerTap.held(intent)?.takeIf { trusted(intent) } }

    /** Started by [signInIntent] over a running Main: answers it instead of starting another Main. */
    // Sign-in mode needs this app's own start-for-result, not the process token: the
    // system keeps callingActivity across process death and no other app can forge it,
    // so a recreated sign-in still returns its result to Main instead of starting a second one.
    private val signInMode by lazy {
        callingActivity?.packageName == packageName && intent.getBooleanExtra(EXTRA_SIGN_IN, false)
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        // P1-4 splash: held while startup has nothing to show, 4 s at most.
        // A recreated activity keeps its launch's budget; a new launch starts its own.
        val now = SystemClock.elapsedRealtime()
        if (savedInstanceState == null) SplashHold.launch.restart(now) else SplashHold.launch.start(now)
        installSplashScreen().setKeepOnScreenCondition {
            keepSplash(viewModel.state.value, SplashHold.launch, SystemClock.elapsedRealtime())
        }
        enableEdgeToEdge()
        super.onCreate(savedInstanceState)
        // After super.onCreate, before the activity starts: it registers the Auth Tab result launcher.
        browser = BrowserSignInLauncher(this, viewModel::browserReturned)
        browser.callbackFrom(intent)?.let(viewModel::callbackArrived)
        lifecycleScope.launch {
            repeatOnLifecycle(Lifecycle.State.STARTED) {
                viewModel.browserEffects.collect { effect ->
                    when (effect) {
                        is BrowserEffect.Open -> if (!browser.launch(effect.request.url)) viewModel.browserLaunchFailed(effect.request)
                        is BrowserEffect.Handled -> browser.callbackHandled(effect.claimed)
                    }
                }
            }
        }
        setContent {
            PickARecipeTheme {
                val state by viewModel.state.collectAsStateWithLifecycle()
                LaunchedEffect(state) { (state as? LaunchState.Ready)?.let { handOff(it.baseUrl, heldTap?.release(it)) } }
                Surface(Modifier.fillMaxSize()) {
                    // P2-12: an unreachable server shows the last shopping list instead, if there is one.
                    OfflineShoppingGate(appGraph.offlineShopping, state, viewModel::retry) { LaunchContent(state) }
                }
            }
        }
    }

    /** A callback AuthRedirectActivity forwarded to this running activity; onResume follows. */
    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        browser.callbackFrom(intent)?.let(viewModel::callbackArrived)
    }

    @Composable
    private fun LaunchContent(state: LaunchState) {
        when (state) {
            LaunchState.Reading, is LaunchState.Ready -> BlockingScreen(null, R.string.startup_reading, progress = true)
            LaunchState.Saving -> BlockingScreen(null, R.string.startup_saving, progress = true)
            is LaunchState.Working -> BlockingScreen(
                null,
                if (state.signingOut) R.string.auth_signing_out else R.string.auth_verifying_session,
                progress = true,
            )
            is LaunchState.Checking -> BlockingScreen(null, R.string.startup_checking, progress = true, address = state.baseUrl) {
                OutlinedButton(viewModel::changeServer) { Text(stringResource(R.string.startup_change_server)) }
            }
            is LaunchState.Picker -> ServerPickerScreen(
                state.input,
                state.invalid,
                state.subPath,
                viewModel::submit,
                onCancel = if (state.canCancel) viewModel::cancelServerChange else null,
            )
            is LaunchState.ConfirmServerChange ->
                BlockingScreen(R.string.auth_confirm_server_title, R.string.auth_confirm_server_body, address = state.to) {
                    if (state.unsynced > 0) UnsyncedWarning(state.unsynced)
                    Button(viewModel::confirmServerChange) { Text(stringResource(R.string.startup_change_server)) }
                    OutlinedButton(viewModel::cancelServerChange) { Text(stringResource(R.string.auth_cancel)) }
                }
            is LaunchState.ConfirmSignOut ->
                BlockingScreen(R.string.shopping_unsynced_sign_out_title, R.string.more_sign_out_confirm_body) {
                    UnsyncedWarning(state.unsynced)
                    Button(viewModel::confirmSignOut) { Text(stringResource(R.string.more_sign_out)) }
                    OutlinedButton(viewModel::cancelSignOut) { Text(stringResource(R.string.auth_cancel)) }
                }
            is LaunchState.SignIn -> SignInScreen(
                state,
                viewModel.autofill,
                onSubmit = viewModel::submitPassword,
                onRetry = viewModel::retry,
                onOpenSetup = { openSetup(state.baseUrl) },
                onChangeServer = viewModel::changeServer,
                onSso = viewModel::startSso,
                onDismissNote = viewModel::dismissUpgradeNote,
            )
            is LaunchState.Browser -> BlockingScreen(
                null,
                if (state.waiting) R.string.auth_browser_waiting else R.string.auth_browser_preparing,
                progress = true,
                address = state.baseUrl,
            ) {
                OutlinedButton(viewModel::cancelSso) { Text(stringResource(R.string.auth_cancel)) }
            }
            is LaunchState.Blocked -> {
                val (title, body) = state.reason.messages()
                BlockingScreen(title, body) {
                    if (state.reason == BlockReason.WebView) {
                        Button({ if (!WebViewVersion.openStorePage(this@LaunchActivity)) viewModel.playStoreUnavailable() }) {
                            Text(stringResource(R.string.startup_open_play))
                        }
                        if (state.playFailed) Text(stringResource(R.string.startup_open_play_failed))
                    }
                    // P3-2: a server whose min_app_build is above this build. The Play listing, or the latest release.
                    if (state.reason == BlockReason.UpdateApp) {
                        Button({ AppUpdateLink.open(this@LaunchActivity) }) { Text(stringResource(R.string.startup_get_update)) }
                    }
                    OutlinedButton(viewModel::retry) { Text(stringResource(R.string.startup_retry)) }
                    if (state.reason.canChangeServer) {
                        OutlinedButton(viewModel::changeServer) { Text(stringResource(R.string.startup_change_server)) }
                    }
                }
            }
        }
    }

    /** A 409 `setup_required`: the checked server's own setup page, in the browser. */
    private fun openSetup(baseUrl: String) {
        try {
            startActivity(Intent(Intent.ACTION_VIEW, "$baseUrl/setup".toUri()).addCategory(Intent.CATEGORY_BROWSABLE))
        } catch (e: ActivityNotFoundException) {
            viewModel.setupOpenFailed()
        }
    }

    private fun handOff(baseUrl: String, openPath: String?) {
        if (handedOff) return
        handedOff = true
        if (signInMode) {
            // A native session is not yet a web session: RESULT_OK waits for the web handoff.
            setResult(RESULT_CANCELED, Intent().putExtra(EXTRA_SERVER, baseUrl))
        } else {
            // P1-4: one deadline for system splash and cover, so 4 s is never spent twice.
            val deadline = SplashHold.launch.handOffDeadline(SystemClock.elapsedRealtime())
            startActivity(MainActivity.intent(this, baseUrl, splashDeadline = deadline, openPath = openPath))
        }
        finish()
        WebFeel.noTransition(this) // P1-4: MainActivity's splash cover takes over in place.
    }

    companion object {
        private const val EXTRA_ENTRY = "com.pickel.pickarecipe.extra.LAUNCH_ENTRY"
        private const val EXTRA_TOKEN = "com.pickel.pickarecipe.extra.LAUNCH_TOKEN"
        private const val EXTRA_SIGN_IN = "com.pickel.pickarecipe.extra.SIGN_IN"

        /** The server picked in a flow started by [signInIntent]. */
        const val EXTRA_SERVER = "com.pickel.pickarecipe.extra.SERVER"

        // This activity is exported: only an intent built in this process may sign out,
        // open the picker or answer a sign-in with the saved server.
        private val token = UUID.randomUUID().toString()

        /** For Main's Sign out: ends the session, then shows sign-in. Clears the task, so Back can't reach a stale Main. */
        fun signOutIntent(context: Context): Intent = entryIntent(context, LaunchEntry.SignOut)

        /** For Main's Change server: the picker, whose Cancel rechecks the saved server without signing out. */
        fun changeServerIntent(context: Context): Intent = entryIntent(context, LaunchEntry.ChangeServer)

        /**
         * Sign-in over a running MainActivity, for a result: the saved server's
         * restore or sign-in, whose Change server can pick another. Keeps the task,
         * so Main gets the answer. RESULT_OK only once a web session really exists,
         * so for now always RESULT_CANCELED, with [EXTRA_SERVER] once a server passed.
         */
        fun signInIntent(context: Context): Intent = Intent(context, LaunchActivity::class.java)
            .putExtra(EXTRA_ENTRY, LaunchEntry.Start.name)
            .putExtra(EXTRA_TOKEN, token)
            .putExtra(EXTRA_SIGN_IN, true)

        /** A plain start from MainActivity without a server, carrying a cold-start timer tap ([TimerTap.Held]) if any. */
        fun startIntent(context: Context, tap: TimerTap.Held?): Intent {
            val intent = Intent(context, LaunchActivity::class.java)
            return if (tap == null) intent else tap.into(intent.putExtra(EXTRA_TOKEN, token))
        }

        fun signOut(context: Context) = context.startActivity(signOutIntent(context))

        fun changeServer(context: Context) = context.startActivity(changeServerIntent(context))

        private fun entryIntent(context: Context, entry: LaunchEntry) = Intent(context, LaunchActivity::class.java)
            .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TASK)
            .putExtra(EXTRA_ENTRY, entry.name)
            .putExtra(EXTRA_TOKEN, token)

        private fun trusted(intent: Intent?) = intent?.getStringExtra(EXTRA_TOKEN) == token

        private fun entryOf(intent: Intent?): LaunchEntry {
            if (intent == null || !trusted(intent)) return LaunchEntry.Start
            return LaunchEntry.entries.firstOrNull { it.name == intent.getStringExtra(EXTRA_ENTRY) } ?: LaunchEntry.Start
        }
    }
}
