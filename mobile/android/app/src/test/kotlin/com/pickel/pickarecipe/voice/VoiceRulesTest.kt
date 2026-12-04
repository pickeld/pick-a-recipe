package com.pickel.pickarecipe.voice

import com.pickel.pickarecipe.voice.VoiceRules.Languages
import com.pickel.pickarecipe.voice.VoiceRules.ListenStatus
import com.pickel.pickarecipe.voice.VoiceRules.VoiceOption
import com.pickel.pickarecipe.web.ServerMount
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.jsonObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/** Wave 2 `voice.*`: the decisions the engines act on. */
class VoiceRulesTest {
    private fun data(json: String): JsonObject = Json.parseToJsonElement(json).jsonObject

    @Test
    fun recognizerErrorsMapToTheWireCodes() {
        val expected = mapOf(
            1 to "unavailable", 2 to "unavailable", 3 to "failed", 4 to "unavailable", 5 to "failed",
            6 to "timeout", 7 to "no_match", 8 to "busy", 9 to "permission_denied", 10 to "busy",
            11 to "unavailable", 12 to "unavailable", 13 to "unavailable", 14 to "failed", 99 to "failed",
        )
        expected.forEach { (code, wire) -> assertEquals("code $code", wire, VoiceRules.recognizerError(code)) }
    }

    @Test
    fun hebrewMatchesBothItsCodesAndTheInstalledTagWins() {
        assertTrue(VoiceRules.sameLanguage("iw-IL", "he"))
        assertTrue(VoiceRules.sameLanguage("he_IL", "he"))
        assertTrue(VoiceRules.sameLanguage("en-GB", "en"))
        assertFalse(VoiceRules.sameLanguage("en-US", "he"))
        assertEquals("he", VoiceRules.locale("he").language.let { if (it == "iw") "he" else it })
        assertEquals("US", VoiceRules.locale("en").country)
        assertEquals("iw-IL", VoiceRules.recognizerTag("he", listOf("en-US", "iw-IL")))
        assertEquals("he-IL", VoiceRules.recognizerTag("he", listOf("en-US")))
        assertEquals("en-US", VoiceRules.recognizerTag("en", emptyList()))
    }

    @Test
    fun onlyAnInstalledOfflineVoiceInTheLanguageIsPicked() {
        val voices = listOf(
            VoiceOption("he-net", "he-IL", offline = false, installed = true, quality = 500),
            VoiceOption("he-missing", "iw-IL", offline = true, installed = false, quality = 500),
            VoiceOption("he-low", "iw-IL", offline = true, installed = true, quality = 200),
            VoiceOption("he-high", "he-IL", offline = true, installed = true, quality = 400),
            VoiceOption("en-a", "en-US", offline = true, installed = true, quality = 300),
        )
        assertEquals("he-high", VoiceRules.pickVoice(voices, "he", defaultName = "en-a"))
        assertEquals("he-low", VoiceRules.pickVoice(voices, "he", defaultName = "he-low"))
        assertEquals("he-high", VoiceRules.pickVoice(voices, "he", defaultName = "he-net"))
        assertEquals("en-a", VoiceRules.pickVoice(voices, "en", defaultName = null))
        assertNull(VoiceRules.pickVoice(voices.filter { it.offline.not() }, "he", null))
    }

    @Test
    fun permissionIsDeniedAfterDontAskAgainOrTwoDenials() {
        assertEquals("granted", VoiceRules.micPermission(granted = true, denials = 3, showRationale = false))
        assertEquals("default", VoiceRules.micPermission(granted = false, denials = 0, showRationale = false))
        assertEquals("default", VoiceRules.micPermission(granted = false, denials = 1, showRationale = true))
        assertEquals("denied", VoiceRules.micPermission(granted = false, denials = 1, showRationale = false))
        assertEquals("denied", VoiceRules.micPermission(granted = false, denials = 2, showRationale = true))
    }

    @Test
    fun listenStatusSaysWhyTheMicIsMissing() {
        val he = Languages(installed = listOf("en-US"), pending = emptyList(), supported = listOf("en-US", "iw-IL"))
        fun status(api: Int, onDevice: Boolean = true, languages: Languages? = null, permission: String = "default") =
            VoiceRules.listenStatus(api, onDevice, languages, "he", permission)
        assertEquals(ListenStatus(false, "unsupported", false), status(30))
        assertEquals(ListenStatus(false, "unsupported", false), status(34, onDevice = false))
        assertEquals(ListenStatus(true, "ok", false), status(31))
        assertEquals(ListenStatus(false, "no_model", true), status(34, languages = he))
        assertEquals(ListenStatus(false, "no_model", false), status(34, languages = he.copy(pending = listOf("he-IL"))))
        assertEquals(ListenStatus(false, "unsupported", false), status(34, languages = he.copy(supported = listOf("en-US"))))
        assertEquals(ListenStatus(true, "ok", false), status(34, languages = he.copy(installed = listOf("iw-IL"))))
        assertEquals(ListenStatus(false, "permission", false), status(34, languages = he.copy(installed = listOf("iw-IL")), permission = "denied"))
        val reply = VoiceRules.status(true, status(34, languages = he), "default")
        assertEquals(
            data("""{"ok":true,"speak":true,"listen":false,"permission":"default","listenReason":"no_model","modelDownload":true}"""),
            reply,
        )
    }

