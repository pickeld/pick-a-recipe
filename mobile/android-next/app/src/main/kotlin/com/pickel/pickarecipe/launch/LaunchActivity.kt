package com.pickel.pickarecipe.launch

import android.annotation.SuppressLint
import android.content.Context
import android.content.Intent
import android.os.Bundle
import android.os.SystemClock
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.activity.viewModels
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
import androidx.core.splashscreen.SplashScreen.Companion.installSplashScreen
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.viewmodel.initializer
import androidx.lifecycle.viewmodel.viewModelFactory
import com.pickel.pickarecipe.BuildConfig
import com.pickel.pickarecipe.R
import com.pickel.pickarecipe.main.MainActivity
import com.pickel.pickarecipe.nav.feel.SplashHold
import com.pickel.pickarecipe.nav.feel.WebFeel
import com.pickel.pickarecipe.nav.feel.keepSplash
import com.pickel.pickarecipe.server.HandshakeClient
import com.pickel.pickarecipe.server.ServerStore
import com.pickel.pickarecipe.server.appUserAgent
import com.pickel.pickarecipe.server.serverDataStore
import com.pickel.pickarecipe.ui.BlockingScreen
import com.pickel.pickarecipe.ui.ServerPickerScreen
import com.pickel.pickarecipe.ui.messages
import com.pickel.pickarecipe.ui.theme.PickARecipeTheme
import com.pickel.pickarecipe.webview.WebViewVersion

/** Owns startup: server choice and compatibility now, sign-in later, then hands off once. */
@SuppressLint("CustomSplashScreen") // Installs the system splash; draws none of its own.
class LaunchActivity : ComponentActivity() {
    private val viewModel: LaunchViewModel by viewModels {
        viewModelFactory {
            initializer {
                LaunchViewModel(
                    store = ServerStore(applicationContext.serverDataStore),
                    client = HandshakeClient(appUserAgent(BuildConfig.VERSION_CODE)),
                    webViewSupported = { WebViewVersion.isSupported(applicationContext) },
                    versionCode = BuildConfig.VERSION_CODE,
                    debug = BuildConfig.DEBUG,
                )
            }
        }
    }

    private var handedOff = false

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
        if (savedInstanceState == null && intent.getBooleanExtra(EXTRA_CHANGE_SERVER, false)) viewModel.changeServer()
        setContent {
            PickARecipeTheme {
                val state by viewModel.state.collectAsStateWithLifecycle()
                LaunchedEffect(state) { (state as? LaunchState.Ready)?.let { handOff(it.baseUrl) } }
                Surface(Modifier.fillMaxSize()) { LaunchContent(state) }
            }
        }
    }

    @Composable
    private fun LaunchContent(state: LaunchState) {
        when (state) {
            LaunchState.Reading, is LaunchState.Ready -> BlockingScreen(null, R.string.startup_reading, progress = true)
            LaunchState.Saving -> BlockingScreen(null, R.string.startup_saving, progress = true)
            is LaunchState.Checking -> BlockingScreen(null, R.string.startup_checking, progress = true, address = state.baseUrl) {
                OutlinedButton(viewModel::changeServer) { Text(stringResource(R.string.startup_change_server)) }
            }
            is LaunchState.Picker -> ServerPickerScreen(state.input, state.invalid, state.subPath, viewModel::submit)
            is LaunchState.Blocked -> {
                val (title, body) = state.reason.messages()
                BlockingScreen(title, body) {
                    if (state.reason == BlockReason.WebView) {
                        Button({ if (!WebViewVersion.openStorePage(this@LaunchActivity)) viewModel.playStoreUnavailable() }) {
                            Text(stringResource(R.string.startup_open_play))
                        }
                        if (state.playFailed) Text(stringResource(R.string.startup_open_play_failed))
                    }
                    OutlinedButton(viewModel::retry) { Text(stringResource(R.string.startup_retry)) }
                    if (state.reason.canChangeServer) {
                        OutlinedButton(viewModel::changeServer) { Text(stringResource(R.string.startup_change_server)) }
                    }
                }
            }
        }
    }

    private fun handOff(baseUrl: String) {
        if (handedOff) return
        handedOff = true
        if (intent.getBooleanExtra(EXTRA_SIGN_IN, false)) {
            // A compatible server is not a session: success waits for P1-2's native sign-in.
            setResult(RESULT_CANCELED, Intent().putExtra(EXTRA_SERVER, baseUrl))
        } else {
            // P1-4: one deadline for system splash and cover, so 4 s is never spent twice.
            val deadline = SplashHold.launch.handOffDeadline(SystemClock.elapsedRealtime())
            startActivity(MainActivity.intent(this, baseUrl, splashDeadline = deadline))
        }
        finish()
        WebFeel.noTransition(this) // P1-4: MainActivity's splash cover takes over in place.
    }

    companion object {
        private const val EXTRA_CHANGE_SERVER = "com.pickel.pickarecipe.extra.CHANGE_SERVER"
        private const val EXTRA_SIGN_IN = "com.pickel.pickarecipe.extra.SIGN_IN"

        /** The server picked in a flow started by [signInIntent]. */
        const val EXTRA_SERVER = "com.pickel.pickarecipe.extra.SERVER"

        /**
         * Sign-in over a running MainActivity; until P1-2's screens, the server
         * picker. RESULT_OK only once a web session really exists, so for now
         * always RESULT_CANCELED, with [EXTRA_SERVER] when a server was picked.
         */
        fun signInIntent(context: Context): Intent =
            changeServerIntent(context).putExtra(EXTRA_SIGN_IN, true)

        /** Opens the server picker instead of rechecking the saved server. */
        fun changeServerIntent(context: Context): Intent =
            Intent(context, LaunchActivity::class.java).putExtra(EXTRA_CHANGE_SERVER, true)
    }
}
