package com.pickel.pickarecipe.timers

import com.pickel.pickarecipe.bridge.handlers.ChromeHandlers
import com.pickel.pickarecipe.bridge.handlers.commandOutcome
import com.pickel.pickarecipe.bridge.handlers.timerAdd
import com.pickel.pickarecipe.bridge.handlers.timerId
import com.pickel.pickarecipe.bridge.handlers.timerStart
import com.pickel.pickarecipe.bridge.handlers.TimerStart
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class TimerHandlersTest {
    private fun json(raw: String) = Json.parseToJsonElement(raw) as JsonObject

    @Test
    fun everyContractEventIsRegistered() {
        val events = listOf("start", "toggle", "add", "remove", "list").map { "timers.$it" }
        assertTrue(ChromeHandlers.ALL.keys.containsAll(events))
    }

    @Test
    fun anUnsavedCommandAnswersCommandFailed() {
        assertEquals(json("""{"ok":true}"""), commandOutcome(true))
        assertEquals(json("""{"ok":false,"error":"commandFailed"}"""), commandOutcome(false))
    }

    @Test
    fun parsesAStart() {
        assertEquals(
            TimerStart("1-ab", 90.0, "Rest", "Bread"),
            timerStart(json("""{"id":"1-ab","seconds":90,"label":"Rest","recipe":"Bread"}""")),
        )
        assertEquals("", timerStart(json("""{"id":"1","seconds":5,"label":"L","recipe":""}"""))?.recipe)
    }

    @Test
    fun refusesAStartWithoutUsableSecondsOrFields() {
        assertNull(timerStart(json("""{"id":"1","seconds":0,"label":"L","recipe":"R"}""")))
        assertNull(timerStart(json("""{"id":"1","seconds":-5,"label":"L","recipe":"R"}""")))
        assertNull(timerStart(json("""{"id":"1","seconds":"60","label":"L","recipe":"R"}""")))
        assertNull(timerStart(json("""{"id":"1","seconds":90000,"label":"L","recipe":"R"}""")))
        assertNull(timerStart(json("""{"id":"","seconds":60,"label":"L","recipe":"R"}""")))
        assertNull(timerStart(json("""{"id":"1","seconds":60,"recipe":"R"}""")))
    }

    @Test
    fun parsesIdsAndAddedTime() {
        assertEquals("x", timerId(json("""{"id":"x"}""")))
        assertNull(timerId(json("""{"id":3}""")))
        assertEquals("x" to 60.0, timerAdd(json("""{"id":"x","seconds":60}""")))
        assertNull(timerAdd(json("""{"id":"x"}""")))
    }

    @Test
    fun aTapOpensCookModeForTheRecipeItStartedOn() {
        val server = "http://192.168.1.5:5000"
        assertEquals("/library/7/cook", TimerTap.openPath(server, "$server/library/7/cook?servings=2"))
        assertEquals("/library/7/cook", TimerTap.openPath(server, "$server/library/7"))
        assertEquals("/share/abc", TimerTap.openPath(server, "$server/share/abc"))
        assertEquals("/library/7/cook", TimerTap.openPath("https://h.test/recipes", "https://h.test/recipes/library/7"))
    }

    @Test
    fun aTapOpensOnlyOnTheServerItStartedOn() {
        assertEquals("/library/7/cook", TimerTap.tapPath("/library/7/cook", "https://a.test", "https://a.test"))
        assertNull(TimerTap.tapPath("/library/7/cook", "https://a.test", "https://b.test"))
        assertNull(TimerTap.tapPath("//evil.test/x", "https://a.test", "https://a.test"))
        assertNull(TimerTap.tapPath(null, null, "https://a.test"))
    }
}
