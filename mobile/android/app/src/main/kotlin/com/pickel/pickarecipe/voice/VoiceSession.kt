package com.pickel.pickarecipe.voice

import com.pickel.pickarecipe.bridge.BridgeReply
import com.pickel.pickarecipe.voice.VoiceRules.BUSY
import com.pickel.pickarecipe.voice.VoiceRules.STOPPED
import com.pickel.pickarecipe.voice.VoiceRules.failure
import com.pickel.pickarecipe.voice.VoiceRules.spoken
import kotlinx.serialization.json.JsonObject

/** Speaks [text]; [done] gets the reply once speech ends, unless [stop] came first. */
interface Speech {
    suspend fun canSpeak(lang: String): Boolean
    fun speak(text: String, lang: String, done: (JsonObject) -> Unit)
    fun stop()
    fun shutdown()
}

/** Listens on the device only; [done] gets the reply, unless [stop] came first. */
interface Recognition {
    /** API 31+ with an on-device recognition service. */
    val onDevice: Boolean
    suspend fun languages(lang: String): VoiceRules.Languages?
    fun listen(lang: String, maxMs: Long, done: (JsonObject) -> Unit)
    fun downloadModel(lang: String): Boolean
    fun stop()
    fun shutdown()
}

/**
 * One WebView's voice: one speech and one listen at a time, never both (AGENTS.md wire rules).
 * Main thread only. Every pending request gets exactly one reply, whoever ends it.
 */
class VoiceSession(val speech: Speech, val recognition: Recognition) {
    private var speaking: BridgeReply? = null
    private var listening: BridgeReply? = null

    /** The page path that started the current work; leaving it stops both. */
    var path: String? = null
        private set

    val busy get() = speaking != null || listening != null

    /**
     * A new speak cuts the previous one and ends a running listen (`stopped`): the web reads a
     * step on every step change without sending `voice.stop`, and the step must still be read.
     */
    fun speak(text: String, lang: String, path: String, reply: BridgeReply) {
        endListening()
        cutSpeech()
        if (text.isBlank()) return reply.send(spoken(false))
        speaking = reply
        this.path = path
        speech.speak(text, lang) { result -> if (speaking === reply) speaking = null; reply.send(result) }
    }

    /** Claims the one listen slot and stops speech; false (and `busy` sent) when a listen runs. */
    fun claimListen(path: String, reply: BridgeReply): Boolean {
        if (listening != null) return false.also { reply.send(failure(BUSY)) }
        cutSpeech()
        listening = reply
        this.path = path
        return true
    }

    /** Whether [reply]'s listen still holds the slot, after the permission prompt. */
    fun owns(reply: BridgeReply) = listening === reply

    /** Ends a claimed listen before the recognizer starts. */
    fun endListen(reply: BridgeReply, result: JsonObject) {
        if (listening !== reply) return
        listening = null
        reply.send(result)
    }

    fun listen(lang: String, maxMs: Long, reply: BridgeReply) {
        if (listening !== reply) return
        recognition.listen(lang, maxMs) { result -> endListen(reply, result) }
    }

    /** `voice.stop`, background, navigation away: speech replies interrupted, a listen `stopped`. */
    fun stop() {
        cutSpeech()
        endListening()
        path = null
    }

    fun shutdown() {
        stop()
        speech.shutdown()
        recognition.shutdown()
    }

    /** A claimed listen ends `stopped`, before or after its recognizer started. */
    private fun endListening() {
        val old = listening ?: return
        listening = null
        recognition.stop()
        old.send(failure(STOPPED))
    }

    private fun cutSpeech() {
        val old = speaking ?: return
        speaking = null
        speech.stop()
        old.send(spoken(true))
    }
}
