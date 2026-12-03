package com.pickel.pickarecipe.shopping

import android.net.ConnectivityManager
import android.net.Network
import android.os.Handler
import android.os.Looper
import android.text.format.DateUtils
import android.widget.Toast
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawingPadding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.LazyListScope
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.selection.toggleable
import androidx.compose.material3.Checkbox
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.pluralStringResource
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.semantics.stateDescription
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextDecoration
import androidx.compose.ui.text.style.TextDirection
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import com.pickel.pickarecipe.R
import com.pickel.pickarecipe.launch.BlockReason
import com.pickel.pickarecipe.launch.LaunchState
import com.pickel.pickarecipe.nav.feel.NetworkState
import java.math.BigDecimal
import java.math.RoundingMode
import kotlinx.coroutines.launch

/**
 * P2-12: when startup is blocked because the server is unreachable, the last
 * shopping list of that server, natively; otherwise, or without a copy,
 * [content], today's screen. Check-offs are queued in [shopping]. When a
 * network comes back after none, and on Try again, [onRetry] reruns startup,
 * which sends the queue and then loads the web.
 */
@Composable
fun OfflineShoppingGate(shopping: OfflineShopping, state: LaunchState, onRetry: () -> Unit, content: @Composable () -> Unit) {
    val server = (state as? LaunchState.Blocked)?.takeIf { it.reason == BlockReason.Unreachable }?.server
    // Keyed by the state, so each failed retry reads the copy again.
    var stored by remember(state) { mutableStateOf<StoredShopping?>(null) }
    var loaded by remember(state) { mutableStateOf(server == null) }
    val scope = rememberCoroutineScope()
    val context = LocalContext.current
    if (server != null) {
        DisposableEffect(state) {
            val job = scope.launch {
                stored = shopping.offlineList(server)
                loaded = true
            }
            onDispose { job.cancel() }
        }
    }
    val current = stored
    when {
        server != null && current != null -> {
            NetworkReturn(onRetry)
            OfflineShoppingScreen(current, onRetry) { id, checked ->
                scope.launch {
                    when (val toggled = shopping.toggle(server, id, checked)) {
                        is Toggled.Saved -> stored = toggled.stored
                        // The box stays as it was: only a check-off on disk is shown.
                        Toggled.NotSaved -> Toast.makeText(context, R.string.shopping_offline_not_saved, Toast.LENGTH_LONG).show()
                        Toggled.Gone -> Unit
                    }
                }
            }
        }
        // Nothing until the copy is read, so the error doesn't flash first.
        loaded -> content()
    }
}

/** Calls [onOnline] on the main thread when a default network appears after none. */
@Composable
private fun NetworkReturn(onOnline: () -> Unit) {
    val context = LocalContext.current
    val latest by rememberUpdatedState(onOnline)
    DisposableEffect(Unit) {
        val connectivity = context.getSystemService(ConnectivityManager::class.java)
        val main = Handler(Looper.getMainLooper())
        // Only a return counts: a network that is up while the server isn't must not retry in a loop.
        var wasOffline = NetworkState.sample(context)
        val callback = object : ConnectivityManager.NetworkCallback() {
            override fun onAvailable(network: Network) {
                main.post {
                    if (wasOffline) {
                        wasOffline = false
                        latest()
                    }
                }
            }

            override fun onLost(network: Network) {
                main.post { wasOffline = true }
            }
        }
        val registered = runCatching { connectivity.registerDefaultNetworkCallback(callback) }.isSuccess
        onDispose {
            if (registered) runCatching { connectivity.unregisterNetworkCallback(callback) }
            main.removeCallbacksAndMessages(null)
        }
    }
}

@Composable
fun OfflineShoppingScreen(stored: StoredShopping, onRetry: () -> Unit, onToggle: (Long, Boolean) -> Unit) {
    val context = LocalContext.current
    val list = stored.shown
    val fetched = DateUtils.formatDateTime(
        context,
        stored.fetchedAtMillis,
        DateUtils.FORMAT_SHOW_DATE or DateUtils.FORMAT_SHOW_TIME or DateUtils.FORMAT_ABBREV_MONTH,
    )
    var showExcluded by rememberSaveable { mutableStateOf(false) }
    Column(Modifier.fillMaxSize().safeDrawingPadding()) {
        Text(
            stringResource(R.string.shopping_offline_title),
            style = MaterialTheme.typography.headlineSmall,
            modifier = Modifier.padding(start = 16.dp, end = 16.dp, top = 16.dp).semantics { heading() },
        )
        Surface(
            color = MaterialTheme.colorScheme.secondaryContainer,
            shape = MaterialTheme.shapes.medium,
            modifier = Modifier.fillMaxWidth().padding(16.dp),
        ) {
            Row(Modifier.padding(12.dp), verticalAlignment = Alignment.CenterVertically) {
                Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                    Text(stringResource(R.string.shopping_offline_banner, fetched), style = MaterialTheme.typography.bodyMedium)
                    if (stored.toggles.isNotEmpty()) {
                        Text(stringResource(R.string.shopping_offline_queued), style = MaterialTheme.typography.bodySmall)
                    }
                }
                OutlinedButton(onRetry, Modifier.padding(start = 8.dp)) { Text(stringResource(R.string.startup_retry)) }
            }
        }
        LazyColumn(Modifier.fillMaxSize()) {
            if (list.groups.isEmpty() && list.checked.isEmpty()) {
                item { Text(stringResource(R.string.shopping_offline_empty), Modifier.padding(16.dp)) }
            }
            list.groups.forEach { group ->
                header(
                    "aisle:${group.aisle}",
                    // P3-1: TalkBack reads "Produce, 3 items", not the visual "Produce · 3".
                    spoken = { pluralStringResource(R.plurals.a11y_shopping_aisle_items, group.items.size, group.items.size, aisleName(group.aisle)) },
                ) { "${aisleName(group.aisle)} · ${group.items.size}" }
                rows(group.items, onToggle)
            }
            if (list.checked.isNotEmpty()) {
                header("checked") { stringResource(R.string.shopping_offline_in_cart, list.checked.size) }
                rows(list.checked, onToggle)
            }
            if (list.excluded.isNotEmpty()) {
                item(key = "excluded") {
                    val state = stringResource(if (showExcluded) R.string.a11y_expanded else R.string.a11y_collapsed)
                    Text(
                        stringResource(R.string.shopping_offline_already_have, list.excluded.size),
                        style = MaterialTheme.typography.labelLarge,
                        color = MaterialTheme.colorScheme.primary,
                        modifier = Modifier.fillMaxWidth()
                            .clickable(role = Role.Button) { showExcluded = !showExcluded }
                            .semantics { stateDescription = state }
                            .padding(16.dp),
                    )
                }
                // Excluded items have nothing to check off; the web moves them back from a menu.
                if (showExcluded) rows(list.excluded, onToggle = null)
            }
        }
    }
}

