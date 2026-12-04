package com.pickel.pickarecipe.widget

import android.content.Context
import android.content.Intent
import android.net.Uri
import androidx.core.net.toUri
import androidx.glance.appwidget.GlanceAppWidget
import androidx.glance.appwidget.updateAll
import com.pickel.pickarecipe.diagnostics.AppLog
import com.pickel.pickarecipe.launch.LaunchActivity
import com.pickel.pickarecipe.main.MainActivity
import com.pickel.pickarecipe.shopping.ShoppingFile
import com.pickel.pickarecipe.timers.TimerTap
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch

/**
 * The home-screen widgets' redraws. A widget keeps no data of its own (no Glance state): each
 * draw reads the session and the app's stores as they are now, so a redraw after a session end
 * shows the signed-out state and nothing else. A widget on screen redraws when its source
 * changes ([shoppingChanges]); one that is not running is redrawn by [GlanceAppWidget.updateAll].
 * Nothing polls.
 */
class Widgets(private val app: Context, private val scope: CoroutineScope) {
    private val shoppingTicks = MutableStateFlow(0L)

    /** Bumped whenever the shopping widget must read its source again. */
    val shoppingChanges: StateFlow<Long> = shoppingTicks.asStateFlow()

    /** The offline shopping copy changed on disk. */
    fun shoppingChanged() {
        shoppingTicks.update { it + 1 }
        scope.launch { update(ShoppingWidget()) }
    }

    /** Redraws every widget from what is stored now: at startup, once the stored session is loaded. */
    fun refreshAll() = shoppingChanged()

    /**
     * A session ended: every widget is redrawn signed out, before any later session work runs.
     * A session hook listener, so it returns at once and the redraws run in [scope].
     */
    fun sessionEnded() = inOrder {
        shoppingTicks.update { it + 1 }
        update(ShoppingWidget())
    }

    /** Session work, run one at a time in the order it was asked for: an end's redraws finish before a later start's work begins. */
    private val sessionWork = Channel<suspend () -> Unit>(Channel.UNLIMITED)

    init {
        scope.launch {
            for (work in sessionWork) {
                try {
                    work()
                } catch (e: CancellationException) {
                    throw e
                } catch (e: Exception) {
                    AppLog.w("Widgets", "session work failed", e)
                }
            }
        }
    }

    private fun inOrder(work: suspend () -> Unit) {
        sessionWork.trySend(work)
    }

    private suspend fun update(widget: GlanceAppWidget) {
        try {
            widget.updateAll(app)
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            AppLog.w("Widgets", "could not update ${widget.javaClass.simpleName}", e)
        }
    }
}

/** [file], calling [changed] after every write or delete: how the shopping widget observes the offline store. */
class ObservedShoppingFile(private val file: ShoppingFile, private val changed: () -> Unit) : ShoppingFile {
    override fun read(): String? = file.read()

    override fun write(text: String) {
        file.write(text)
        changed()
    }

    override fun delete() {
        file.delete()
        changed()
    }
}

/**
 * A widget tap: [path] in [server]'s shell, as a push notification's tap opens one (TimerTap's
 * held path, checked against the server startup lands on), or a plain start when signed out.
 */
internal fun openAppIntent(context: Context, server: String?, path: String): Intent =
    if (server == null) {
        Intent(context, LaunchActivity::class.java)
    } else {
        TimerTap.Held(path, server, any = true).into(
            Intent(context, MainActivity::class.java)
                .setData("par-widget:${Uri.encode(path)}".toUri())
                .addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP or Intent.FLAG_ACTIVITY_CLEAR_TOP),
        )
    }