    @Test
    fun resultsBecomeATranscriptAndAlternatives() {
        assertEquals(data("""{"ok":true,"transcript":"next","alternatives":["text"]}"""), VoiceRules.heard(listOf(" next ", "", "text", "next")))
        assertEquals(data("""{"ok":false,"error":"no_match"}"""), VoiceRules.heard(listOf(" ")))
        assertEquals(data("""{"ok":false,"error":"no_match"}"""), VoiceRules.heard(null))
    }

    @Test
    fun payloadsAreCheckedAgainstTheWireLimits() {
        assertEquals("he", VoiceRules.lang(data("""{"lang":"he"}""")))
        assertNull(VoiceRules.lang(data("""{"lang":"fr"}""")))
        assertEquals("a".repeat(4000), VoiceRules.text(data("""{"text":"${"a".repeat(4000)}"}""")))
        assertNull(VoiceRules.text(data("""{"text":"${"a".repeat(4001)}"}""")))
        assertNull(VoiceRules.text(data("""{"text":1}""")))
        assertEquals(6000L, VoiceRules.maxMs(data("""{"maxMs":6000}""")))
        listOf("999", "15001", "1500.5", "\"6000\"").forEach { assertNull(it, VoiceRules.maxMs(data("""{"maxMs":$it}"""))) }
    }

    @Test
    fun aSpeakGivesUpASecondBeforeThePage() {
        assertEquals(4_000L, VoiceRules.speakDeadlineMs(0))
        assertEquals(16_000L, VoiceRules.speakDeadlineMs(100))
        assertEquals(179_000L, VoiceRules.speakDeadlineMs(4000))
        assertTrue(VoiceRules.STATUS_WAIT_MS < 5000L - 1000L)
    }

    @Test
    fun recipePagesAndCookModeWarmTheSpeechEngine() {
        assertTrue(VoiceRules.warmsSpeech("/library/42"))
        assertTrue(VoiceRules.warmsSpeech("/library/42/cook"))
        assertTrue(VoiceRules.warmsSpeech("/library/42/cook/"))
        assertFalse(VoiceRules.warmsSpeech("/library"))
        assertFalse(VoiceRules.warmsSpeech("/library/42/edit"))
        assertFalse(VoiceRules.warmsSpeech("/cook-log"))
    }

    @Test
    fun aServerUnderASubPathWarmsOnItsRouteNotTheRawPath() {
        val mount = ServerMount("https://host:8443/recipes")
        assertTrue(VoiceRules.warmsSpeech(mount.routeOf("https://host:8443/recipes/library/42")!!))
        assertTrue(VoiceRules.warmsSpeech(mount.routeOf("https://host:8443/recipes/library/42/cook?step=2#top")!!))
        assertFalse(VoiceRules.warmsSpeech(mount.routeOf("https://host:8443/recipes/library")!!))
        assertFalse(VoiceRules.warmsSpeech("/recipes/library/42"))
    }

    @Test
    fun aFreshlyConnectedEngineIsGivenTimeToListItsOfflineVoices() {
        assertTrue(VoiceRules.engineFresh(connectedAt = 1000L, now = 1200L)) // QA: unavailable 0.2 s after Connected
        assertTrue(VoiceRules.engineFresh(connectedAt = 1000L, now = 1000L + VoiceRules.ENGINE_FRESH_MS - 1))
        assertFalse(VoiceRules.engineFresh(connectedAt = 1000L, now = 1000L + VoiceRules.ENGINE_FRESH_MS))
        assertFalse(VoiceRules.engineFresh(connectedAt = 0L, now = 500L)) // never connected
        // It fits a status wait, so a settled device with no offline voice still answers in time.
        assertTrue(VoiceRules.ENGINE_FRESH_MS < VoiceRules.STATUS_WAIT_MS)
    }

    @Test
    fun aBindThatFailsAtOnceIsRetriedOnlyWhileAPauseStillFitsTheWait() {
        val until = 1000L + VoiceRules.STATUS_WAIT_MS
        assertTrue(VoiceRules.retryBind(now = 1200L, until = until)) // QA: failed 0.2 s in, after a TTS force-stop
        assertTrue(VoiceRules.retryBind(now = until - VoiceRules.BIND_RETRY_MS - 1, until = until))
        assertFalse(VoiceRules.retryBind(now = until - VoiceRules.BIND_RETRY_MS, until = until))
        assertFalse(VoiceRules.retryBind(now = until, until = until))
        // Several retries fit in a status wait, so a service restarting for a second or two is found.
        assertTrue(VoiceRules.STATUS_WAIT_MS / VoiceRules.BIND_RETRY_MS >= 5)
    }

    @Test
    fun aBindWithoutItsInitCallbackIsHungAfterTheBound() {
        assertFalse(VoiceRules.bindStuck(startedAt = 1000L, now = 1000L))
        assertFalse(VoiceRules.bindStuck(startedAt = 1000L, now = 1000L + VoiceRules.BIND_STUCK_MS - 1))
        assertTrue(VoiceRules.bindStuck(startedAt = 1000L, now = 1000L + VoiceRules.BIND_STUCK_MS))
        // Longer than any single wait, so a slow cold bind is never dropped while a call waits on it.
        assertTrue(VoiceRules.BIND_STUCK_MS > VoiceRules.STATUS_WAIT_MS)
        assertTrue(VoiceRules.BIND_STUCK_MS >= 2 * 4000L)
    }
}
