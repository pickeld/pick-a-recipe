package com.pickel.pickarecipe.timers

import java.io.File
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

class TimerTileTest {
    private val now = 10_000_000L

    private fun timer(id: String, endsAt: Long, label: String = id, pausedLeft: Long? = null, done: Boolean = false) =
        KitchenTimer(id, label, recipe = "Soup", endsAt = endsAt, duration = 600.0, pausedLeft = pausedLeft, done = done)

    @Test
    fun noTimersIsInactiveAndOpensTheApp() {
        assertEquals(TileModel(false, null, TileSubtitle.None, TileTap.Open), tileModel(TimerState(), now))
    }

    @Test
    fun runningShowsMinutesLeftRoundedUpAndTogglesIt() {
        val t = timer("eggs", now + 4 * 60_000 + 1)
        val model = tileModel(TimerState(1, listOf(t)), now)
        assertEquals(TileModel(true, "eggs", TileSubtitle.Left(5), TileTap.Toggle("eggs"), t, liveRefreshDelay(4 * 60_000L + 1)), model)
        assertEquals(TileSubtitle.Left(1), tileModel(TimerState(1, listOf(timer("a", now + 1))), now).subtitle)
        assertNull(tileModel(TimerState(1, listOf(timer("a", now + 30_000))), now).refreshIn)
    }

    @Test
    fun pausedKeepsItsMinutesAndResumesOnTap() {
        val model = tileModel(TimerState(1, listOf(timer("rice", now - 99_999, pausedLeft = 120_000))), now)
        assertEquals(TileSubtitle.Paused(2), model.subtitle)
        assertEquals(TileTap.Toggle("rice"), model.tap)
        assertNull(model.refreshIn)
    }

    @Test
    fun finishedOrDueShowsDoneAndStopsOnTap() {
        val done = tileModel(TimerState(1, listOf(timer("pasta", now - 5_000, done = true))), now)
        assertEquals(TileModel(true, "pasta", TileSubtitle.Done, TileTap.Stop("pasta"), done.timer), done)
        // The end passed before the store finished it.
        assertEquals(TileTap.Stop("late"), tileModel(TimerState(1, listOf(timer("late", now))), now).tap)
    }

    @Test
    fun manyShowTheSoonestRunningAfterAnyFinishedOne() {
        val running = listOf(timer("paused", now, pausedLeft = 1_000), timer("late", now + 600_000), timer("soon", now + 60_000))
        assertEquals("soon", tileModel(TimerState(1, running), now).timer?.id)
        assertEquals("over", tileModel(TimerState(2, running + timer("over", now - 1, done = true)), now).timer?.id)
    }

    @Test
    fun blankLabelFallsBackToTheRecipeThenToTheTileName() {
        assertEquals("Soup", tileModel(TimerState(1, listOf(timer("a", now + 60_000, label = " "))), now).label)
        val nameless = KitchenTimer("b", "", recipe = "", endsAt = now + 60_000, duration = 60.0)
        assertNull(tileModel(TimerState(1, listOf(nameless)), now).label)
    }

    /** Android's plural rules for these locales: Hebrew has one, two and other. */
    private fun format(file: String, name: String, n: Int, hebrew: Boolean): String {
        val xml = File("src/main/res/$file/strings_tile.xml").readText()
        val plural = Regex("""<plurals name="$name">(.*?)</plurals>""", RegexOption.DOT_MATCHES_ALL).find(xml)!!.groupValues[1]
        val items = Regex("""<item quantity="(\w+)">([^<]*)</item>""").findAll(plural).associate { it.groupValues[1] to it.groupValues[2] }
        val quantity = when {
            n == 1 -> "one"
            hebrew && n == 2 -> "two"
            else -> "other"
        }
        return String.format(items.getValue(quantity), n)
    }

    @Test
    fun minutesReadInEnglishAndHebrew() {
        assertEquals("1 minute left", format("values", "tile_timer_left", 1, false))
        assertEquals("12 minutes left", format("values", "tile_timer_left", 12, false))
        assertEquals("Paused, 2 minutes left", format("values", "tile_timer_paused", 2, false))
        assertEquals("נותרה דקה אחת", format("values-iw", "tile_timer_left", 1, true))
        assertEquals("נותרו 2 דקות", format("values-iw", "tile_timer_left", 2, true))
        assertEquals("נותרו 12 דקות", format("values-iw", "tile_timer_left", 12, true))
        assertEquals("מושהה, נותרו 3 דקות", format("values-iw", "tile_timer_paused", 3, true))
    }

    @Test
    fun everyTileStringIsInBothLanguages() {
        val names = { dir: String -> Regex("""name="(\w+)"""").findAll(File("src/main/res/$dir/strings_tile.xml").readText()).map { it.groupValues[1] }.toSet() }
        assertEquals(names("values"), names("values-iw"))
    }
}
