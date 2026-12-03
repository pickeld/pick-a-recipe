package com.pickel.pickarecipe.bridge.handlers

import android.Manifest
import android.app.Activity
import android.content.pm.PackageManager
import android.os.Build
import androidx.core.app.ActivityCompat
import androidx.core.content.ContextCompat
import com.pickel.pickarecipe.bridge.BridgeHandler
import com.pickel.pickarecipe.timers.ExactAlarmPrompt
import com.pickel.pickarecipe.timers.KitchenTimer
import com.pickel.pickarecipe.timers.KitchenTimers
import com.pickel.pickarecipe.timers.TimerTap
import com.pickel.pickarecipe.timers.TimerWire
import com.pickel.pickarecipe.web.PageHost
import kotlin.math.roundToLong
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.doubleOrNull

data class TimerStart(val id: String, val seconds: Double, val label: String, val recipe: String)

/** A positive, finite number of seconds, at most a day. */
private fun JsonObject.seconds(key: String): Double? =
    (this[key] as? JsonPrimitive)?.takeUnless { it.isString }?.doubleOrNull?.takeIf { it.isFinite() && it > 0 && it <= MAX_SECONDS }

private const val MAX_SECONDS = 24 * 60 * 60.0

fun timerId(data: JsonObject): String? = data.text("id")?.takeIf { it.isNotEmpty() }

fun timerStart(data: JsonObject): TimerStart? = TimerStart(
    id = timerId(data) ?: return null,
    seconds = data.seconds("seconds") ?: return null,
    label = data.text("label") ?: return null,
    recipe = data.text("recipe") ?: return null,
)

fun timerAdd(data: JsonObject): Pair<String, Double>? = (timerId(data) ?: return null) to (data.seconds("seconds") ?: return null)

/**
 * `timers.*` command replies: `{ok: true}`, or `{ok: false, error: "commandFailed"}` when the
 * change could not be saved and so did not happen. The web posts these commands without waiting;
 * it learns of a failed start when no `timersChanged` confirms it (its own `commandFailed`).
 */
const val COMMAND_FAILED = "commandFailed"

fun commandOutcome(saved: Boolean): JsonObject = if (saved) outcome() else outcome(COMMAND_FAILED)

/** The page URL a request's metadata carries. */
internal fun metadataUrl(data: JsonObject): String =
    ((data["metadata"] as? JsonObject)?.get("url") as? JsonPrimitive)?.content.orEmpty()

/**
 * P2-7 `timers.*`: the app owns the kitchen timers. Every command is answered as [commandOutcome], and
 * the change reaches every loaded page, the sender too, as `timersChanged`; `list` answers the
 * snapshot. A start from the page on screen, after the reply, explains exact alarms once if they
 * are not granted ([ExactAlarmPrompt]) and asks for notifications.
 */
object TimerHandlers {
    val start = BridgeHandler { request, context, reply ->
        val start = timerStart(request.data) ?: return@BridgeHandler reply.send(outcome("invalidPayload"))
        val server = (context.activity as? PageHost)?.server.orEmpty()
        val openPath = TimerTap.openPath(server, metadataUrl(request.data))
        val saved = KitchenTimers.command(context.activity) { state, now ->
            val millis = (start.seconds * 1000).roundToLong()
            state.start(KitchenTimer(start.id, start.label, start.recipe, now + millis, start.seconds, openPath = openPath, server = server))
        }
        if (!saved) return@BridgeHandler reply.send(commandOutcome(false))
        reply.send(outcome())
        if (context.visible) {
            // The explanation first: the notification prompt opens over it, and it waits beneath.
            ExactAlarmPrompt.showIfDue(context.activity)
            askForNotifications(context.activity)
        }
    }

    val toggle = BridgeHandler { request, context, reply ->
        val id = timerId(request.data) ?: return@BridgeHandler reply.send(outcome("invalidPayload"))
        val saved = KitchenTimers.command(context.activity) { state, now -> state.toggle(id, now) }
        reply.send(commandOutcome(saved))
    }

    val add = BridgeHandler { request, context, reply ->
        val (id, seconds) = timerAdd(request.data) ?: return@BridgeHandler reply.send(outcome("invalidPayload"))
        val saved = KitchenTimers.command(context.activity) { state, now -> state.add(id, (seconds * 1000).roundToLong(), now) }
        reply.send(commandOutcome(saved))
    }

    val remove = BridgeHandler { request, context, reply ->
        val id = timerId(request.data) ?: return@BridgeHandler reply.send(outcome("invalidPayload"))
        val saved = KitchenTimers.command(context.activity) { state, _ -> state.remove(id) }
        reply.send(commandOutcome(saved))
    }

    val list = BridgeHandler { _, context, reply ->
        KitchenTimers.finishDue(context.activity)
        reply.send(TimerWire.snapshot(KitchenTimers.state(context.activity)))
    }

    /** Android 13+: in context, when a timer starts; the system stops asking after the user declines twice. */
    private fun askForNotifications(activity: Activity) {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.TIRAMISU) return
        val permission = Manifest.permission.POST_NOTIFICATIONS
        if (ContextCompat.checkSelfPermission(activity, permission) == PackageManager.PERMISSION_GRANTED) return
        ActivityCompat.requestPermissions(activity, arrayOf(permission), REQUEST_NOTIFICATIONS)
    }

    private const val REQUEST_NOTIFICATIONS = 2701
}
