package com.pickel.pickarecipe.share

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class NetworkLossTest {
    private val wifi = "wifi"
    private val cell = "cell"
    private val loss = NetworkLoss(graceMillis = 5_000).apply { available(wifi) }

    @Test
    fun `airplane mode gives the upload up once the grace period has passed`() {
        loss.lost(wifi, now = 1_000)
        assertEquals(6_000, loss.checkAt(1_000))
        assertFalse(loss.gone(5_999))
        assertTrue(loss.gone(6_000))
    }

    @Test
    fun `wifi to mobile data, lost first, never gives it up`() {
        loss.lost(wifi, now = 1_000)
        loss.available(cell)
        assertFalse(loss.gone(60_000))
    }

    @Test
    fun `wifi to mobile data, the new default first, never gives it up`() {
        loss.available(cell)
        loss.lost(wifi, now = 1_000)
        assertFalse(loss.gone(60_000))
    }

    @Test
    fun `a network back within the grace period keeps the upload, and a later loss starts its own`() {
        loss.lost(wifi, now = 0)
        loss.available(wifi)
        loss.lost(wifi, now = 4_000)
        // The first loss's check finds a network gone for only 1 s.
        assertFalse(loss.gone(5_000))
        assertTrue(loss.gone(9_000))
    }

    @Test
    fun `a new default network is a switch, the same one back is not, and the first report is neither`() {
        val fresh = NetworkLoss(graceMillis = 5_000)
        assertFalse(fresh.available(wifi))
        assertFalse(fresh.available(wifi))
        assertTrue(fresh.available(cell))
        fresh.lost(cell, now = 0)
        assertFalse(fresh.available(cell))
        fresh.lost(cell, now = 1_000)
        assertTrue(fresh.available(wifi))
    }

    @Test
    fun `nothing is lost before a network was ever reported`() {
        val fresh = NetworkLoss(graceMillis = 5_000)
        assertFalse(fresh.gone(60_000))
        fresh.lost(wifi, now = 0)
        assertFalse(fresh.gone(60_000))
    }
}
