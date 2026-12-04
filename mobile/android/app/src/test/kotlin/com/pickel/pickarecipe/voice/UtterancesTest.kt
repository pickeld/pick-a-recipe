package com.pickel.pickarecipe.voice

import com.pickel.pickarecipe.voice.Utterances.Tick
import com.pickel.pickarecipe.voice.VoiceRules.failure
import com.pickel.pickarecipe.voice.VoiceRules.spoken
import kotlinx.serialization.json.JsonObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotEquals
import org.junit.Assert.assertTrue
import org.junit.Test

/** QA 8b: every speak replies exactly once, even when the TTS engine dies without a callback. */
class UtterancesTest {
    private var time = 0L
    private val utterances = Utterances { time }
    private val sent = mutableMapOf<String, MutableList<JsonObject>>()

    private fun start(deadline: Long = 60_000L): String {
        lateinit var id: String
        id = utterances.start(deadline) { sent.getOrPut(id) { mutableListOf() } += it }
        return id
    }

    @Test
    fun theEnginesEndRepliesOnceAndLateEndsAreDropped() {
        val id = start()
        utterances.finish(id, spoken(false))
        utterances.finish(id, failure("failed"))
        assertEquals(listOf(spoken(false)), sent[id])
        assertTrue(utterances.isEmpty)
    }

    @Test
    fun idsStayUniqueSoACallbackFromAnOldEngineEndsNothing() {
        val first = start()
        utterances.failAll()
        val second = start()
        assertNotEquals(first, second)
        utterances.finish(first, spoken(false))
        assertEquals(null, sent[second])
    }

    @Test
    fun aCancelledUtteranceNeverReplies() {
        val id = start()
        assertTrue(utterances.cancel(id))
        assertFalse(utterances.cancel(id))
        utterances.finish(id, spoken(true))
        assertEquals(null, sent[id])
    }

    @Test
    fun anEngineIdleForThreeTicksIsDeadAndEveryoneFails() {
        val a = start()
        val b = start()
        assertEquals(Tick.FINE, utterances.tick(speaking = false))
        assertEquals(Tick.FINE, utterances.tick(speaking = false))
        assertEquals(Tick.DEAD, utterances.tick(speaking = false))
        utterances.failAll()
        assertEquals(listOf(failure("failed")), sent[a])
        assertEquals(listOf(failure("failed")), sent[b])
        assertTrue(utterances.isEmpty)
    }

    @Test
    fun speakingResetsTheIdleCountAndSoDoesANewUtterance() {
        start()
        utterances.tick(speaking = false)
        utterances.tick(speaking = false)
        assertEquals(Tick.FINE, utterances.tick(speaking = true))
        utterances.tick(speaking = false)
        utterances.tick(speaking = false)
        start()
        assertEquals(Tick.FINE, utterances.tick(speaking = false))
        assertEquals(Tick.FINE, utterances.tick(speaking = false))
        assertEquals(Tick.DEAD, utterances.tick(speaking = false))
    }

    @Test
    fun aPassedDeadlineFailsThatUtteranceOnly() {
        val soon = start(deadline = 5_000L)
        val later = start(deadline = 50_000L)
        time = 4_999L
        assertEquals(Tick.FINE, utterances.tick(speaking = true))
        time = 5_000L
        assertEquals(Tick.EXPIRED, utterances.tick(speaking = true))
        assertEquals(listOf(failure("failed")), sent[soon])
        assertEquals(null, sent[later])
        assertFalse(utterances.isEmpty)
    }

    @Test
    fun nothingWaitingIsNeverDead() {
        repeat(5) { assertEquals(Tick.FINE, utterances.tick(speaking = false)) }
    }
}
