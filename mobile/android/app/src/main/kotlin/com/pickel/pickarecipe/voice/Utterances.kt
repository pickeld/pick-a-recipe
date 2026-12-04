package com.pickel.pickarecipe.voice

import com.pickel.pickarecipe.voice.VoiceRules.FAILED
import com.pickel.pickarecipe.voice.VoiceRules.failure
import kotlinx.serialization.json.JsonObject

/**
 * The utterances in flight on one TTS engine, main thread only. Each ends exactly once: by the
 * engine's callback, a cancel, its deadline, or [tick] finding the engine gone. An engine whose
 * process dies mid-utterance (Google TTS SIGILL) never calls back, so [tick] is the only way out.
 */
class Utterances(private val now: () -> Long) {
    enum class Tick { FINE, EXPIRED, DEAD }

    private class Live(val done: (JsonObject) -> Unit, val deadline: Long)

    private val live = LinkedHashMap<String, Live>()
    private var next = 0
    private var quiet = 0

    val isEmpty: Boolean get() = live.isEmpty()

    /** A new utterance's id, unique for this engine holder across rebinds. */
    fun start(deadline: Long, done: (JsonObject) -> Unit): String {
        quiet = 0
        return "u${next++}".also { live[it] = Live(done, deadline) }
    }

    /** The engine's own end; a late or repeated one is dropped. */
    fun finish(id: String, result: JsonObject) {
        live.remove(id)?.done?.invoke(result)
    }

    /** Ended by the caller, who has replied already; false when it had ended. */
    fun cancel(id: String): Boolean = live.remove(id) != null

    fun cancelAll() = live.clear()

    /** Every waiting utterance replies [result]: the engine is gone. */
    fun failAll(result: JsonObject = failure(FAILED)) {
        val ended = live.values.toList()
        live.clear()
        quiet = 0
        ended.forEach { it.done(result) }
    }

    /**
     * One watchdog tick, [speaking] being the engine's `isSpeaking` (false once its service is
     * gone). [Tick.DEAD]: utterances wait but the engine has been idle [QUIET_TICKS] ticks in a row;
     * the caller fails them all and rebinds. [Tick.EXPIRED]: an utterance passed its deadline and
     * has replied `failed`; the caller stops the engine.
     */
    fun tick(speaking: Boolean): Tick {
        if (live.isEmpty()) return Tick.FINE.also { quiet = 0 }
        quiet = if (speaking) 0 else quiet + 1
        if (quiet >= QUIET_TICKS) return Tick.DEAD
        val time = now()
        val expired = live.filterValues { time >= it.deadline }.keys.toList()
        if (expired.isEmpty()) return Tick.FINE
        expired.forEach { finish(it, failure(FAILED)) }
        return Tick.EXPIRED
    }

    companion object {
        const val TICK_MS = 1000L

        /** Idle ticks before the engine counts as dead: an engine between its audio's end and `onDone` is idle for well under one. */
        const val QUIET_TICKS = 3
    }
}
