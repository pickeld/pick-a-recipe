package com.pickel.pickarecipe.voice

import com.pickel.pickarecipe.bridge.BridgeReply
import com.pickel.pickarecipe.voice.VoiceRules.failure
import com.pickel.pickarecipe.voice.VoiceRules.spoken
import kotlinx.serialization.json.JsonObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/** Wave 2: one speech and one listen per WebView, never both, and every request answered once. */
class VoiceSessionTest {
    private class FakeSpeech : Speech {
        val calls = mutableListOf<(JsonObject) -> Unit>()
        var stops = 0
        var shut = false
        override suspend fun canSpeak(lang: String) = true
        override fun speak(text: String, lang: String, done: (JsonObject) -> Unit) { calls += done }
        override fun stop() { stops++ }
        override fun shutdown() { shut = true }
    }

    private class FakeRecognition : Recognition {
        override val onDevice = true
        val calls = mutableListOf<(JsonObject) -> Unit>()
        var stops = 0
        override suspend fun languages(lang: String): VoiceRules.Languages? = null
        override fun listen(lang: String, maxMs: Long, done: (JsonObject) -> Unit) { calls += done }
        override fun downloadModel(lang: String) = false
        override fun stop() { stops++ }
        override fun shutdown() {}
    }

    private val speech = FakeSpeech()
    private val recognition = FakeRecognition()
    private val session = VoiceSession(speech, recognition)

    private class Replies {
        val sent = mutableListOf<JsonObject>()
        fun reply() = BridgeReply { sent += it }
    }

    @Test
    fun aNewSpeakCutsThePreviousOneAndALateEndIsDropped() {
        val first = Replies()
        val second = Replies()
        session.speak("one", "en", "/cook/1", first.reply())
        session.speak("two", "en", "/cook/1", second.reply())
        assertEquals(listOf(spoken(true)), first.sent)
        assertEquals(1, speech.stops)
        speech.calls[0](spoken(false))
        assertEquals(listOf(spoken(true)), first.sent)
        speech.calls[1](spoken(false))
        assertEquals(listOf(spoken(false)), second.sent)
        assertFalse(session.busy)
    }

    @Test
    fun blankTextEndsAtOnce() {
        val replies = Replies()
        session.speak("  ", "he", "/cook/1", replies.reply())
        assertEquals(listOf(spoken(false)), replies.sent)
        assertTrue(speech.calls.isEmpty())
    }

    @Test
    fun aListenStopsSpeechAndASecondListenIsBusy() {
        val speak = Replies()
        val listen = Replies()
        val again = Replies()
        session.speak("one", "en", "/cook/1", speak.reply())
        val claimed = listen.reply()
        assertTrue(session.claimListen("/cook/1", claimed))
        assertEquals(listOf(spoken(true)), speak.sent)
        assertFalse(session.claimListen("/cook/1", again.reply()))
        assertEquals(listOf(failure("busy")), again.sent)
        session.listen("en", 6000, claimed)
        recognition.calls.single()(VoiceRules.heard(listOf("next")))
        assertEquals(listOf(VoiceRules.heard(listOf("next"))), listen.sent)
        assertFalse(session.busy)
    }

    @Test
    fun aSpeakDuringAListenEndsTheListenStoppedAndIsRead() {
        val listen = Replies()
        val claimed = listen.reply()
        assertTrue(session.claimListen("/cook/1", claimed))
        session.listen("en", 6000, claimed)
        val step = Replies()
        session.speak("step three", "en", "/cook/1", step.reply())
        assertEquals(listOf(failure("stopped")), listen.sent)
        assertEquals(1, recognition.stops)
        assertFalse(session.owns(claimed))
        recognition.calls.single()(VoiceRules.heard(listOf("next")))
        assertEquals(listOf(failure("stopped")), listen.sent)
        assertEquals(1, speech.calls.size)
        speech.calls.single()(spoken(false))
        assertEquals(listOf(spoken(false)), step.sent)
        assertFalse(session.busy)
    }

    @Test
    fun aSpeakDuringThePermissionPromptEndsTheClaimedListen() {
        val listen = Replies()
        val claimed = listen.reply()
        session.claimListen("/cook/1", claimed)
        session.speak("step three", "en", "/cook/1", Replies().reply())
        assertEquals(listOf(failure("stopped")), listen.sent)
        session.listen("en", 6000, claimed)
        assertTrue(recognition.calls.isEmpty())
    }

    @Test
    fun stopEndsBothAndAListenStoppedDuringThePromptNeverStarts() {
        val speak = Replies()
        val listen = Replies()
        session.speak("one", "en", "/cook/1", speak.reply())
        val claimed = listen.reply()
        session.claimListen("/cook/1", claimed)
        assertEquals("/cook/1", session.path)
        session.stop()
        assertEquals(listOf(failure("stopped")), listen.sent)
        assertEquals(1, recognition.stops)
        assertNull(session.path)
        assertFalse(session.owns(claimed))
        session.listen("en", 6000, claimed)
        session.endListen(claimed, failure("permission_denied"))
        assertTrue(recognition.calls.isEmpty())
        assertEquals(listOf(failure("stopped")), listen.sent)
    }

    @Test
    fun shutdownStopsAndReleasesTheEngines() {
        val speak = Replies()
        session.speak("one", "en", "/cook/1", speak.reply())
        session.shutdown()
        assertEquals(listOf(spoken(true)), speak.sent)
        assertTrue(speech.shut)
    }
}
