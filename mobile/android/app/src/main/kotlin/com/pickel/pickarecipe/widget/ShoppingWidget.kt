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
import androidx.glance.action.Action
import androidx.glance.action.ActionParameters
import androidx.glance.action.actionParametersOf
import androidx.glance.action.clickable
import androidx.glance.appwidget.CheckBox
import androidx.glance.appwidget.GlanceAppWidget
import androidx.glance.appwidget.GlanceAppWidgetReceiver
import androidx.glance.appwidget.action.ActionCallback
import androidx.glance.appwidget.action.actionRunCallback
import androidx.glance.appwidget.action.actionStartActivity
import androidx.glance.appwidget.appWidgetBackground
import androidx.glance.appwidget.cornerRadius
import androidx.glance.appwidget.lazy.LazyColumn
import androidx.glance.appwidget.lazy.items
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
import androidx.glance.material3.ColorProviders
import androidx.glance.text.FontWeight
import androidx.glance.text.Text
import androidx.glance.text.TextDecoration
import androidx.glance.text.TextStyle
import com.pickel.pickarecipe.R
import com.pickel.pickarecipe.appGraph
import com.pickel.pickarecipe.shopping.Toggled
import com.pickel.pickarecipe.ui.theme.DarkColors
import com.pickel.pickarecipe.ui.theme.LightColors
import kotlinx.coroutines.flow.map

/** The web's shopping route (contracts/parity.yaml). */
internal const val SHOPPING_PATH = "/shopping"

internal val WidgetColors = ColorProviders(light = LightColors, dark = DarkColors)

/** The state and the server it was read for; the header's tap opens that server's shopping page. */
internal data class ShoppingShown(val server: String?, val state: ShoppingWidgetState)

/**
 * Feature wave 1: the shopping list on the home screen, from the P2-12 offline copy. A tap on an
 * item checks it off through the offline screen's own path (queued, then sent); a tap on the
 * header opens the shopping tab.
 */
class ShoppingWidget : GlanceAppWidget() {
    override suspend fun provideGlance(context: Context, id: GlanceId) {
        val widgets = context.appGraph.widgets
        val changes = widgets.shoppingChanges
        val first = loadShopping(context)
        provideContent {
            val shown by remember { changes.map { loadShopping(context) } }.collectAsState(first)
            val open = actionStartActivity(openAppIntent(context, shown.server, SHOPPING_PATH))
            val locale by widgets.localeChanges.collectAsState()
            key(locale) {
                GlanceTheme(colors = WidgetColors) { ShoppingContent(shown.state, open) { res, args -> context.getString(res, *args) } }
            }
        }
    }
}

class ShoppingWidgetReceiver : GlanceAppWidgetReceiver() {
    override val glanceAppWidget: GlanceAppWidget = ShoppingWidget()
}

/** Reads the session (loading the stored one in a process the widget started) and its offline copy. */
private suspend fun loadShopping(context: Context): ShoppingShown {
    val graph = context.appGraph
    val session = graph.pushSession() ?: return ShoppingShown(null, ShoppingWidgetState.SignedOut)
    val server = session.server ?: return ShoppingShown(null, ShoppingWidgetState.SignedOut)
    val stored = graph.offlineShopping.offlineList(server)
    return ShoppingShown(server, shoppingWidgetState(signedIn = true, shownFor(stored, session.session?.pair?.accountId)))
}

private val ItemId = ActionParameters.Key<Long>("item_id")
private val Checked = ActionParameters.Key<Boolean>("checked")

/** An item's tap: queued like an offline check-off, then sent at once while the network allows. */
class ToggleShoppingItem : ActionCallback {
    override suspend fun onAction(context: Context, glanceId: GlanceId, parameters: ActionParameters) {
        val id = parameters[ItemId] ?: return
        val checked = parameters[Checked] ?: return
        val graph = context.appGraph
        val session = graph.pushSession() ?: return
        val server = session.server ?: return
        // A row drawn for another account (a sign-in over a held session) is not this one's to check off.
        shownFor(graph.offlineShopping.offlineList(server), session.session?.pair?.accountId) ?: return
        // The store's write redraws the widget; the send, bounded, follows.
        if (graph.offlineShopping.toggle(server, id, checked) is Toggled.Saved) graph.offlineShopping.unsent()
    }
}

/** The widget's strings, as Context.getString formats them; a test passes its own. */
internal typealias WidgetText = (res: Int, args: Array<out Any>) -> String

@Composable
internal fun ShoppingContent(state: ShoppingWidgetState, open: Action, text: WidgetText) {
    Column(
        GlanceModifier.fillMaxSize().appWidgetBackground().cornerRadius(16.dp)
            .background(GlanceTheme.colors.surface).padding(12.dp),
    ) {
        Row(GlanceModifier.fillMaxWidth().clickable(open), verticalAlignment = Alignment.CenterVertically) {
            Text(
                text(R.string.widget_shopping_title, emptyArray()),
                modifier = GlanceModifier.defaultWeight(),
                style = TextStyle(color = GlanceTheme.colors.primary, fontSize = 16.sp, fontWeight = FontWeight.Bold),
                maxLines = 1,
            )
            if (state is ShoppingWidgetState.Items) {
                Text(
                    text(R.string.widget_shopping_to_buy, arrayOf(state.toBuy)),
                    style = TextStyle(color = GlanceTheme.colors.onSurfaceVariant, fontSize = 13.sp),
                    maxLines = 1,
                )
            }
        }
        Spacer(GlanceModifier.height(6.dp))
        when (state) {
            ShoppingWidgetState.SignedOut -> WidgetMessage(text(R.string.widget_signed_out, emptyArray()), open)
            ShoppingWidgetState.NotLoaded -> WidgetMessage(text(R.string.widget_shopping_not_loaded, emptyArray()), open)
            ShoppingWidgetState.Empty -> WidgetMessage(text(R.string.widget_shopping_empty, emptyArray()), open)
            is ShoppingWidgetState.Items -> LazyColumn(GlanceModifier.fillMaxSize()) {
                items(state.rows, itemId = { it.id }) { row -> ItemRow(row) }
            }
        }
    }
}

@Composable
private fun ItemRow(row: ShoppingRow) {
    CheckBox(
        checked = row.checked,
        onCheckedChange = actionRunCallback<ToggleShoppingItem>(actionParametersOf(ItemId to row.id, Checked to !row.checked)),
        modifier = GlanceModifier.fillMaxWidth().padding(vertical = 2.dp),
        text = row.label,
        style = TextStyle(
            color = if (row.checked) GlanceTheme.colors.onSurfaceVariant else GlanceTheme.colors.onSurface,
            fontSize = 14.sp,
            textDecoration = if (row.checked) TextDecoration.LineThrough else TextDecoration.None,
        ),
        maxLines = 2,
    )
}

@Composable
internal fun WidgetMessage(text: String, onClick: Action) {
    Text(
        text,
        modifier = GlanceModifier.fillMaxWidth().clickable(onClick),
        style = TextStyle(color = GlanceTheme.colors.onSurfaceVariant, fontSize = 14.sp),
    )
}
