package com.pickel.pickarecipe.main

import com.pickel.pickarecipe.main.AuthRecovery.Step
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class ShellPoliciesTest {
    private var now = 0L
    private val recovery = AuthRecovery<String>(timeoutMs = 10_000) { now }
    private val landing = "https://r.example/recipe/1"

    @Test
    fun aBurstEndsWhenTheOriginLandsNotWhenItPaints() {
        assertEquals(Step.RECOVER, recovery.expired("recipe"))
        assertEquals(Step.WAIT, recovery.expired("library"))
        assertEquals(Step.WAIT, recovery.expired("recipe"))
        assertEquals(Step.WAIT, recovery.expired("shopping"))
        assertEquals(emptySet<String>(), recovery.gateLoaded(setOf(landing)))
        assertEquals(emptySet<String>(), recovery.finished("library", landing, ok = true))
        assertEquals(emptySet<String>(), recovery.finished("recipe", "https://r.example/login", ok = true))
        assertEquals(setOf("library", "shopping"), recovery.finished("recipe", landing, ok = true))
        assertEquals(Step.RECOVER, recovery.expired("library"))
    }

    @Test
    fun anAbortedOrFailedLoadIsNoLanding() {
        recovery.expired("recipe")
        recovery.expired("library")
        recovery.gateLoaded(setOf(landing))
        assertEquals(emptySet<String>(), recovery.finished("recipe", landing, ok = false))
        assertEquals(Step.WAIT, recovery.expired("shopping"))
        assertEquals(setOf("library", "shopping"), recovery.finished("recipe", landing, ok = true))
    }

    @Test
    fun aTimedOutAttemptsGateResultIsStale() {
        recovery.expired("recipe")
        val first = recovery.attempt
        assertTrue(recovery.isCurrent(first))
        now = 10_000
        assertEquals(Step.RECOVER, recovery.expired("library"))
        val second = recovery.attempt
        assertFalse(recovery.isCurrent(first))
        assertTrue(recovery.isCurrent(second))
        recovery.gateLoaded(setOf(landing))
        assertFalse(recovery.isCurrent(second))
        assertEquals(emptySet<String>(), recovery.finished("recipe", landing, ok = true))
        assertEquals(Step.WAIT, recovery.expired("recipe"))
        assertEquals(setOf("recipe"), recovery.finished("library", landing, ok = true))
    }

    @Test
    fun aBurstThatNeverLandsTimesOut() {
        recovery.expired("recipe")
        recovery.expired("library")
        recovery.gateLoaded(setOf(landing))
        now = 9_999
        assertEquals(Step.WAIT, recovery.expired("shopping"))
        now = 10_000
        assertEquals(Step.RECOVER, recovery.expired("shopping"))
        assertEquals(emptySet<String>(), recovery.finished("recipe", landing, ok = true))
    }

    @Test
    fun anEmptyGateNeedsASignInAndReloadsNothingUntilOne() {
        assertEquals(Step.RECOVER, recovery.expired("recipe"))
        assertTrue(recovery.gateEmpty())
        assertFalse(recovery.gateEmpty())
        assertEquals(Step.WAIT, recovery.expired("library"))
        assertEquals(emptySet<String>(), recovery.signInFinished(signedIn = false))
        now = 60_000
        assertEquals(Step.WAIT, recovery.expired("recipe"))
        assertEquals(setOf("recipe", "library"), recovery.signInFinished(signedIn = true))
        assertEquals(Step.RECOVER, recovery.expired("recipe"))
    }

    @Test
    fun aGateLoadThatExpiresAgainNeedsASignIn() {
        recovery.expired("recipe")
        recovery.gateLoaded(setOf(landing))
        assertEquals(Step.SIGN_IN, recovery.expired("recipe"))
        assertEquals(emptySet<String>(), recovery.finished("recipe", landing, ok = true))
        assertEquals(setOf("recipe"), recovery.signInFinished(signedIn = true))
    }

    @Test
    fun aFailedReconnectEndsTheBurstAndHandsItsScreensToRetry() {
        assertEquals(Step.RECOVER, recovery.expired("recipe"))
        assertEquals(Step.WAIT, recovery.expired("library"))
        assertEquals(setOf("recipe", "library"), recovery.failed())
        // Never stuck: the next expiry recovers again, and a second failed() changes nothing.
        assertEquals(emptySet<String>(), recovery.failed())
        assertEquals(Step.RECOVER, recovery.expired("library"))
        recovery.gateLoaded(setOf(landing))
        assertEquals(Step.SIGN_IN, recovery.expired("library"))
        assertEquals(setOf("library"), recovery.failed())
        assertEquals(Step.RECOVER, recovery.expired("recipe"))
    }

    @Test
    fun aGateWaitingForRetryAfterDoesNotTimeOut() {
        recovery.expired("recipe")
        val attempt = recovery.attempt
        recovery.gateWaiting(55_000)
        now = 64_999
        assertEquals(Step.WAIT, recovery.expired("library"))
        assertTrue(recovery.isCurrent(attempt))
        now = 65_000
        assertEquals(Step.RECOVER, recovery.expired("library"))
        assertFalse(recovery.isCurrent(attempt))
    }

    @Test
    fun aRemovedOriginReleasesTheScreensWaitingForIt() {
        recovery.expired("recipe")
        recovery.expired("library")
        assertEquals(emptySet<String>(), recovery.removed("recipe"))
        assertEquals(setOf("library"), recovery.gateLoaded(setOf(landing)))

        recovery.expired("cook")
        recovery.expired("shopping")
        recovery.gateLoaded(setOf(landing))
        assertEquals(setOf("shopping"), recovery.removed("cook"))
        assertEquals(Step.RECOVER, recovery.expired("library"))
    }

    @Test
    fun toastsWaitForTheOneOnScreen() {
        val queue = ToastQueue<String> { it.substringBefore(':') }
        assertEquals("error:job failed", queue.offer("error:job failed"))
        assertNull(queue.offer("saved:recipe saved"))
        assertNull(queue.offer("error:job failed again"))
        assertNull(queue.offer("saved:recipe saved again"))
        assertEquals("saved:recipe saved", queue.dismissed())
        assertNull(queue.dismissed())
        assertEquals("error:later", queue.offer("error:later"))
    }

    @Test
    fun aWithdrawnToastLeavesTheQueue() {
        val queue = ToastQueue<String> { it.substringBefore(':') }
        assertEquals("error:job failed", queue.offer("error:job failed"))
        assertNull(queue.offer("reconnect:couldn't reconnect"))
        assertFalse(queue.withdraw("reconnect"))
        assertNull(queue.dismissed())
        assertEquals("reconnect:again", queue.offer("reconnect:again"))
        assertTrue(queue.withdraw("reconnect"))
        assertNull(queue.dismissed())
        assertFalse(queue.withdraw("reconnect"))
    }

    @Test
    fun everyRootMessageGetsOneReply() {
        for (event in ROOT_EVENTS) assertEquals(JsonObject(emptyMap()), rootReply(event))
        assertEquals(JsonPrimitive("unsupported"), rootReply("language")["error"])
        assertEquals(JsonPrimitive("unsupported"), rootReply("nope")["error"])
    }

    @Test
    fun aShellRunsOnlyWithProfilesAndASignedInSessionForItsServer() {
        val server = "https://a.example.test"
        assertEquals(ShellStart.Run(server, "p_1"), shellStart(server, server, "p_1", multiProfile = true))
        assertEquals(ShellStart.UpdateWebView, shellStart(server, server, "p_1", multiProfile = false))
        assertEquals(ShellStart.Relaunch, shellStart(null, server, "p_1", multiProfile = true))
        assertEquals(ShellStart.Relaunch, shellStart(server, null, null, multiProfile = true))
        assertEquals(ShellStart.Relaunch, shellStart(server, "https://b.example.test", "p_1", multiProfile = true))
        // Even without a session, a WebView without profiles blocks first: nothing ever loads in the default one.
        assertEquals(ShellStart.UpdateWebView, shellStart(server, null, null, multiProfile = false))
    }
}
