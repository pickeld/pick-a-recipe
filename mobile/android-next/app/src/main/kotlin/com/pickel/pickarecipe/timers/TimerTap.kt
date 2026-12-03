package com.pickel.pickarecipe.timers

import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.net.Uri
import androidx.core.net.toUri
import com.pickel.pickarecipe.main.MainActivity
import com.pickel.pickarecipe.web.pathUnder

/**
 * P2-7: a tap on a timer's notification brings the open shell forward and opens cook mode for
 * its recipe there, through the usual route and `navigate`. A shell that is not running starts
 * through LaunchActivity's checks and opens its home screen instead.
 */
object TimerTap {
    private const val EXTRA_PATH = "com.pickel.pickarecipe.timers.OPEN_PATH"
    private const val EXTRA_SERVER = "com.pickel.pickarecipe.timers.SERVER"
    private val RECIPE = Regex("/library/([^/]+)(?:/cook)?/?")

    /** Cook mode for a timer started on a recipe or its cook page; otherwise the page it started on. */
    fun openPath(server: String, pageUrl: String): String {
        val path = pathUnder(server, pageUrl).substringBefore('?')
        return RECIPE.matchEntire(path)?.let { "/library/${it.groupValues[1]}/cook" } ?: path
    }

    /** The path a tap opens in [server]'s shell, or null: not a timer tap, or another server's timer. */
    fun tapPath(path: String?, timerServer: String?, server: String): String? =
        path?.takeIf { timerServer == server && it.startsWith("/") && !it.startsWith("//") }

    fun path(intent: Intent?, server: String): String? =
        tapPath(intent?.getStringExtra(EXTRA_PATH), intent?.getStringExtra(EXTRA_SERVER), server)

    fun pending(context: Context, timer: KitchenTimer): PendingIntent = PendingIntent.getActivity(
        context,
        0,
        Intent(context, MainActivity::class.java)
            .setData("par-timer:${Uri.encode(timer.id)}".toUri())
            .addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP or Intent.FLAG_ACTIVITY_CLEAR_TOP)
            .putExtra(EXTRA_PATH, timer.openPath)
            .putExtra(EXTRA_SERVER, timer.server),
        PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
    )
}
