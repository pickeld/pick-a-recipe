package com.pickel.pickarecipe.widget

import android.content.Context
import android.content.Intent
import android.net.Uri
import android.os.SystemClock
import androidx.annotation.MainThread
import androidx.core.net.toUri
import androidx.glance.appwidget.GlanceAppWidget
import androidx.glance.appwidget.GlanceAppWidgetManager
import androidx.glance.appwidget.updateAll
import com.pickel.pickarecipe.appGraph
import com.pickel.pickarecipe.diagnostics.AppLog
import com.pickel.pickarecipe.launch.LaunchActivity
import com.pickel.pickarecipe.main.MainActivity
import com.pickel.pickarecipe.shopping.AppPrivateFile
import com.pickel.pickarecipe.shopping.Remote
import com.pickel.pickarecipe.shopping.ShoppingFile
import com.pickel.pickarecipe.timers.KitchenTimers
import com.pickel.pickarecipe.timers.TimerTap
import java.io.File
import java.io.IOException
import java.time.LocalDate
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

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

    private val timerTicks = MutableStateFlow(0L)
    val timerChanges: StateFlow<Long> = timerTicks.asStateFlow()
    private var timersWatched = false

    /** KitchenTimers' list changed (main thread). */
    fun timersChanged() {
        timerTicks.update { it + 1 }
        scope.launch { update(TimerWidget()) }
    }

    /** Main thread: redraws the timer widget on every saved timer change, from now on in this process. */
    @MainThread
    fun watchTimers() {
        if (timersWatched) return
        timersWatched = true
        KitchenTimers.store(app).listen { timersChanged() }
    }

    private val planTicks = MutableStateFlow(0L)
    val planChanges: StateFlow<Long> = planTicks.asStateFlow()

    /** Today's plan for the signed-in account; cleared with its session. */
    val planCache = PlanCache(AppPrivateFile(File(app.filesDir, "widgets/plan.json")))
    private val planRemote by lazy { PlanRemote(app.appGraph::authorizedClient, app.appGraph.userAgent) }

    @Volatile
    private var planAttempt: Long? = null

    /** When the last leave's refresh was set to run ([PlanThrottle.backgroundRunAt]). */
    @Volatile
    private var planLeaveRun: Long? = null

    private fun planChanged() {
        planTicks.update { it + 1 }
        scope.launch { update(PlanWidget()) }
    }

    /** Fetches today's plan for the signed-in session and saves it, unless the session ended meanwhile. */
    suspend fun refreshPlan() {
        val graph = app.appGraph
        val session = graph.pushSession() ?: return
        val server = session.server ?: return
        val since = planCache.epoch
        val day = LocalDate.now().toString()
        val fetched = planRemote.day(server, day) as? Remote.Ok ?: return
        if (graph.sessionManager.state.value.generation != session.generation) return
        val plan = CachedPlan(server, session.session?.pair?.accountId, day, System.currentTimeMillis(), fetched.value)
        val saved = try {
            planCache.save(since, plan)
        } catch (e: IOException) {
            AppLog.w("Widgets", "could not save the plan: ${e.javaClass.simpleName}")
            false
        }
        if (saved) planChanged()
    }

    /**
     * An activity started: with a plan widget placed and someone signed in, its refreshes run (at
     * most every 15 min). The work runs in order with [sessionEnded], so an end's cancel is never
     * followed by this start's schedule.
     */
    fun foregrounded() = inOrder { startPlanRefresh(leaving = false) }

    /**
     * The app's last activity stopped: a planner edit just made reaches the widget now, not at
     * the next start past the 15 min ([PlanThrottle]: at most once a minute). In order with
     * [sessionEnded] like [foregrounded].
     */
    fun backgrounded() = inOrder { startPlanRefresh(leaving = true) }

    /** Schedules the plan's refreshes for the session signed in now, unless it ends while the widgets are looked up. */
    private suspend fun startPlanRefresh(leaving: Boolean) {
        val sessions = app.appGraph.sessionManager
        val state = sessions.state.value
        if (state.session == null || state.session.server != state.server) return
        val now = SystemClock.elapsedRealtime() // in memory only; a clock change must not stall it
        val runAt = if (leaving) PlanThrottle.backgroundRunAt(planLeaveRun, now) else now
        if (!leaving && !PlanThrottle.foregroundDue(planAttempt, now)) return
        if (leaving) planLeaveRun = runAt
        planAttempt = runAt
        if (!placed(PlanWidget::class.java)) return
        if (sessions.state.value.generation != state.generation) return
        PlanRefresh.schedule(app)
        PlanRefresh.now(app, delayMillis = runAt - now)
    }

    /** Set once the stored session is loaded: a session start before that is the restore, which [refreshAll] covers. */
    @Volatile
    private var loaded = false

    /** Redraws the account's widgets from what is stored now: at startup, once the stored session is loaded. */
    fun refreshAll() {
        loaded = true
        shoppingChanged()
        planChanged()
    }

    /**
     * A session started (a sign-in, or one over a held session), after [sessionEnded] for the one
     * it replaced: the plan's refreshes run again, and today's plan is fetched at once. A session
     * hook listener: it returns at once, and the work runs in [scope] after the end's.
     */
    fun sessionStarted() {
        if (!loaded) return
        inOrder {
            planAttempt = null
            planLeaveRun = null
            startPlanRefresh(leaving = false)
        }
    }

    /**
     * At every process start, session or not: with a timer widget placed, it follows the timers
     * from now on, and is redrawn once for what changed before (an alarm that started this
     * process finishes its timer before this runs).
     */
    fun startTimers() {
        scope.launch {
            if (!placed(TimerWidget::class.java)) return@launch
            withContext(Dispatchers.Main) { watchTimers() }
            timersChanged()
        }
    }

    /**
     * A session ended: the plan cache goes and its refreshes stop until [sessionStarted], and the
     * shopping and plan widgets are redrawn signed out, all before any later session work runs.
     * A session hook listener: it returns at once, and the work runs in [scope]. Timers are the
     * device's, not the account's, as their notifications are.
     */
    fun sessionEnded() = inOrder {
        planAttempt = null
        planLeaveRun = null
        planCache.clear()
        PlanRefresh.cancel(app)
        shoppingTicks.update { it + 1 }
        planTicks.update { it + 1 }
        update(ShoppingWidget())
        update(PlanWidget())
    }

    private val localeTicks = MutableStateFlow(0L)

    /** Bumped when the system language changes: every widget composes again, so all its strings are read again. */
    val localeChanges: StateFlow<Long> = localeTicks.asStateFlow()

    /** The system language changed ([LocaleReceiver]): every widget is redrawn, signed-out and empty states too. */
    fun localeChanged(): Job {
        localeTicks.update { it + 1 }
        return scope.launch {
            update(ShoppingWidget())
            update(TimerWidget())
            update(PlanWidget())
        }
    }

    private suspend fun placed(widget: Class<out GlanceAppWidget>): Boolean =
        runCatching { GlanceAppWidgetManager(app).getGlanceIds(widget).isNotEmpty() }.getOrDefault(false)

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
