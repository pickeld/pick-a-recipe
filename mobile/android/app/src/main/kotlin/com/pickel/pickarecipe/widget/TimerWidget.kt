package com.pickel.pickarecipe.widget

import android.content.Context
import android.os.SystemClock
import android.text.format.DateUtils
import android.widget.RemoteViews
import androidx.compose.runtime.Composable
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.key
import androidx.compose.runtime.remember
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.glance.GlanceId
import androidx.glance.GlanceModifier
import androidx.glance.GlanceTheme
import androidx.glance.LocalContext
import androidx.glance.action.ActionParameters
import androidx.glance.action.actionParametersOf
import androidx.glance.action.clickable
import androidx.glance.appwidget.AndroidRemoteViews
import androidx.glance.appwidget.GlanceAppWidget
import androidx.glance.appwidget.GlanceAppWidgetReceiver
import androidx.glance.appwidget.action.ActionCallback
import androidx.glance.appwidget.action.actionRunCallback
import androidx.glance.appwidget.action.actionStartActivity
import androidx.glance.appwidget.appWidgetBackground
import androidx.glance.appwidget.cornerRadius
import androidx.glance.appwidget.provideContent
import androidx.glance.background
import androidx.glance.layout.Alignment
import androidx.glance.layout.Column
import androidx.glance.layout.Row
import androidx.glance.layout.Spacer
import androidx.glance.layout.fillMaxSize
import androidx.glance.layout.fillMaxWidth
import androidx.glance.layout.height
import androidx.glance.layout.padding
import androidx.glance.layout.width
import androidx.glance.text.FontWeight
import androidx.glance.text.Text
import androidx.glance.text.TextStyle
import com.pickel.pickarecipe.R
import com.pickel.pickarecipe.appGraph
import com.pickel.pickarecipe.timers.KitchenTimers
import com.pickel.pickarecipe.timers.TimerTap
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.flow.map
import kotlinx.coroutines.withContext

/**
 * Feature wave 1: the running kitchen timers. The countdown is a RemoteViews Chronometer, which
 * the launcher ticks every second on its own; the widget redraws only when the timer list
 * changes (a start, pause, stop, or the end KitchenTimers' alarm finishes).
 */
class TimerWidget : GlanceAppWidget() {
    override suspend fun provideGlance(context: Context, id: GlanceId) {
        val widgets = context.appGraph.widgets
        val first = loadTimers(context)
        provideContent {
            val state by remember { widgets.timerChanges.map { loadTimers(context) } }.collectAsState(first)
            val locale by widgets.localeChanges.collectAsState()
            key(locale) { GlanceTheme(colors = WidgetColors) { TimerContent(state) } }
        }
    }
}

class TimerWidgetReceiver : GlanceAppWidgetReceiver() {
    override val glanceAppWidget: GlanceAppWidget = TimerWidget()
}

/** KitchenTimers is main-thread only. */
private suspend fun loadTimers(context: Context): TimerWidgetState = withContext(Dispatchers.Main) {
    context.appGraph.widgets.watchTimers()
    timerWidgetState(KitchenTimers.state(context), System.currentTimeMillis())
}

private val TimerId = ActionParameters.Key<String>("timer_id")
private val Stop = ActionParameters.Key<Boolean>("stop")

/** Pause, resume or stop, through the bridge's own command path; the saved change redraws the widget. */
class TimerWidgetAction : ActionCallback {
    override suspend fun onAction(context: Context, glanceId: GlanceId, parameters: ActionParameters) {
        val id = parameters[TimerId] ?: return
        val stop = parameters[Stop] ?: false
        withContext(Dispatchers.Main) {
            KitchenTimers.command(context) { state, now -> if (stop) state.remove(id) else state.toggle(id, now) }
        }
    }
}

