package com.pickel.pickarecipe.auth

import androidx.browser.auth.AuthTabIntent
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

class BrowserChoiceTest {
    @Test
    fun prefersChromeOnlyWhenItSupportsAuthTab() {
        val providers = listOf("org.mozilla.firefox", "com.android.chrome")
        assertEquals(BrowserChoice("com.android.chrome", true), chooseBrowser(providers, "org.mozilla.firefox") { true })
        assertEquals(
            BrowserChoice("org.mozilla.firefox", false),
            chooseBrowser(providers, "org.mozilla.firefox") { false },
        )
        assertEquals(BrowserChoice("org.mozilla.firefox", false), chooseBrowser(providers, "not.a.provider") { false })
        assertNull(chooseBrowser(emptyList(), "org.mozilla.firefox") { true })
    }

    @Test
    fun mapsAuthTabResults() {
        val uri = "par://auth/callback?code=c&state=s"
        assertEquals(BrowserOutcome.Callback(uri), authTabOutcome(AuthTabIntent.RESULT_OK, uri))
        assertEquals(BrowserOutcome.Failed, authTabOutcome(AuthTabIntent.RESULT_OK, null))
        assertEquals(BrowserOutcome.Cancelled, authTabOutcome(AuthTabIntent.RESULT_CANCELED, uri))
        for (code in listOf(
            AuthTabIntent.RESULT_VERIFICATION_FAILED,
            AuthTabIntent.RESULT_VERIFICATION_TIMED_OUT,
            AuthTabIntent.RESULT_UNKNOWN_CODE,
            42,
        )) {
            assertEquals(BrowserOutcome.Failed, authTabOutcome(code, uri))
        }
    }
}
