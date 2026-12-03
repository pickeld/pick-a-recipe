package com.pickel.pickarecipe.auth

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class AuthRedirectTest {
    @Test
    fun aUriWithAFragmentIsNeverForwarded() {
        assertNull(forwardableCallback("$AUTH_CALLBACK_URI#access_token=SYNTHETIC-a&refresh_token=SYNTHETIC-r"))
        assertNull(forwardableCallback("$AUTH_CALLBACK_URI?code=c&state=s#access_token=SYNTHETIC-a"))
        assertNull(forwardableCallback("$AUTH_CALLBACK_URI?code=c&state=s#"))
        assertNull(forwardableCallback("par://auth/other?code=c&state=s"))
        assertEquals(AuthCallback.Code("c", "s"), forwardableCallback("$AUTH_CALLBACK_URI?code=c&state=s"))
    }

    @Test
    fun onlyTheParsedFieldsAreForwarded() {
        val code = forwardableCallback("$AUTH_CALLBACK_URI?code=SYNTHETIC-code&state=s&extra=x")!!
        assertEquals(mapOf(EXTRA_AUTH_CODE to "SYNTHETIC-code", EXTRA_AUTH_STATE to "s"), code.extras())
        listOf(code, AuthCallback.Error("access_denied", "s"), AuthCallback.Error("invalid_request", null)).forEach {
            assertEquals(it, callbackFromExtras(it.extras()::get))
        }
        assertNull(callbackFromExtras(mapOf(EXTRA_AUTH_CODE to "c")::get))
        assertNull(callbackFromExtras(mapOf(EXTRA_AUTH_CODE to "c", EXTRA_AUTH_STATE to "s", EXTRA_AUTH_ERROR to "e")::get))
    }

    @Test
    fun anUnclaimedCallbackKeepsTheWaitAndItsCancel() {
        val wait = BrowserWait().apply { launched(); stopped() }
        wait.callbackArrived()
        assertFalse(wait.resumed())
        assertFalse(wait.callbackHandled(claimed = false, inForeground = false))
        assertTrue(wait.awaiting)
        assertTrue(wait.resumed())
        assertFalse(wait.awaiting)

        wait.apply { launched(); stopped() }
        wait.callbackArrived()
        assertFalse(wait.resumed())
        assertTrue(wait.callbackHandled(claimed = false, inForeground = true))
        assertFalse(wait.awaiting)
    }

    @Test
    fun aClaimedCallbackEndsTheWaitWithNoCancel() {
        val wait = BrowserWait().apply { launched(); stopped() }
        wait.callbackArrived()
        assertFalse(wait.resumed())
        assertFalse(wait.callbackHandled(claimed = true, inForeground = true))
        assertFalse(wait.awaiting)
        assertFalse(wait.resumed())
    }

    @Test
    fun aRotationMidCheckKeepsTheCallbacksInCheckSoNoCancelIsReported() {
        val wait = BrowserWait().apply { launched(); stopped() }
        wait.callbackArrived()
        wait.callbackArrived()

        // A rotation: the sign-in that answers them lives on.
        val rotated = BrowserWait.restore(wait.save("p1"), "p1")
        assertFalse(rotated.resumed())
        assertFalse(rotated.callbackHandled(claimed = false, inForeground = true))
        assertTrue(rotated.awaiting)
        assertFalse(rotated.callbackHandled(claimed = true, inForeground = true))
        assertFalse(rotated.awaiting)

        // Process death: nothing will answer them, so the cancel is due.
        assertTrue(BrowserWait.restore(wait.save("p1"), "p2").resumed())
        assertFalse(BrowserWait.restore(null, "p1").awaiting)
    }
}
