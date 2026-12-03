package com.pickel.pickarecipe.bridge.handlers

import android.Manifest
import android.content.Context
import android.content.pm.PackageManager
import android.os.Build
import androidx.core.app.NotificationManagerCompat
import androidx.core.content.ContextCompat
import androidx.lifecycle.lifecycleScope
import com.pickel.pickarecipe.appGraph
import com.pickel.pickarecipe.bridge.BridgeHandler
import com.pickel.pickarecipe.push.PushFailure
import com.pickel.pickarecipe.push.PushRegistrar
import kotlin.coroutines.cancellation.CancellationException
import kotlinx.coroutines.launch
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put

/** Asks for POST_NOTIFICATIONS and reports the user's answer; MainActivity owns the launcher. */
fun interface NotificationPermission {
    suspend fun request(): Boolean
}

/** `push.status`'s permission: the system's notification switch, and on Android 13+ the runtime grant. */
fun notificationPermission(context: Context): String = when {
    NotificationManagerCompat.from(context).areNotificationsEnabled() -> "granted"
    Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU &&
        ContextCompat.checkSelfPermission(context, Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED -> "default"
    else -> "denied"
}

/** `{ok: true, supported, enabled, permission}`. */
fun pushStatus(supported: Boolean, enabled: Boolean, permission: String): JsonObject = buildJsonObject {
    put("ok", true)
    put("supported", supported)
    put("enabled", enabled)
    put("permission", permission)
}

private val LANGUAGES = setOf("en", "he")

/**
 * P2-9 `push.*` (bridge level 3): the Settings toggle in app mode. `enable` and `disable` reply
 * when everything is done, the permission prompt included (AGENTS.md wire rules), with
 * [outcome]; their error codes are [PushFailure]'s. Work runs in the asking activity's scope.
 */
object PushHandlers {
    private val registrar: (Context) -> PushRegistrar = { it.appGraph.push }

    val status = BridgeHandler { _, context, reply ->
        val activity = context.activity
        activity.lifecycleScope.launch {
            val push = registrar(activity)
            val enabled = runCatching { push.enabled() }.getOrDefault(false)
            val supported = enabled || runCatching { push.supported() }.getOrDefault(false)
            reply.send(pushStatus(supported, enabled, notificationPermission(activity)))
        }
    }

    val enable = BridgeHandler { request, context, reply ->
        val lang = request.data.text("lang")?.takeIf { it in LANGUAGES } ?: return@BridgeHandler reply.send(outcome("invalidPayload"))
        val activity = context.activity
        activity.lifecycleScope.launch {
            if (notificationPermission(activity) != "granted") {
                val granted = (activity as? NotificationPermission)?.request() == true
                if (!granted || notificationPermission(activity) != "granted") return@launch reply.send(outcome(PushFailure.PERMISSION_DENIED))
            }
            reply.send(change { registrar(activity).enable(lang, activity) })
        }
    }

    val disable = BridgeHandler { _, context, reply ->
        val activity = context.activity
        activity.lifecycleScope.launch { reply.send(change { registrar(activity).disable() }) }
    }

    /** Fire-and-forget on the web side; answered at once, then the server moves the row. */
    val language = BridgeHandler { request, context, reply ->
        val lang = request.data.text("lang")?.takeIf { it in LANGUAGES } ?: return@BridgeHandler reply.send(outcome("invalidPayload"))
        reply.send(outcome())
        val activity = context.activity
        activity.lifecycleScope.launch { change { registrar(activity).language(lang) } }
    }

    /** [outcome] of [work]; a disk or keystore failure is `failed`, never a crash. */
    private suspend fun change(work: suspend () -> Unit): JsonObject = try {
        work()
        outcome()
    } catch (e: PushFailure) {
        outcome(e.code)
    } catch (e: CancellationException) {
        throw e
    } catch (e: Exception) {
        outcome(PushFailure.FAILED)
    }
}
