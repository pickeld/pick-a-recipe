package com.pickel.pickarecipe.nav.feel

import com.pickel.pickarecipe.nav.feel.RendererRecovery.Action
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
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
    fun oneDeathAcrossEveryWebViewIsOneIncident() {
        var now = 0L
        val recovery = RendererRecovery({ now }, limit = 1)
        // Eight screens and the standby all hear about the same death.
        repeat(8) { assertEquals(Action.RECREATE, recovery.onGone(standby = false)); now += 100 }
        assertEquals(Action.REFILL_STANDBY, recovery.onGone(standby = true))
    }

    @Test
    fun repeatedDeathsStopTheReloadLoop() {
        var now = 0L
        val recovery = RendererRecovery({ now }, limit = 2, windowMs = 60_000, burstMs = 2_000)
        assertEquals(Action.RECREATE, recovery.onGone(false))
        now += 10_000
        assertEquals(Action.REFILL_STANDBY, recovery.onGone(true))
        now += 10_000
        assertEquals(Action.SHOW_ERROR, recovery.onGone(false))
        assertEquals(Action.DROP_STANDBY, recovery.onGone(true))
    }

    @Test
    fun oldIncidentsLeaveTheWindow() {
        var now = 0L
        val recovery = RendererRecovery({ now }, limit = 1, windowMs = 60_000)
        assertEquals(Action.RECREATE, recovery.onGone(false))
        now += 60_000
        assertEquals(Action.RECREATE, recovery.onGone(false))
        now += 5_000
        assertEquals(Action.SHOW_ERROR, recovery.onGone(false))
    }
}
