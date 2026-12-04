package com.pickel.pickarecipe.bridge.handlers

import android.content.Intent
import android.os.Build
import android.provider.Settings
import androidx.core.net.toUri
import androidx.lifecycle.lifecycleScope
import com.pickel.pickarecipe.bridge.BridgeContext
import com.pickel.pickarecipe.bridge.BridgeHandler
import com.pickel.pickarecipe.cook.WakeLeases
import com.pickel.pickarecipe.voice.MicGrant
import com.pickel.pickarecipe.voice.MicPermission
import com.pickel.pickarecipe.voice.VoiceBridge
import com.pickel.pickarecipe.voice.VoiceRules
import kotlinx.coroutines.async
import kotlinx.coroutines.launch
import kotlinx.serialization.json.JsonObject

/**
 * Wave 2 `voice.*` (bridge level 4): thin primitives for hands-free cook mode; the web owns the
 * commands. `speak` and `listen` reply when done (AGENTS.md wire rules); `listen` asks for the
 * microphone first. Audio and transcripts stay on the device and are never logged.
 */
object VoiceHandlers {
    private val INVALID = outcome("invalidPayload")

    private fun session(context: BridgeContext) = VoiceBridge.of(context.activity).session(context.view)

    private fun path(data: JsonObject) = WakeLeases.pathOf(metadataUrl(data))

    val status = BridgeHandler { request, context, reply ->
        val lang = VoiceRules.lang(request.data) ?: return@BridgeHandler reply.send(INVALID)
        val activity = context.activity
        val voice = session(context)
        activity.lifecycleScope.launch {
            val speak = async { voice.speech.canSpeak(lang) }
            val languages = voice.recognition.languages(lang)
            val permission = MicGrant.state(activity)
            val listen = VoiceRules.listenStatus(Build.VERSION.SDK_INT, voice.recognition.onDevice, languages, lang, permission)
            reply.send(VoiceRules.status(speak.await(), listen, permission))
        }
    }

    val speak = BridgeHandler { request, context, reply ->
        val lang = VoiceRules.lang(request.data) ?: return@BridgeHandler reply.send(INVALID)
        val text = VoiceRules.text(request.data) ?: return@BridgeHandler reply.send(INVALID)
        session(context).speak(text, lang, path(request.data), reply)
    }

    val listen = BridgeHandler { request, context, reply ->
        val lang = VoiceRules.lang(request.data) ?: return@BridgeHandler reply.send(INVALID)
        val maxMs = VoiceRules.maxMs(request.data) ?: return@BridgeHandler reply.send(INVALID)
        val activity = context.activity
        val voice = session(context)
        if (!voice.claimListen(path(request.data), reply)) return@BridgeHandler
        if (!voice.recognition.onDevice) return@BridgeHandler voice.endListen(reply, VoiceRules.failure(VoiceRules.UNAVAILABLE))
        // API 31-32 can't check a language's model before listening (status says listen: true), so
        // there the prompt comes first and a missing model replies unavailable after it. API 33+
        // status reports no_model, and the web doesn't listen at all.
        activity.lifecycleScope.launch {
            if (!MicGrant.granted(activity)) {
                val asked = MicGrant.state(activity) != "denied" && (activity as? MicPermission)?.requestMic() == true
                if (!asked || !MicGrant.granted(activity)) return@launch voice.endListen(reply, VoiceRules.failure(VoiceRules.PERMISSION_DENIED))
            }
            voice.listen(lang, maxMs, reply)
        }
    }

    /** Fire-and-forget on the web side; answered at once. */
    val stop = BridgeHandler { _, context, reply ->
        session(context).stop()
        reply.send(outcome())
    }

    /** API 33+: starts the system's download of the language's on-device model. */
    val downloadModel = BridgeHandler { request, context, reply ->
        val lang = VoiceRules.lang(request.data) ?: return@BridgeHandler reply.send(INVALID)
        reply.send(if (session(context).recognition.downloadModel(lang)) outcome() else VoiceRules.failure(VoiceRules.UNAVAILABLE))
    }

    /** Fire-and-forget: this app's system settings page, where the microphone is allowed again. */
    val openSettings = BridgeHandler { _, context, reply ->
        val activity = context.activity
        reply.send(outcome())
        runCatching {
            activity.startActivity(Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS, "package:${activity.packageName}".toUri()))
        }
    }
}