private fun LazyListScope.header(key: String, spoken: (@Composable () -> String)? = null, text: @Composable () -> String) {
    item(key = key) {
        val description = spoken?.invoke()
        Text(
            text(),
            style = MaterialTheme.typography.labelMedium,
            color = MaterialTheme.colorScheme.onSurfaceVariant,
            modifier = Modifier.padding(start = 16.dp, end = 16.dp, top = 16.dp, bottom = 4.dp).semantics {
                heading()
                description?.let { contentDescription = it }
            },
        )
        HorizontalDivider()
    }
}

private fun LazyListScope.rows(items: List<ShoppingItem>, onToggle: ((Long, Boolean) -> Unit)?) {
    items(items, key = { "item:${it.id}" }) { item -> ItemRow(item, onToggle) }
}

@Composable
private fun ItemRow(item: ShoppingItem, onToggle: ((Long, Boolean) -> Unit)?) {
    Row(
        Modifier.fillMaxWidth()
            .toggleable(item.checked, enabled = onToggle != null, role = Role.Checkbox) { onToggle?.invoke(item.id, it) }
            .padding(horizontal = 8.dp, vertical = 4.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        // The row toggles; the box only shows the state, so TalkBack reads one checkbox with the item's name.
        Checkbox(item.checked, onCheckedChange = null, enabled = onToggle != null, modifier = Modifier.padding(8.dp))
        Column(Modifier.weight(1f)) {
            val amount = amountText(item.quantity, item.unit)
            Text(
                listOfNotNull(amount, item.food).joinToString(" "),
                style = MaterialTheme.typography.bodyLarge.copy(textDirection = TextDirection.Content),
                textDecoration = if (item.checked) TextDecoration.LineThrough else null,
                color = if (item.checked) MaterialTheme.colorScheme.onSurfaceVariant else MaterialTheme.colorScheme.onSurface,
            )
            val detail = listOf(item.note, item.sources.joinToString(", ") { it.name }).filter { it.isNotEmpty() }
            if (detail.isNotEmpty()) {
                Text(
                    detail.joinToString(" · "),
                    style = MaterialTheme.typography.bodySmall.copy(textDirection = TextDirection.Content),
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                    // P3-1: two lines and an ellipsis, so large fonts never cut a word in half.
                    maxLines = 2,
                    overflow = TextOverflow.Ellipsis,
                )
            }
        }
    }
}

/** "2.5 kg", "3", or null without a quantity: at most three decimals, no trailing zeros. */
internal fun amountText(quantity: Double?, unit: String): String? {
    quantity ?: return null
    val number = BigDecimal(quantity).setScale(3, RoundingMode.HALF_UP).stripTrailingZeros().toPlainString()
    return if (unit.isEmpty()) number else "$number $unit"
}

@Composable
private fun aisleName(aisle: String): String = stringResource(
    when (aisle) {
        "produce" -> R.string.shopping_aisle_produce
        "dairy" -> R.string.shopping_aisle_dairy
        "meat" -> R.string.shopping_aisle_meat
        "fish" -> R.string.shopping_aisle_fish
        "bakery" -> R.string.shopping_aisle_bakery
        "pantry" -> R.string.shopping_aisle_pantry
        "spices" -> R.string.shopping_aisle_spices
        "canned" -> R.string.shopping_aisle_canned
        "frozen" -> R.string.shopping_aisle_frozen
        "drinks" -> R.string.shopping_aisle_drinks
        "snacks" -> R.string.shopping_aisle_snacks
        "household" -> R.string.shopping_aisle_household
        else -> R.string.shopping_aisle_other
    },
)

/** P2-12: shown before a sign-out or server switch that would discard [count] offline check-offs. */
@Composable
fun UnsyncedWarning(count: Int) {
    Text(
        pluralStringResource(R.plurals.shopping_unsynced_body, count, count),
        style = MaterialTheme.typography.bodyLarge,
        color = MaterialTheme.colorScheme.error,
        textAlign = TextAlign.Center,
    )
}
