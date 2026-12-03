package com.pickel.pickarecipe.web

import com.pickel.pickarecipe.nav.feel.FailureKind
import com.pickel.pickarecipe.nav.feel.LoadFailure
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

class PathUnderTest {
    @Test
    fun keepsPathAndQueryUnderTheServer() {
        assertEquals("/library/1?x=2", pathUnder("https://r.example", "https://r.example/library/1?x=2#notes"))
        assertEquals("/", pathUnder("https://r.example", "https://r.example"))
        assertEquals("/?q", pathUnder("https://r.example", "https://r.example?q"))
        assertEquals("/library", pathUnder("https://r.example/recipes", "https://r.example/recipes/library"))
        assertEquals("/x", pathUnder("https://r.example", "https://r.example:8443/x"))
    }

    @Test
    fun aNetworkRecoveryNeverResendsAHandoffCode() {
        val server = "https://r.example/recipes"
        val code = "$server/auth/app-session?code=SYNTHETIC-code&next=/library"
        val restart = restartTarget(server, code, "$server/library")
        assertEquals("$server/library", restart)
        // Connectivity dropped while the code was being redeemed; back online, the content path loads instead.
        assertEquals("$server/library", networkRetry(server, LoadFailure(FailureKind.NETWORK, "-2", code), restart))
        assertEquals("$server/", restartTarget(server, code, null))
        assertEquals("$server/planner", networkRetry(server, LoadFailure(FailureKind.NETWORK, "-2", "$server/planner"), restart))
        assertNull(networkRetry(server, LoadFailure(FailureKind.HTTP, "500", "$server/planner"), restart))
        assertNull(networkRetry(server, null, restart))
        assertEquals("$server/planner", restartTarget(server, "$server/planner", "$server/library"))
    }

    @Test
    fun aRehandoffReturnsToTheTabsOwnPage() {
        val server = "https://r.example/recipes"
        assertEquals("/recipes/5?tab=notes", rehandoffNext(server, "$server/recipes/5?tab=notes", "/shopping"))
        // Still on a handoff's one-time URL: its content fallback, which restartUrl already is.
        assertEquals("/library", rehandoffNext(server, restartTarget(server, "$server/auth/app-session?code=x", "$server/library"), "/shopping"))
        assertEquals("/shopping", rehandoffNext(server, "", "/shopping"))
    }
}
