package com.pickel.pickarecipe.widget

import com.pickel.pickarecipe.shopping.ShoppingFile
import kotlinx.coroutines.test.StandardTestDispatcher
import kotlinx.coroutines.test.runTest
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class PlanDataTest {
    /** As kitchen/mealplan_api.py `list_plan` answers: `list_entries` rows and the day's nutrition. */
    private val reply = """
        {"entries": [
          {"id": 7, "date": "2026-12-03", "slot": "lunch", "position": 0, "recipe_id": "a1B2_c3",
           "title": "Lentil soup", "custom_title": "", "servings": 2, "recipe_servings": 4, "total_minutes": 40,
           "image_url": "/api/kitchen/images/img1", "leftover_of": null, "note": "",
           "per_serving": {"kcal": 310}, "created_by": "dana"},
          {"id": 8, "date": "2026-12-03", "slot": "dinner", "position": 0, "recipe_id": null,
           "title": "Pizza night", "custom_title": "Pizza night", "servings": null, "recipe_servings": null,
           "total_minutes": null, "image_url": null, "leftover_of": null, "note": "takeaway",
           "per_serving": null, "created_by": "dana"}
        ],
         "nutrition": {"2026-12-03": {"kcal": 620}}}
    """.trimIndent()

    @Test
    fun parsesTheServersReply() {
        val entries = parsePlan(reply)!!
        assertEquals(listOf(7L, 8L), entries.map { it.id })
        assertEquals(listOf("lunch", "dinner"), entries.map { it.slot })
        assertEquals("a1B2_c3", entries[0].recipeId)
        assertNull(entries[1].recipeId)
        assertEquals("/library/a1B2_c3", entries[0].path)
        assertEquals(PLANNER_PATH, entries[1].path)
    }

    @Test
    fun anythingElseIsNotAPlan() {
        assertNull(parsePlan("""{"error": "Authentication required"}"""))
        assertNull(parsePlan("<html>"))
    }

    @Test
    fun anUnsafeRecipeIdOpensThePlanner() {
        val entry = parsePlan("""{"entries": [{"id": 1, "date": "2026-12-03", "recipe_id": "../admin"}]}""")!!.single()
        assertEquals(PLANNER_PATH, entry.path)
    }

    @Test
    fun stateShowsOnlyTodaysCopyOfThisServerAndAccount() {
        val cached = CachedPlan("https://a", "acct", "2026-12-03", 0, parsePlan(reply)!!)
        assertEquals(PlanWidgetState.SignedOut, planWidgetState(null, null, cached, "2026-12-03"))
        assertEquals(PlanWidgetState.NotLoaded, planWidgetState("https://b", "acct", cached, "2026-12-03"))
        assertEquals(PlanWidgetState.NotLoaded, planWidgetState("https://a", "other", cached, "2026-12-03"))
        assertEquals(PlanWidgetState.NotLoaded, planWidgetState("https://a", "acct", cached, "2026-12-04"))
        assertEquals(PlanWidgetState.NotLoaded, planWidgetState("https://a", "acct", null, "2026-12-03"))
        assertEquals(PlanWidgetState.Empty, planWidgetState("https://a", "acct", cached.copy(entries = emptyList()), "2026-12-03"))
        assertEquals(
            PlanWidgetState.Meals(
                listOf(PlanRow(7, "lunch", "Lentil soup", "/library/a1B2_c3"), PlanRow(8, "dinner", "Pizza night", PLANNER_PATH)),
            ),
            planWidgetState("https://a", "acct", cached, "2026-12-03"),
        )
    }

    @Test
    fun aClearFencesASaveThatStartedBeforeIt() = runTest {
        val file = MemoryFile()
        val cache = PlanCache(file, StandardTestDispatcher(testScheduler))
        val plan = CachedPlan("https://a", null, "2026-12-03", 0, emptyList())
        assertTrue(cache.save(cache.epoch, plan))
        assertEquals(plan, cache.read())
        val since = cache.epoch
        cache.clear()
        assertNull(file.text)
        assertFalse(cache.save(since, plan))
        assertNull(cache.read())
    }

    private class MemoryFile : ShoppingFile {
        var text: String? = null

        override fun read() = text

        override fun write(text: String) {
            this.text = text
        }

        override fun delete() {
            text = null
        }
    }
}
