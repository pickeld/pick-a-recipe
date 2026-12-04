package com.pickel.pickarecipe.nav.feel

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertSame
import org.junit.Assert.assertTrue
import org.junit.Test

class LoadErrorsTest {
    private val url = "https://recipes.example/library"

    @Test
    fun onlyMainFrameNetworkErrorsShowTheView() {
        assertEquals(
            LoadFailure(FailureKind.NETWORK, "net -2 net::ERR_NAME_NOT_RESOLVED", url),
            LoadErrorPolicy.network(mainFrame = true, errorCode = -2, description = "net::ERR_NAME_NOT_RESOLVED", url = url),
        )
        assertEquals("net -6", LoadErrorPolicy.network(true, -6, "", url)?.code)
        assertNull(LoadErrorPolicy.network(mainFrame = false, errorCode = -2, description = null, url = url))
    }

    @Test
    fun unsupportedSchemesAndAbortedLoadsAreNotFailures() {
        assertNull(LoadErrorPolicy.network(true, -10, "net::ERR_UNKNOWN_URL_SCHEME", url))
        assertNull(LoadErrorPolicy.network(true, -1, "net::ERR_ABORTED", url))
        assertEquals(FailureKind.NETWORK, LoadErrorPolicy.network(true, -1, "net::ERR_FAILED", url)?.kind)
    }

    @Test
    fun onlyMainFrameServerErrorsShowTheView() {
        assertEquals(LoadFailure(FailureKind.HTTP, "HTTP 502", url), LoadErrorPolicy.http(true, 502, url))
        assertEquals(FailureKind.HTTP, LoadErrorPolicy.http(true, 500, url)?.kind)
        assertNull(LoadErrorPolicy.http(true, 404, url))
        assertNull(LoadErrorPolicy.http(true, 499, url))
        assertNull(LoadErrorPolicy.http(false, 503, url))
    }

    @Test
    fun aServerErrorWhileOfflineIsTheConnection() {
        // Offline loads come from the cache, so a 5xx there never reached the server.
        assertEquals(LoadFailure(FailureKind.NETWORK, "HTTP 503", url), LoadErrorPolicy.http(true, 503, url, offline = true))
        assertEquals(FailureKind.HTTP, LoadErrorPolicy.http(true, 503, url, offline = false)?.kind)
        assertNull(LoadErrorPolicy.http(true, 404, url, offline = true))
        assertNull(LoadErrorPolicy.http(false, 503, url, offline = true))
    }

    @Test
    fun sslErrorsShowTheViewOnlyForTheServersOwnOrigin() {
        assertEquals(LoadFailure(FailureKind.SSL, "SSL 3", url), LoadErrorPolicy.ssl(sameOrigin = true, primaryError = 3, url = url))
        assertNull(LoadErrorPolicy.ssl(sameOrigin = false, primaryError = 3, url = "https://cdn.example/a.png"))
    }

    @Test
    fun rendererFailureKeepsTheUrl() {
        assertEquals(LoadFailure(FailureKind.RENDERER, "renderer gone", url), LoadErrorPolicy.renderer(url))
    }

    @Test
    fun offlineStartLoadsPreferTheCache() {
        // WebSettings.LOAD_CACHE_ELSE_NETWORK and LOAD_DEFAULT.
        assertEquals(1, LoadErrorPolicy.startCacheMode(offline = true))
        assertEquals(-1, LoadErrorPolicy.startCacheMode(offline = false))
    }

    @Test
    fun backToBackDeathsAreNotMergedIntoOne() {
        // A page that kills its renderer on every load dies well under 2 s apart.
        var now = 0L
        val budget = RendererBudget({ now }, limit = 2, windowMs = 60_000)
        assertTrue(budget.onDeath())
        now += 300
        assertTrue(budget.onDeath())
        now += 300
        assertFalse(budget.onDeath())
        now += 300
        assertFalse(budget.onDeath())
        assertFalse(budget.allowed)
    }

