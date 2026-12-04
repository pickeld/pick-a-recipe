package com.pickel.pickarecipe.shortcuts

import android.content.Context
import android.content.Intent
import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.lifecycle.lifecycleScope
import com.pickel.pickarecipe.diagnostics.AppLog
import com.pickel.pickarecipe.launch.LaunchActivity
import com.pickel.pickarecipe.main.MainActivity
import com.pickel.pickarecipe.nav.feel.WebFeel
import com.pickel.pickarecipe.server.ServerStore
import com.pickel.pickarecipe.server.serverDataStore
import com.pickel.pickarecipe.timers.TimerTap
import java.io.IOException
import kotlinx.coroutines.launch

/**
 * A launcher shortcut's target: not exported, so only the system's shortcut launch reaches it,
 * in its own task (taskAffinity ""), so a static shortcut's CLEAR_TASK clears nothing of the app.
 * The path is checked against [ShortcutPaths] and handed to the shell as a push tap would be
 * ([TimerTap.Held], any content path): a running shell opens it, a cold start holds it through
 * LaunchActivity's server, session and handshake checks, and only on [server]'s shell.
 * A static shortcut opens on the saved server.
 */
class ShortcutActivity : ComponentActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        if (savedInstanceState != null) return finish()
        val path = ShortcutPaths.allowed(intent.getStringExtra(EXTRA_PATH))
        val pinned = intent.getStringExtra(EXTRA_SERVER)
        lifecycleScope.launch {
            val server = pinned ?: try {
                ServerStore(applicationContext.serverDataStore).read()
            } catch (e: IOException) {
                AppLog.w("Shortcuts", "could not read the saved server", e)
                null
            }
            startActivity(target(path, server))
            finish()
            WebFeel.noTransition(this@ShortcutActivity)
        }
    }

    private fun target(path: String?, server: String?): Intent {
        if (path == null || server == null) {
            // Nothing to open, or no server yet: the app as its launcher icon opens it.
            return packageManager.getLaunchIntentForPackage(packageName) ?: Intent(this, LaunchActivity::class.java)
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
        }
        return TimerTap.Held(path, server, any = true).into(
            Intent(this, MainActivity::class.java)
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_SINGLE_TOP or Intent.FLAG_ACTIVITY_CLEAR_TOP),
        )
    }

    companion object {
        /** Also the static shortcuts' `<extra>` name in res/xml/shortcuts.xml. */
        const val EXTRA_PATH = "com.pickel.pickarecipe.shortcuts.PATH"
        private const val EXTRA_SERVER = "com.pickel.pickarecipe.shortcuts.SERVER"

        /** A dynamic shortcut's intent: [path] on [server], or on the saved server when null. */
        fun intent(context: Context, path: String, server: String?): Intent = Intent(context, ShortcutActivity::class.java)
            .setAction(Intent.ACTION_VIEW)
            .putExtra(EXTRA_PATH, path)
            .apply { server?.let { putExtra(EXTRA_SERVER, it) } }
    }
}
