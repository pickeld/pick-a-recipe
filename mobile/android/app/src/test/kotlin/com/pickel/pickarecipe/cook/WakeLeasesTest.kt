package com.pickel.pickarecipe.cook

import android.content.pm.ActivityInfo
import com.pickel.pickarecipe.bridge.handlers.wakeLockRequest
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class WakeLeasesTest {
    private val cook = "/library/7/cook"

    @Test
    fun heldUntilTheLastLeaseIsReleased() {
        val leases = WakeLeases<String>()
        leases.take("a", "l1", cook)
        leases.take("a", "l2", cook)
        leases.release("a", "l1")
        assertTrue(leases.held)
        leases.release("a", "l2")
        assertFalse(leases.held)
    }

    @Test
    fun releasingAnUnknownLeaseChangesNothing() {
        val leases = WakeLeases<String>()
        leases.take("a", "l1", cook)
        leases.release("a", "other")
        leases.release("b", "l1")
        assertTrue(leases.held)
    }

    @Test
    fun aGoneDocumentDropsOnlyItsOwnLeases() {
        val leases = WakeLeases<String>()
        leases.take("a", "l1", cook)
        leases.take("b", "l2", cook)
        leases.drop("a")
        assertTrue(leases.held)
        leases.drop("b")
        assertFalse(leases.held)
    }

    @Test
    fun leavingThePathEndsItsLeaseButAQueryChangeDoesNot() {
        val leases = WakeLeases<String>()
        leases.take("a", "l1", WakeLeases.pathOf("http://192.168.1.5:5000/library/7/cook"))
        leases.visited("a", WakeLeases.pathOf("http://192.168.1.5:5000/library/7/cook?servings=2"))
        assertTrue(leases.held)
        leases.visited("a", WakeLeases.pathOf("http://192.168.1.5:5000/library/7"))
        assertFalse(leases.held)
    }

    @Test
    fun anotherPageVisitingLeavesTheLeaseAlone() {
        val leases = WakeLeases<String>()
        leases.take("a", "l1", cook)
        leases.visited("b", "/library")
        assertTrue(leases.held)
    }

    @Test
    fun pathOfIgnoresQueryAndFragmentAndSurvivesJunk() {
        assertEquals("/library/7/cook", WakeLeases.pathOf("https://x.test/library/7/cook?servings=2#step-3"))
        assertEquals("", WakeLeases.pathOf("not a url"))
        assertEquals("", WakeLeases.pathOf(null))
    }

    @Test
    fun theScreenStaysOnOnlyWhileHeldAndStarted() {
        assertTrue(keepScreenOn(held = true, started = true))
        assertFalse(keepScreenOn(held = true, started = false)) // backgrounded: off, lease kept
        assertFalse(keepScreenOn(held = false, started = true))
    }

    @Test
    fun backOnScreenTheFlagReturnsOnlyIfAPageStillHoldsALease() {
        val leases = WakeLeases<String>()
        leases.take("a", "l1", cook)
        assertFalse(keepScreenOn(leases.held, started = false))
        assertTrue(keepScreenOn(leases.held, started = true))
        leases.release("a", "l1") // the web let go while hidden
        assertFalse(keepScreenOn(leases.held, started = true))
    }

    @Test
    fun parsesTheContractPayload() {
        fun parse(raw: String) = wakeLockRequest(Json.parseToJsonElement(raw) as JsonObject)
        assertEquals(WakeLockRequest(true, "ab-1"), parse("""{"enabled":true,"leaseId":"ab-1"}"""))
        assertEquals(WakeLockRequest(false, "ab-1"), parse("""{"enabled":false,"leaseId":"ab-1"}"""))
        assertNull(parse("""{"enabled":"true","leaseId":"ab-1"}"""))
        assertNull(parse("""{"enabled":true,"leaseId":""}"""))
        assertNull(parse("""{"enabled":true}"""))
    }

    @Test
    fun onlyCookModeTurnsToLandscapeOnAPhone() {
        assertEquals(ActivityInfo.SCREEN_ORIENTATION_USER, CookChrome.orientation(cook = true))
        assertEquals(ActivityInfo.SCREEN_ORIENTATION_USER_PORTRAIT, CookChrome.orientation(cook = false))
    }

    @Test
    fun aLargeScreenTurnsEverywhere() {
        assertEquals(ActivityInfo.SCREEN_ORIENTATION_USER, CookChrome.orientation(cook = false, largeScreen = true))
        assertEquals(ActivityInfo.SCREEN_ORIENTATION_USER, CookChrome.orientation(cook = true, largeScreen = true))
    }
}