    @Test
    fun aSlowLoopIsBoundedToo() {
        var now = 0L
        val budget = RendererBudget({ now }, limit = 2, windowMs = 60_000)
        assertTrue(budget.onDeath())
        now += 20_000
        assertTrue(budget.onDeath())
        now += 20_000
        assertFalse(budget.onDeath())
    }

    @Test
    fun oldDeathsLeaveTheWindow() {
        var now = 0L
        val budget = RendererBudget({ now }, limit = 1, windowMs = 60_000)
        assertTrue(budget.onDeath())
        now += 60_000
        assertTrue(budget.onDeath())
        now += 5_000
        assertFalse(budget.onDeath())
        now += 54_000 // Deaths at 60 s and 65 s are both still inside.
        assertFalse(budget.allowed)
        now += 1_000 // The 60 s one leaves.
        assertTrue(budget.allowed)
    }

    @Test
    fun retryStartsAFreshBudget() {
        val budget = RendererBudget({ 0L }, limit = 2)
        repeat(3) { budget.onDeath() }
        assertFalse(budget.allowed)
        budget.reset()
        assertTrue(budget.allowed)
        assertTrue(budget.onDeath())
    }

    @Test
    fun defaultBudgetIsTwoRebuildsPerMinute() {
        var now = 0L
        val budget = RendererBudget({ now })
        assertTrue(budget.onDeath())
        assertTrue(budget.onDeath())
        assertFalse(budget.onDeath())
        now += 60_000
        assertTrue(budget.allowed)
    }

    @Test
    fun aSpentBudgetStaysParkedUntilRetry() {
        var now = 0L
        val budget = RendererBudget({ now })
        repeat(2) { assertTrue(budget.onDeath()) }
        assertFalse(budget.parked)
        assertFalse(budget.onDeath())
        assertTrue(budget.parked)
        now += 10 * 60_000
        assertTrue(budget.allowed)
        assertTrue(budget.parked)
        budget.reset()
        assertFalse(budget.parked)
    }

    @Test
    fun aParkedScreenIsStillParkedWhenItsPageIsRebuilt() {
        var now = 0L
        val budgets = RendererBudgets<String> { now }
        val first = budgets.of("screen-1")
        repeat(3) { first.onDeath() }
        // Unloaded while hidden, then shown again much later: the new page asks by screen id.
        now += 10 * 60_000
        assertSame(first, budgets.of("screen-1"))
        assertTrue(budgets.of("screen-1").parked)
        assertFalse(budgets.of("screen-2").parked)
    }

    @Test
    fun aRemovedScreenForgetsItsBudget() {
        val budgets = RendererBudgets<String> { 0L }
        repeat(3) { budgets.of("screen-1").onDeath() }
        budgets.removed("screen-1")
        assertFalse(budgets.of("screen-1").parked)
        assertTrue(budgets.of("screen-1").onDeath())
    }

    @Test
    fun aScreenThatNeverRendersOfflineIsANetworkFailure() {
        // Retried once back online, as any network failure is.
        assertEquals(FailureKind.NETWORK, LoadErrorPolicy.unrendered(url).kind)
        assertEquals(url, LoadErrorPolicy.unrendered(url).url)
    }

    @Test
    fun tryingAgainStaysUpForItsMinimumBeforeAFailureReplacesIt() {
        // An offline reload fails in the same moment: the failure waits the whole minimum.
        assertEquals(RETRY_MIN_MS, retryHoldMs(startedAt = 1_000, now = 1_000))
        assertEquals(RETRY_MIN_MS - 400, retryHoldMs(startedAt = 1_000, now = 1_400))
        // A failure after the minimum (or the 15 s cap) shows at once.
        assertEquals(0L, retryHoldMs(startedAt = 1_000, now = 1_000 + RETRY_MIN_MS))
        assertEquals(0L, retryHoldMs(startedAt = 1_000, now = 16_000))
        // A clock that went backwards never holds longer than the minimum.
        assertEquals(RETRY_MIN_MS, retryHoldMs(startedAt = 5_000, now = 1_000))
    }
}
