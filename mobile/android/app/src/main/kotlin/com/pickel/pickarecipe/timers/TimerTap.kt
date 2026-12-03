package com.pickel.pickarecipe.timers

import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.net.Uri
import androidx.core.net.toUri
import com.pickel.pickarecipe.launch.LaunchState
import com.pickel.pickarecipe.main.MainActivity
import com.pickel.pickarecipe.session.contentPathOf
import com.pickel.pickarecipe.session.isUnder
import com.pickel.pickarecipe.session.safeNext
import com.pickel.pickarecipe.web.pathUnder

/**
 * P2-7: a tap on a timer's notification brings the open shell forward and opens cook mode for
 * its recipe there, through the usual route and `navigate`. A shell that is not running hands
 * the tap to LaunchActivity as a [Held] target, which opens it once startup's server, session
 * and handshake checks pass. Only a cook path on the timer's own server ever opens.
 * P2-9: a push notification's tap rides the same way, marked [Held.any]: any content path
 * the server could also land a handoff on, on the push's own server.
 */
object TimerTap {
    private const val EXTRA_PATH = "com.pickel.pickarecipe.timers.OPEN_PATH"
    private const val EXTRA_SERVER = "com.pickel.pickarecipe.timers.SERVER"
    private const val EXTRA_ANY = "com.pickel.pickarecipe.timers.ANY_PATH"
    private val RECIPE = Regex("/library/([^/]+)(?:/cook)?/?")

    /** The cook route's shape, `/library/:recipeId/cook` in contracts/parity.yaml, with a plain id. */
    private val COOK = Regex("/library/[A-Za-z0-9_-]+/cook")

    /** Cook mode for a timer started on a recipe or its cook page; otherwise the page it started on. */
    fun openPath(server: String, pageUrl: String): String {
        val path = pathUnder(server, pageUrl).substringBefore('?')
        return RECIPE.matchEntire(path)?.let { "/library/${it.groupValues[1]}/cook" } ?: path
    }

    /** [path] when it is an internal, same-origin cook path a handoff could also land on; otherwise null. */
    fun cookPath(path: String?): String? = path?.takeIf { COOK.matches(it) && safeNext(it) == it }

    /** [path] when it is an internal, same-origin content path a handoff could also land on; otherwise null. */
    fun contentPath(path: String?): String? = path?.takeIf { it.startsWith("/") && safeNext(it) == it }

    /**
     * The path a tap opens in [server]'s shell, or null: not a timer tap, another server's tap, or not
     * a cook path ([any]: not a content path).
     */
    fun tapPath(path: String?, timerServer: String?, server: String, any: Boolean = false): String? =
        (if (any) contentPath(path) else cookPath(path))?.takeIf { timerServer == server }

    fun path(intent: Intent?, server: String): String? = held(intent)?.at(server)

    /** A tap's raw extras, unchecked until [Held.at] knows the server startup lands on. */
    data class Held(val path: String?, val server: String?, val any: Boolean = false) {
        fun at(server: String): String? = tapPath(path, this.server, server, any)

        /** Held until the gate opens: nothing before startup is [LaunchState.Ready], then the cook path on its server. */
        fun release(state: LaunchState): String? = (state as? LaunchState.Ready)?.let { at(it.baseUrl) }

        fun into(intent: Intent): Intent = intent.putExtra(EXTRA_PATH, path).putExtra(EXTRA_SERVER, server).putExtra(EXTRA_ANY, any)
    }

    /**
     * In the shell, the held cook path waits for the first screen's load to land on a content page
     * of [server]: past the `/auth/app-session` handoff, so the cookie is set, and not on `/login`.
     */
    class HeldOpen(path: String) {
        private var path: String? = path

        /** PAR-070: the path still waiting, for the shell to keep across a recreation. */
        val pending: String? get() = path

        /** The path to open now, once; null until a main-frame load finished [ok] on content. */
        fun take(server: String, finishedUrl: String, ok: Boolean): String? {
            val held = path ?: return null
            val landed = contentPathOf(server, finishedUrl)?.takeIf { ok } ?: return null
            if (landed.isUnder("/auth") || landed.isUnder("/login")) return null
            path = null
            return held
        }
    }

    /** The timer tap [intent] carries, if any. */
    fun held(intent: Intent?): Held? =
        intent?.getStringExtra(EXTRA_PATH)?.let { Held(it, intent.getStringExtra(EXTRA_SERVER), intent.getBooleanExtra(EXTRA_ANY, false)) }

    /** P2-9: a push notification's tap, one per [tag] so each opens its own path. */
    fun pending(context: Context, server: String, path: String, tag: String): PendingIntent = PendingIntent.getActivity(
        context,
        0,
        Held(path, server, any = true).into(
            Intent(context, MainActivity::class.java)
                .setData("par-push:${Uri.encode(tag)}".toUri())
                .addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP or Intent.FLAG_ACTIVITY_CLEAR_TOP),
        ),
        PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
    )

    /** The tap itself: also what the ring screen starts once the lock screen is out of the way. */
    fun intent(context: Context, timer: KitchenTimer): Intent = Intent(context, MainActivity::class.java)
        .setData("par-timer:${Uri.encode(timer.id)}".toUri())
        .addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP or Intent.FLAG_ACTIVITY_CLEAR_TOP)
        .putExtra(EXTRA_PATH, timer.openPath)
        .putExtra(EXTRA_SERVER, timer.server)

    fun pending(context: Context, timer: KitchenTimer): PendingIntent = PendingIntent.getActivity(
        context,
        0,
        intent(context, timer),
        PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
    )
}
