package com.pickel.pickarecipe.share

import androidx.lifecycle.SavedStateHandle
import com.pickel.pickarecipe.auth.Session
import com.pickel.pickarecipe.auth.TokenPair
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.test.UnconfinedTestDispatcher
import kotlinx.coroutines.test.resetMain
import kotlinx.coroutines.test.setMain
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class VideoUploadsTest {
    private fun waits(vararg outcomes: ShareOutcome, bound: Boolean = true, first: Long = 0): Pair<ShareOutcome, List<Long>> {
        val queue = ArrayDeque(outcomes.toList())
        val waited = mutableListOf<Long>()
        val end = runBlocking { uploadWithWaits({ queue.removeFirst() }, { bound }, first, wait = { waited += it }) }
        return end to waited
    }

    @Test
    fun `a wait left from the sheet's last try is waited out in the service, then the account is checked`() {
        assertEquals(ShareOutcome.Started("job-7") to listOf(42_000L), waits(ShareOutcome.Started("job-7"), first = 42_000))
        assertEquals(ShareOutcome.Busy(0) to listOf(42_000L), waits(ShareOutcome.Started("job-7"), bound = false, first = 42_000))
    }

    @Test
    fun `the service waits out a short Retry-After and uploads again`() {
        val (end, waited) = waits(ShareOutcome.Busy(5_000), ShareOutcome.Started("job-7"))
        assertEquals(ShareOutcome.Started("job-7"), end)
        assertEquals(listOf(5_000L), waited)
    }

    @Test
    fun `a long Retry-After or a server that stays busy ends as Busy`() {
        assertEquals(ShareOutcome.Busy(60_000) to emptyList<Long>(), waits(ShareOutcome.Busy(60_000)))
        val busy = Array<ShareOutcome>(ShareViewModel.AUTO_WAITS + 1) { ShareOutcome.Busy(1_000) }
        val (end, waited) = waits(*busy)
        assertEquals(ShareOutcome.Busy(1_000), end)
        assertEquals(ShareViewModel.AUTO_WAITS, waited.size)
    }

    @Test
    fun `a 409 for this share's own earlier upload is never sent again by itself`() {
        val held = ShareOutcome.Busy(5_000, earlierTry = true)
        assertEquals(held to emptyList<Long>(), waits(held, ShareOutcome.Started("job-7")))
    }

    @Test
    fun `no repeat starts once the busy waits would pass the total cap`() {
        var clock = 0L
        val queue = ArrayDeque(List<ShareOutcome>(ShareViewModel.AUTO_WAITS + 1) { ShareOutcome.Busy(5_000) })
        val waited = mutableListOf<Long>()
        // Each upload sends the whole file again: 30 s here.
        val end = runBlocking {
            uploadWithWaits({ clock += 30_000; queue.removeFirst() }, { true }, wait = { waited += it; clock += it }, clock = { clock })
        }
        assertEquals(ShareOutcome.Busy(5_000), end)
        // 30 s, wait 5, 65 s: a third try would begin past the 60 s cap.
        assertEquals(listOf(5_000L), waited)
    }

    @Test
    fun `another account after the wait stops before the next upload, with nothing left to wait`() {
        val (end, waited) = waits(ShareOutcome.Busy(1_000), ShareOutcome.Started("job-7"), bound = false)
        assertEquals(ShareOutcome.Busy(0), end)
        assertEquals(listOf(1_000L), waited)
    }

    @Test
    fun `the notification's bar is determinate only while bytes go out`() {
        assertEquals(UploadBar.Preparing, uploadBar(null))
        assertEquals(UploadBar.Sending(0), uploadBar(0f))
        assertEquals(UploadBar.Sending(42), uploadBar(0.425f))
        assertEquals(UploadBar.Sending(99), uploadBar(0.9999f))
        assertEquals(UploadBar.Checking, uploadBar(1f))
    }

    @Test
    fun `each share has its own ongoing notification, apart from the timers' ids`() {
        assertEquals(uploadProgressId("key-1"), uploadProgressId("key-1"))
        assertFalse(uploadProgressId("key-1") == uploadProgressId("key-2"))
        assertTrue(uploadProgressId("key-1") > 3)
    }

    @OptIn(ExperimentalCoroutinesApi::class)
    @Test
    fun `a video's Busy is shown at once, since the service already waited`() {
        val session = Session("https://r", TokenPair("SYNTHETIC-access", "SYNTHETIC-refresh", "SYNTHETIC-account"))
        val video = Shared.Video("c://v")
        var posts = 0
        Dispatchers.setMain(UnconfinedTestDispatcher())
        try {
            val vm = ShareViewModel(video, SavedStateHandle(), { session }, { _, _, _, _ -> posts++; ShareOutcome.Busy(1_000) }, newKey = { "k" })
            vm.confirm()
            assertEquals(ShareState.Busy(video), vm.state.value)
            assertEquals(1, posts)
        } finally {
            Dispatchers.resetMain()
        }
    }

    @OptIn(ExperimentalCoroutinesApi::class)
    @Test
    fun `a 409 for the share's earlier upload shows its own Busy, with Retry`() {
        val session = Session("https://r", TokenPair("SYNTHETIC-access", "SYNTHETIC-refresh", "SYNTHETIC-account"))
        val video = Shared.Video("c://v")
        Dispatchers.setMain(UnconfinedTestDispatcher())
        try {
            val vm = ShareViewModel(video, SavedStateHandle(), { session }, { _, _, _, _ -> ShareOutcome.Busy(5_000, earlierTry = true) }, newKey = { "k" })
            vm.confirm()
            assertEquals(ShareState.Busy(video, earlierTry = true), vm.state.value)
        } finally {
            Dispatchers.resetMain()
        }
    }

    @OptIn(ExperimentalCoroutinesApi::class)
    @Test
    fun `a video's Retry starts the service at once and hands it the rest of the wait`() {
        val session = Session("https://r", TokenPair("SYNTHETIC-access", "SYNTHETIC-refresh", "SYNTHETIC-account"))
        val video = Shared.Video("c://v")
        val waits = mutableListOf<Long>()
        val outcomes = ArrayDeque(listOf<ShareOutcome>(ShareOutcome.Busy(60_000), ShareOutcome.Started("job-7")))
        var clock = 0L
        Dispatchers.setMain(UnconfinedTestDispatcher())
        try {
            val vm = ShareViewModel(
                video,
                SavedStateHandle(),
                { session },
                { _, _, _, wait -> waits += wait; outcomes.removeFirst() },
                newKey = { "k" },
                now = { clock },
            )
            vm.confirm()
            clock = 15_000
            vm.retry()
            // No delay in the sheet: with an unconfined dispatcher the post ran inside retry().
            assertEquals(ShareState.Started(video, "https://r", "job-7"), vm.state.value)
            assertEquals(listOf(0L, 45_000L), waits)
        } finally {
            Dispatchers.resetMain()
        }
    }
}
