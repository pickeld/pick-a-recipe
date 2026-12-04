package com.pickel.pickarecipe.widget

import android.content.Context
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
import androidx.glance.action.clickable
import androidx.glance.appwidget.GlanceAppWidget
import androidx.glance.appwidget.GlanceAppWidgetReceiver
import androidx.glance.appwidget.action.actionStartActivity
import androidx.glance.appwidget.appWidgetBackground
import androidx.glance.appwidget.cornerRadius
import androidx.glance.appwidget.provideContent
import androidx.glance.background
import androidx.glance.layout.Column
import androidx.glance.layout.Spacer
import androidx.glance.layout.fillMaxSize
import androidx.glance.layout.fillMaxWidth
import androidx.glance.layout.height
import androidx.glance.layout.padding
import androidx.glance.text.FontWeight
import androidx.glance.text.Text
import androidx.glance.text.TextStyle
import androidx.work.Constraints
import androidx.work.CoroutineWorker
import androidx.work.ExistingPeriodicWorkPolicy
import androidx.work.ExistingWorkPolicy
import androidx.work.NetworkType
import androidx.work.OneTimeWorkRequestBuilder
import androidx.work.PeriodicWorkRequestBuilder
import androidx.work.WorkManager
import androidx.work.WorkerParameters
import com.pickel.pickarecipe.R
import com.pickel.pickarecipe.appGraph
import java.time.LocalDate
import java.util.concurrent.TimeUnit
import kotlinx.coroutines.flow.map

/** Feature wave 1: today's planned meals, from a per-account cache that [PlanRefresh] keeps fresh. */
class PlanWidget : GlanceAppWidget() {
    override suspend fun provideGlance(context: Context, id: GlanceId) {
        val widgets = context.appGraph.widgets
        val first = loadPlan(context)
        provideContent {
            val shown by remember { widgets.planChanges.map { loadPlan(context) } }.collectAsState(first)
            val locale by widgets.localeChanges.collectAsState()
            key(locale) { GlanceTheme(colors = WidgetColors) { PlanContent(shown) } }
        }
    }
}

class PlanWidgetReceiver : GlanceAppWidgetReceiver() {
    override val glanceAppWidget: GlanceAppWidget = PlanWidget()

    override fun onEnabled(context: Context) {
        super.onEnabled(context)
        PlanRefresh.schedule(context)
        PlanRefresh.now(context)
    }

    /** The last plan widget went: nothing is fetched for it any more. */
    override fun onDisabled(context: Context) {
        super.onDisabled(context)
        PlanRefresh.cancel(context)
    }
}

private data class PlanShown(val server: String?, val state: PlanWidgetState)

private suspend fun loadPlan(context: Context): PlanShown {
    val graph = context.appGraph
    val session = graph.pushSession()
    val server = session?.server
    return PlanShown(server, planWidgetState(server, session?.session?.pair?.accountId, graph.widgets.planCache.read(), LocalDate.now().toString()))
}

/** Every few hours on any network, and once on demand: [Widgets.refreshPlan]. */
object PlanRefresh {
    private const val PERIODIC = "widget-plan-periodic"
    private const val NOW = "widget-plan-now"
    private val online = Constraints.Builder().setRequiredNetworkType(NetworkType.CONNECTED).build()

    fun schedule(context: Context) {
        val request = PeriodicWorkRequestBuilder<PlanRefreshWorker>(3, TimeUnit.HOURS).setConstraints(online).build()
        WorkManager.getInstance(context).enqueueUniquePeriodicWork(PERIODIC, ExistingPeriodicWorkPolicy.KEEP, request)
    }

    /** A refresh in [delayMillis]; one already waiting is kept, and covers this ask too. */
    fun now(context: Context, delayMillis: Long = 0) {
        val request = OneTimeWorkRequestBuilder<PlanRefreshWorker>().setConstraints(online)
            .setInitialDelay(delayMillis.coerceAtLeast(0), TimeUnit.MILLISECONDS).build()
        WorkManager.getInstance(context).enqueueUniqueWork(NOW, ExistingWorkPolicy.KEEP, request)
    }

    fun cancel(context: Context) {
        WorkManager.getInstance(context).run {
            cancelUniqueWork(PERIODIC)
            cancelUniqueWork(NOW)
        }
    }
}

class PlanRefreshWorker(context: Context, params: WorkerParameters) : CoroutineWorker(context, params) {
    override suspend fun doWork(): Result {
        applicationContext.appGraph.widgets.refreshPlan()
        return Result.success()
    }
}

@Composable
private fun PlanContent(shown: PlanShown) {
    val context = LocalContext.current
    val planner = actionStartActivity(openAppIntent(context, shown.server, PLANNER_PATH))
    Column(
        GlanceModifier.fillMaxSize().appWidgetBackground().cornerRadius(16.dp)
            .background(GlanceTheme.colors.surface).padding(12.dp),
    ) {
        Text(
            context.getString(R.string.widget_plan_title),
            modifier = GlanceModifier.fillMaxWidth().clickable(planner),
            style = TextStyle(color = GlanceTheme.colors.primary, fontSize = 16.sp, fontWeight = FontWeight.Bold),
            maxLines = 1,
        )
        Spacer(GlanceModifier.height(6.dp))
        when (val state = shown.state) {
            PlanWidgetState.SignedOut -> WidgetMessage(context.getString(R.string.widget_plan_signed_out), planner)
            PlanWidgetState.NotLoaded -> WidgetMessage(context.getString(R.string.widget_plan_not_loaded), planner)
            PlanWidgetState.Empty -> WidgetMessage(context.getString(R.string.widget_plan_empty), planner)
            is PlanWidgetState.Meals -> state.rows.forEach { row ->
                Column(GlanceModifier.fillMaxWidth().padding(vertical = 3.dp).clickable(actionStartActivity(openAppIntent(context, shown.server, row.path)))) {
                    Text(context.getString(slotName(row.slot)), style = TextStyle(color = GlanceTheme.colors.onSurfaceVariant, fontSize = 12.sp), maxLines = 1)
                    Text(
                        row.title.ifEmpty { context.getString(R.string.widget_plan_untitled) },
                        style = TextStyle(color = GlanceTheme.colors.onSurface, fontSize = 15.sp, fontWeight = FontWeight.Medium),
                        maxLines = 2,
                    )
                }
            }
        }
    }
}

private fun slotName(slot: String): Int = when (slot) {
    "breakfast" -> R.string.widget_plan_breakfast
    "lunch" -> R.string.widget_plan_lunch
    "snack" -> R.string.widget_plan_snack
    else -> R.string.widget_plan_dinner
}
