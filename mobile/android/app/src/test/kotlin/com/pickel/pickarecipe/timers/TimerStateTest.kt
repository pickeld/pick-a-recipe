package com.pickel.pickarecipe.timers

import java.io.File
import java.nio.file.Files
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertSame
import org.junit.Assert.assertTrue
import org.junit.Test

class TimerStateTest {
    private fun timer(id: String = "t1", endsAt: Long = 61_000, duration: Double = 60.0) =
        KitchenTimer(id, "Pasta", "Carbonara", endsAt, duration, openPath = "/library/7/cook", server = "http://h:5000")

    private val started = TimerState().start(timer())

    @Test
    fun startAddsARunningTimerAndBumpsTheRevision() {
        assertEquals(1L, started.revision)
        assertTrue(started.timers.single().running)
    }

    @Test
    fun aRepeatedStartChangesNothing() {
        assertSame(started, started.start(timer(endsAt = 99_000)))
    }

    @Test
    fun pauseKeepsTheTimeLeftAndResumeCountsFromNow() {
        val paused = started.toggle("t1", now = 31_000)
        assertEquals(30_000L, paused.timers.single().pausedLeft)
        assertFalse(paused.timers.single().running)
        val resumed = paused.toggle("t1", now = 100_000)
        assertEquals(130_000L, resumed.timers.single().endsAt)
        assertNull(resumed.timers.single().pausedLeft)
        assertEquals(3L, resumed.revision)
    }

    @Test
    fun addMovesTheEndOrThePausedTimeOrRestartsADoneTimer() {
        assertEquals(121_000L, started.add("t1", 60_000, now = 0).timers.single().endsAt)
        assertEquals(90_000L, started.toggle("t1", 31_000).add("t1", 60_000, 40_000).timers.single().pausedLeft)
        val restarted = started.finishDue(61_000).add("t1", 30_000, now = 70_000).timers.single()
        assertFalse(restarted.done)
        assertEquals(100_000L, restarted.endsAt)
    }

    @Test
    fun finishDueMarksOnlyRunningTimersPastTheirEnd() {
        val two = started.start(timer("t2", endsAt = 200_000))
        assertSame(two, two.finishDue(60_999))
        val done = two.finishDue(61_000)
        assertEquals(listOf(true, false), done.timers.map { it.done })
        assertSame(done, done.finishDue(61_000))
        val paused = started.toggle("t1", 1_000)
        assertSame(paused, paused.finishDue(1_000_000))
    }

    @Test
    fun aDoneTimerDoesNotToggle() {
        val done = started.finishDue(61_000)
        assertSame(done, done.toggle("t1", 70_000))
    }

    @Test
    fun unknownIdsChangeNothing() {
        assertSame(started, started.toggle("nope", 0))
        assertSame(started, started.add("nope", 1_000, 0))
        assertSame(started, started.remove("nope"))
        assertTrue(started.remove("t1").timers.isEmpty())
    }

    @Test
    fun theWireShapeIsTheContractsAndLeavesNativeFieldsOut() {
        val json = TimerWire.snapshot(started.toggle("t1", 31_000))
        assertEquals(2, json["revision"].toString().toInt())
        val item = (json["timers"] as JsonArray).single() as JsonObject
        assertEquals(setOf("id", "label", "recipe", "endsAt", "duration", "pausedLeft", "done"), item.keys)
        val running = (TimerWire.snapshot(started)["timers"] as JsonArray).single() as JsonObject
        assertFalse("pausedLeft" in running)
        assertEquals(json, Json.parseToJsonElement(json.toString()))
    }

    @Test
    fun theStoreSurvivesANewProcess() {
        val dir = Files.createTempDirectory("timers").toFile()
        val file = File(dir, "kitchen-timers.json")
        val store = TimerStore(TimerFile(file))
        var heard: TimerState? = null
        store.listen { heard = it }
        store.update { it.start(timer()) }
        assertEquals(store.state, heard)
        val reborn = TimerStore(TimerFile(file))
        assertEquals(store.state, reborn.state)
        assertEquals("/library/7/cook", reborn.state.timers.single().openPath)
        dir.deleteRecursively()
    }

    @Test
    fun aChangeThatChangesNothingIsNotSavedOrHeard() {
        val dir = Files.createTempDirectory("timers").toFile()
        val store = TimerStore(TimerFile(File(dir, "t.json")))
        var calls = 0
        store.listen { calls++ }
        assertEquals(TimerUpdate.Unchanged, store.update { it.remove("none") })
        assertEquals(0, calls)
        assertFalse(File(dir, "t.json").exists())
        dir.deleteRecursively()
    }

    @Test
    fun aChangeThatCannotBeSavedIsNeitherAppliedNorHeardNorScheduled() {
        val dir = Files.createTempDirectory("timers").toFile()
        // A plain file where the store's directory should be: every write throws IOException.
        val blocked = File(dir, "blocked").apply { writeText("") }
        val store = TimerStore(TimerFile(File(blocked, "t.json")))
        var calls = 0
        store.listen { calls++ }
        val update = store.update { it.start(timer()) }
        assertTrue(update is TimerUpdate.Failed)
        assertEquals(1, (update as TimerUpdate.Failed).attempted.timers.size)
        assertEquals(TimerState(), store.state)
        assertEquals(0, calls)
        assertTrue(planUpdate(update, AlarmMode.EXACT).isEmpty())
        dir.deleteRecursively()
    }

    @Test
    fun aSavedChangeIsPlanned() {
        val dir = Files.createTempDirectory("timers").toFile()
        val store = TimerStore(TimerFile(File(dir, "t.json")))
        val update = store.update { it.start(timer()) }
        assertEquals(listOf(TimerAction.Schedule(store.state.timers.single(), AlarmMode.EXACT), TimerAction.HideCountdown("t1")), planUpdate(update, AlarmMode.EXACT))
        dir.deleteRecursively()
    }

    @Test
    fun aDamagedFileReadsAsNoTimers() {
        val dir = Files.createTempDirectory("timers").toFile()
        val file = File(dir, "t.json").apply { writeText("{not json") }
        assertEquals(TimerState(), TimerFile(file).read())
        dir.deleteRecursively()
    }
}
