package com.pickel.pickarecipe.shortcuts

import com.pickel.pickarecipe.nav.PathConfig
import com.pickel.pickarecipe.nav.Presentation
import java.io.File
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class ShortcutPlanTest {
    private val owner = ShortcutOwner("https://recipes.test", "acct-1", 4)

    @Test
    fun opensOnlyTheStaticRoutesAndRecipePages() {
        listOf("/import", "/shopping", "/planner", "/library", "/library/42", "/library/a-B_9/cook").forEach {
            assertEquals(it, ShortcutPaths.allowed(it))
        }
        listOf(
            null, "", "/", "/auth/app-session?code=x", "/api/kitchen/cook-log", "/logout", "//evil.test/import",
            "https://evil.test/import", "/import?next=/auth", "/library/42/edit", "/library/../auth", "/library/%2e%2e",
            "/library/a b", "/settings", "/shopping/", "/library/${"x".repeat(65)}",
        ).forEach { assertNull(it, ShortcutPaths.allowed(it)) }
    }

    @Test
    fun everyStaticPathIsAScreenTheBundledPathConfigurationShows() {
        val config = PathConfig.parse(File("src/main/assets/json/path-configuration.json").readText())
        val shown = setOf(Presentation.PUSH, Presentation.REPLACE_ROOT, Presentation.FULLSCREEN)
        (ShortcutPaths.STATIC + "/library/42").forEach { assertTrue(it, config.route(it).presentation in shown) }
        for (sourceSet in listOf("main", "debug")) {
            val xml = File("src/$sourceSet/res/xml/shortcuts.xml").readText()
            val declared = Regex("""android:value="([^"]+)"""").findAll(xml).map { it.groupValues[1] }.toSet()
            assertEquals(sourceSet, ShortcutPaths.MANIFEST, declared)
            assertTrue(sourceSet, ShortcutPaths.IMPORT !in declared) // the share target is the launcher's Import
            assertTrue(sourceSet, xml.contains(ShortcutActivity.EXTRA_PATH) && xml.contains(SHARE_CATEGORY))
        }
    }

    @Test
    fun labelsArePlainTrimmedText() {
        assertEquals("Shakshuka", shortcutLabel("  <b>Shakshuka</b>\n", 40))
        assertEquals("Fish&chips", shortcutLabel("Fish&amp;chips", 40))
        assertEquals("Mom's <best> \"stew\"", shortcutLabel("Mom&#39;s &lt;best&gt; &quot;stew&quot;", 40))
        assertEquals("Café", shortcutLabel("Caf&#xE9;", 40))
        assertEquals("a b", shortcutLabel("a&unknown;b", 40))
        assertEquals("evil", shortcutLabel("&#8238;evil&#0;&#xD800;", 40))
        assertEquals("x", shortcutLabel("x&#99999999;", 40))
        assertEquals("Mac & cheese", shortcutLabel("Mac & cheese", 40))
        assertEquals("a b", shortcutLabel("a&nbsp;b", 40))
        assertEquals("evil", shortcutLabel("‮evil\u0000", 40))
        assertEquals("Twelve cha…", shortcutLabel("Twelve characters", 11))
        assertEquals("שקשוקה עם…", shortcutLabel("שקשוקה עם גבינה", 10))
        assertEquals("ab😀…", shortcutLabel("ab😀😀😀", 4))
        assertNull(shortcutLabel(" <i></i> ", 40))
    }

    @Test
    fun mapsTheNewestDistinctRecipesToShortcuts() {
        val body = """{"entries": [
            {"id": 9, "recipe_id": "12", "name": "<script>x</script>Lentil soup with a very long name that goes on", "cooked_on": "2026-12-03"},
            {"id": 8, "recipe_id": "12", "name": "Lentil soup", "cooked_on": "2026-12-02"},
            {"id": 7, "recipe_id": "../auth", "name": "Bad id"},
            {"id": 6, "recipe_id": 5, "name": "Pancakes"},
            {"id": 5, "recipe_id": "6", "name": null},
            {"id": 4, "recipe_id": "7", "name": "Salad"},
            {"id": 3, "recipe_id": "8", "name": "Too many"}
        ]}"""
        val recipes = recentRecipes(body, 3)!!
        assertEquals(listOf("12", "5", "7"), recipes.map { it.id })
        val shortcuts = recipeShortcuts(recipes, owner)
        val tag = ownerTag(owner)
        assertEquals(listOf("recipe:$tag:12", "recipe:$tag:5", "recipe:$tag:7"), shortcuts.map { it.id })
        assertEquals(listOf("/library/12", "/library/5", "/library/7"), shortcuts.map { it.path })
        assertEquals(listOf(1, 2, 3), shortcuts.map { it.rank })
        assertTrue(shortcuts.all { it.rank > SHARE_RANK }) // the share target keeps Launcher3's first dynamic slot
        val soup = shortcuts.first()
        assertEquals("x Lentil soup with a very long name tha…", soup.longLabel)
        assertEquals(LONG_LABEL, soup.longLabel.length)
        assertEquals("x Lentil soup with…", soup.shortLabel)
        assertEquals(owner.server, soup.server)
        assertEquals(emptyList<RecentRecipe>(), recentRecipes("""{"entries": []}""", 3))
        assertNull(recentRecipes("<html>", 3))
        assertNull(recentRecipes("""{"error": "nope"}""", 3))
    }

    @Test
    fun anotherAccountGetsOtherIds() {
        assertEquals(ownerTag(owner), ownerTag(owner.copy(generation = 9)))
        assertNotEquals(ownerTag(owner), ownerTag(owner.copy(accountId = "acct-2")))
        assertNotEquals(ownerTag(owner), ownerTag(owner.copy(server = "https://other.test")))
    }

    @Test
    fun theReturningAccountGetsAllItsDisabledPinnedRecipesBack() {
        val tag = ownerTag(owner)
        val other = ownerTag(owner.copy(accountId = "acct-2"))
        val pinned = listOf(
            PinnedShortcut("recipe:$tag:12", enabled = false), // pinned long ago, not among the newest
            PinnedShortcut("recipe:$tag:9", enabled = true),
            PinnedShortcut("recipe:$other:12", enabled = false), // another account's stays off
            PinnedShortcut("recipe:${tag}x:3", enabled = false),
            PinnedShortcut("share:import", enabled = false),
        )
        assertEquals(listOf("recipe:$tag:12"), toReenable(pinned, owner.copy(generation = 7)))
    }

    @Test
    fun recipeSlotsStayWithinTheLauncherLimit() {
        assertEquals(3, recipeSlots(15))
        assertEquals(3, recipeSlots(8))
        assertEquals(2, recipeSlots(6))
        assertEquals(1, recipeSlots(5))
        assertEquals(0, recipeSlots(4))
        assertEquals(0, recipeSlots(2))
    }

    /** A launcher popup entry: [manifest] for res/xml/shortcuts.xml's, ranked by XML order. */
    private data class Entry(val id: String, val manifest: Boolean, val rank: Int)

    /**
     * Launcher3's PopupPopulator.sortAndFilterShortcuts (Pixel launcher too): manifest first, then
     * by rank; keep MAX_SHORTCUTS = 4, and let up to NUM_DYNAMIC = 2 dynamic ones in by dropping
     * the last manifest ones kept.
     */
    private fun launcherPopup(entries: List<Entry>): List<String> {
        val sorted = entries.sortedWith(compareBy<Entry> { !it.manifest }.thenBy { it.rank })
        if (sorted.size <= 4) return sorted.map { it.id }
        val kept = mutableListOf<Entry>()
        var dynamic = 0
        for (entry in sorted) {
            if (kept.size < 4) {
                kept += entry
                if (!entry.manifest) dynamic++
            } else if (!entry.manifest && dynamic < 2) {
                dynamic++
                kept.removeAt(kept.size - dynamic)
                kept += entry
            }
        }
        return kept.map { it.id }
    }

    @Test
    fun theLauncherListsImportOnceWhateverTheRecipes() {
        val xml = File("src/main/res/xml/shortcuts.xml").readText()
        val manifest = Regex("""android:shortcutId="([^"]+)"""").findAll(xml).mapIndexed { i, m -> Entry(m.groupValues[1], true, i) }.toList()
        assertEquals(listOf("search", "shopping", "planner"), manifest.map { it.id })
        val expected = listOf(
            listOf("search", "shopping", "planner", SHARE_ID), // signed out, or an empty cook log
            listOf("search", "shopping", SHARE_ID, "recipe:a"),
            listOf("search", "shopping", SHARE_ID, "recipe:a"),
            listOf("search", "shopping", SHARE_ID, "recipe:a"),
        )
        for (count in 0..3) {
            val recipes = recipeShortcuts(List(count) { RecentRecipe("${'a' + it}", "R$it") }, owner)
            val ids = dynamicPlan(emptyList(), recipes, 15).push
            val ranks = recipes.associate { it.id to it.rank } + (SHARE_ID to SHARE_RANK)
            val popup = launcherPopup(manifest + ids.map { Entry(it, false, ranks.getValue(it)) })
                .map { it.replace(Regex("^recipe:[0-9a-f]+:"), "recipe:") }
            assertEquals("$count recipes", expected[count], popup)
        }
    }

    private fun recipe(id: String, rank: Int) = RecipeShortcut("recipe:t:$id", id, id, "/library/$id", owner.server, rank)

    @Test
    fun theDynamicSetAlwaysHoldsTheShareTargetFirst() {
        val recipes = listOf(recipe("1", 0), recipe("2", 1), recipe("3", 2))
        val plan = dynamicPlan(listOf("recipe:t:9", SHARE_ID, "recipe:t:2", "legacy"), recipes, 15)
        assertEquals(listOf(SHARE_ID, "recipe:t:1", "recipe:t:2", "recipe:t:3"), plan.push)
        assertEquals(listOf("recipe:t:9", "legacy"), plan.remove)
        // Lost earlier (or never stored): pushed again. No recipes left: the share target stays.
        assertEquals(DynamicPlan(emptyList(), listOf(SHARE_ID)), dynamicPlan(emptyList(), emptyList(), 15))
        assertEquals(DynamicPlan(listOf("recipe:t:1"), listOf(SHARE_ID)), dynamicPlan(listOf(SHARE_ID, "recipe:t:1"), emptyList(), 15))
    }

    @Test
    fun theDynamicSetNeverFillsTheActivity() {
        // A push into a full activity would evict the highest rank number.
        val recipes = List(5) { recipe("$it", it) }
        for (max in 0..15) {
            val plan = dynamicPlan(emptyList(), recipes, max)
            assertEquals(SHARE_ID, plan.push.first())
            assertTrue("max $max", max < 4 || ShortcutPaths.MANIFEST.size + plan.push.size <= max)
        }
        assertEquals(listOf(SHARE_ID, "recipe:t:0"), dynamicPlan(emptyList(), recipes, 5).push)
    }
}
