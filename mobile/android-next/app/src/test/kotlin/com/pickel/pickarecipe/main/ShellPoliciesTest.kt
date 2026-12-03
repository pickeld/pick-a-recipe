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
    private val recovery = AuthRecovery<String>(cooldownMs = 30_000) { now }

    @Test
    fun aBurstOfExpiriesSharesOneRecovery() {
        assertEquals(Step.RECOVER, recovery.expired("recipe"))
        assertEquals(Step.WAIT, recovery.expired("library"))
        assertEquals(Step.WAIT, recovery.expired("recipe"))
        assertEquals(Step.WAIT, recovery.expired("shopping"))
        assertEquals(emptySet<String>(), recovery.gateLoaded())
        assertEquals(emptySet<String>(), recovery.rendered("library"))
        assertEquals(setOf("library", "shopping"), recovery.rendered("recipe"))
        assertEquals(Step.RECOVER, recovery.expired("library"))
    }

    @Test
    fun anEmptyGateOpensSignInOnceAndKeepsEveryScreen() {
        assertEquals(Step.RECOVER, recovery.expired("recipe"))
        assertTrue(recovery.gateEmpty())
        assertFalse(recovery.gateEmpty())
        assertEquals(Step.WAIT, recovery.expired("library"))
        assertEquals(emptySet<String>(), recovery.rendered("recipe"))
        assertEquals(setOf("recipe", "library"), recovery.signInFinished(signedIn = true))
    }

    @Test
    fun aGateLoadThatExpiresAgainGoesToSignIn() {
        recovery.expired("recipe")
        recovery.gateLoaded()
        assertEquals(Step.SIGN_IN, recovery.expired("recipe"))
        assertEquals(setOf("recipe"), recovery.signInFinished(signedIn = true))
    }

    @Test
    fun aCancelledSignInReloadsNothing() {
        recovery.expired("recipe")
        recovery.gateEmpty()
        assertEquals(emptySet<String>(), recovery.signInFinished(signedIn = false))
    }

    @Test
    fun soonAfterASignInItAsksInsteadOfOpeningItAgain() {
        recovery.expired("recipe")
        recovery.gateEmpty()
        recovery.signInFinished(signedIn = true)
        now = 29_999
        assertEquals(Step.ASK, recovery.expired("recipe"))
        assertEquals(Step.WAIT, recovery.expired("library"))
        assertTrue(recovery.askAccepted())
        assertFalse(recovery.askAccepted())
        now = 31_000
        assertEquals(setOf("recipe", "library"), recovery.signInFinished(signedIn = true))
        now = 70_000
        assertEquals(Step.RECOVER, recovery.expired("recipe"))
    }

    @Test
    fun anIgnoredPromptEndsTheBurst() {
        recovery.expired("recipe")
        recovery.gateEmpty()
        recovery.signInFinished(signedIn = true)
        assertEquals(Step.ASK, recovery.expired("recipe"))
        recovery.askIgnored()
        assertEquals(Step.ASK, recovery.expired("recipe"))
    }

    @Test
    fun aRemovedOriginReleasesTheScreensWaitingForIt() {
        recovery.expired("recipe")
        recovery.expired("library")
        assertEquals(emptySet<String>(), recovery.removed("recipe"))
        assertEquals(setOf("library"), recovery.gateLoaded())

        recovery.expired("cook")
        recovery.expired("shopping")
        recovery.gateLoaded()
        assertEquals(setOf("shopping"), recovery.removed("cook"))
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
    fun everyRootMessageGetsOneReply() {
        for (event in ROOT_EVENTS) assertEquals(JsonObject(emptyMap()), rootReply(event))
        assertEquals(JsonPrimitive("unsupported"), rootReply("language")["error"])
        assertEquals(JsonPrimitive("unsupported"), rootReply("nope")["error"])
    }
}
