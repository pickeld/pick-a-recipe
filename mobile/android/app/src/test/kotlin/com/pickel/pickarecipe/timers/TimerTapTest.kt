package com.pickel.pickarecipe.timers

import com.pickel.pickarecipe.launch.BlockReason
import com.pickel.pickarecipe.launch.LaunchState
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

/** The cook-path check on a notification's extras, and holding a cold-start tap until the gate opens. */
class TimerTapTest {
    private val server = "https://a.test"

    @Test
    fun onlyACookPathPasses() {
        assertEquals("/library/7/cook", TimerTap.cookPath("/library/7/cook"))
        assertEquals("/library/ab_C-9/cook", TimerTap.cookPath("/library/ab_C-9/cook"))
        listOf(
            null, "", "/", "/library/7", "/library/7/cook/", "/library//cook", "/library/7/cook?x=1",
            "/library/7/cook#t", "/share/abc", "/settings", "/auth/app-session?code=x", "/logout",
            "//evil.test/library/7/cook", "https://evil.test/library/7/cook", "library/7/cook",
            "/library/../auth/cook", "/library/%2e%2e/cook", "/library/a%2Fb/cook", "/library/7%20/cook",
            "/library/7/cook\n", "/api/library/7/cook", "/library/7/../../logout",
        ).forEach { assertNull("accepted $it", TimerTap.cookPath(it)) }
    }

    @Test
    fun onlyTheTimersOwnServer() {
        assertEquals("/library/7/cook", TimerTap.tapPath("/library/7/cook", server, server))
        assertNull(TimerTap.tapPath("/library/7/cook", server, "https://b.test"))
        assertNull(TimerTap.tapPath("/library/7/cook", null, server))
        assertNull(TimerTap.tapPath("/share/abc", server, server))
    }

    @Test
    fun aPushTapOpensAnyContentPathOnItsOwnServer() {
        assertEquals("/jobs/abc", TimerTap.tapPath("/jobs/abc", server, server, any = true))
        assertEquals("/history?job=7", TimerTap.Held("/history?job=7", server, any = true).at(server))
        assertNull(TimerTap.tapPath("/jobs/abc", server, "https://b.test", any = true))
        listOf(null, "", "jobs/abc", "//evil.test/jobs", "/auth/app-session?code=x", "/logout", "/api/push", "/jobs/%2e%2e/logout", "/a\nb")
            .forEach { assertNull("accepted $it", TimerTap.tapPath(it, server, server, any = true)) }
        // A timer tap stays cook-only.
        assertNull(TimerTap.Held("/jobs/abc", server).at(server))
    }

    @Test
    fun aHeldTapOpensNothingBeforeTheGateOpens() {
        val tap = TimerTap.Held("/library/7/cook", server)
        listOf(
            LaunchState.Reading,
            LaunchState.Saving,
            LaunchState.Picker(),
            LaunchState.Checking(server),
            LaunchState.Working(),
            LaunchState.Blocked(BlockReason.ServerTooOld),
            LaunchState.ConfirmServerChange(server, "https://b.test"),
        ).forEach { assertNull("released at $it", tap.release(it)) }
    }

    @Test
    fun aHeldTapOpensItsCookPageOnceTheGateOpens() {
        assertEquals("/library/7/cook", TimerTap.Held("/library/7/cook", server).release(LaunchState.Ready(server)))
    }

    @Test
    fun aHeldTapIsDroppedOnAnotherServerOrAnotherShape() {
        // The user picked another server during startup: that server never opens this timer's page.
        assertNull(TimerTap.Held("/library/7/cook", server).release(LaunchState.Ready("https://b.test")))
        assertNull(TimerTap.Held("/settings", server).release(LaunchState.Ready(server)))
        assertNull(TimerTap.Held("//evil.test/x", server).release(LaunchState.Ready(server)))
    }

    @Test
    fun theShellOpensTheHeldPageOnlyAfterTheFirstPageLandsSignedIn() {
        val held = TimerTap.HeldOpen("/library/7/cook")
        // Still in the handoff, a failed load, the login page, or another origin: keep holding.
        assertNull(held.take(server, "$server/auth/app-session?code=x&next=/", ok = true))
        assertNull(held.take(server, "$server/", ok = false))
        assertNull(held.take(server, "$server/login?next=/", ok = true))
        assertNull(held.take(server, "https://b.test/", ok = true))
        // Landed on content: open it, once.
        assertEquals("/library/7/cook", held.take(server, "$server/", ok = true))
        assertNull(held.take(server, "$server/library/7/cook", ok = true))
    }

    @Test
    fun `a held open reports what is still pending, for a recreation to keep`() {
        val server = "https://a.test"
        val held = TimerTap.HeldOpen("/library/7/cook")
        assertEquals("/library/7/cook", held.pending)
        held.take(server, "$server/login", ok = true)
        assertEquals("/library/7/cook", held.pending)
        held.take(server, "$server/", ok = true)
        assertNull(held.pending)
    }
}