@Composable
private fun TimerContent(state: TimerWidgetState) {
    val context = LocalContext.current
    Column(
        GlanceModifier.fillMaxSize().appWidgetBackground().cornerRadius(16.dp)
            .background(GlanceTheme.colors.surface).padding(12.dp),
    ) {
        Text(
            context.getString(R.string.widget_timer_title),
            style = TextStyle(color = GlanceTheme.colors.primary, fontSize = 16.sp, fontWeight = FontWeight.Bold),
            maxLines = 1,
        )
        Spacer(GlanceModifier.height(6.dp))
        if (state.rows.isEmpty()) {
            Text(context.getString(R.string.widget_timer_empty), style = TextStyle(color = GlanceTheme.colors.onSurfaceVariant, fontSize = 14.sp))
        }
        state.rows.forEach { TimerRowView(it) }
        if (state.more > 0) {
            Text(context.resources.getQuantityString(R.plurals.widget_timer_more, state.more, state.more), style = TextStyle(color = GlanceTheme.colors.onSurfaceVariant, fontSize = 13.sp))
        }
    }
}

@Composable
private fun TimerRowView(row: TimerRow) {
    val context = LocalContext.current
    val muted = TextStyle(color = GlanceTheme.colors.onSurfaceVariant, fontSize = 13.sp)
    Row(GlanceModifier.fillMaxWidth().padding(vertical = 4.dp), verticalAlignment = Alignment.CenterVertically) {
        // The notification's tap: cook mode for the timer's recipe, on its own server.
        Column(GlanceModifier.defaultWeight().clickable(actionStartActivity(TimerTap.intent(context, row.timer)))) {
            Text(row.label.ifEmpty { context.getString(R.string.widget_timer_untitled) }, style = muted, maxLines = 1)
            when (val status = row.status) {
                TimerStatus.Done -> Text(
                    context.getString(R.string.widget_timer_done),
                    style = TextStyle(color = GlanceTheme.colors.primary, fontSize = 18.sp, fontWeight = FontWeight.Bold),
                )
                is TimerStatus.Running -> Countdown(status.endsAt - System.currentTimeMillis())
                // Plain text, not a stopped Chronometer: the launcher re-applies cached views (rotation,
                // theme, restart), and a stopped Chronometer then shows its base minus the new now.
                is TimerStatus.Paused -> Text(
                    DateUtils.formatElapsedTime((status.leftMillis.coerceAtLeast(0) + 999) / 1000),
                    style = TextStyle(color = GlanceTheme.colors.onSurface, fontSize = 18.sp, fontWeight = FontWeight.Bold),
                    maxLines = 1,
                )
            }
        }
        if (row.status != TimerStatus.Done) {
            val resume = row.status is TimerStatus.Paused
            Button(context.getString(if (resume) R.string.widget_timer_resume else R.string.widget_timer_pause), row.id, stop = false)
            Spacer(GlanceModifier.width(8.dp))
        }
        Button(context.getString(R.string.widget_timer_stop), row.id, stop = true)
    }
}

/**
 * A running Chronometer counting down [leftMillis] from now; the launcher ticks it. Its colour is
 * the layout's `@color/widget_countdown`, which follows day/night in the launcher as Glance's do.
 */
@Composable
private fun Countdown(leftMillis: Long) {
    val context = LocalContext.current
    val views = RemoteViews(context.packageName, R.layout.widget_timer_countdown).apply {
        setChronometer(R.id.widget_timer_countdown, SystemClock.elapsedRealtime() + leftMillis, null, true)
        setChronometerCountDown(R.id.widget_timer_countdown, true)
    }
    AndroidRemoteViews(views)
}

@Composable
private fun Button(label: String, id: String, stop: Boolean) {
    Text(
        label,
        modifier = GlanceModifier.cornerRadius(12.dp).background(GlanceTheme.colors.secondaryContainer)
            .clickable(actionRunCallback<TimerWidgetAction>(actionParametersOf(TimerId to id, Stop to stop)))
            .padding(horizontal = 10.dp, vertical = 6.dp),
        style = TextStyle(color = GlanceTheme.colors.onSecondaryContainer, fontSize = 13.sp, fontWeight = FontWeight.Medium),
        maxLines = 1,
    )
}
