package com.pickarecipe.spike.hotwire

import java.io.File
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import org.junit.Assert.assertEquals
import org.junit.Test

/**
 * The Hotwire path configuration gives every path the shared fixture's
 * presentation and tab, matched the way each side matches: the shared regex
 * against the path alone, Hotwire's against the path and query, merging rules.
 */
class PathConfigTranslationTest {
    private val shared = Json.parseToJsonElement(File("../../shared/path-config.json").readText()).jsonObject
    private val hotwire = Json.parseToJsonElement(File("src/main/assets/json/path-configuration.json").readText()).jsonObject

    private val samples = listOf(
        "/", "/?par_locale=he", "/library", "/library?q=soup&par_locale=en", "/planner", "/shopping?x=1",
        "/library/42", "/library/42?tab=notes", "/library/42/cook", "/library/42/cook?step=3", "/login", "/login?next=/",
        "/settings", "/library/42/edit", "/library/", "/LIBRARY", "/library/42/cook/extra",
    )

    private fun sharedRule(location: String): Pair<String, String?> {
        val path = location.substringBefore('?')
        val rule = shared["rules"]!!.jsonArray.map { it.jsonObject }.firstOrNull { Regex(it.string("regex")!!).containsMatchIn(path) }
            ?: shared["default"]!!.jsonObject
        return rule.string("presentation")!! to rule.string("tab")
    }

    private fun hotwireProperties(location: String): Map<String, String> {
        val merged = linkedMapOf<String, String>()
        for (rule in hotwire["rules"]!!.jsonArray.map { it.jsonObject }) {
            val patterns = rule["patterns"] as JsonArray
            if (patterns.any { Regex(it.jsonPrimitive.content, RegexOption.IGNORE_CASE).find(location) != null }) {
                rule["properties"]!!.jsonObject.forEach { (key, value) -> (value as? JsonPrimitive)?.let { merged[key] = it.content } }
            }
        }
        return merged
    }

    @Test
    fun everySampleMatchesTheSharedFixture() {
        for (location in samples) {
            val (presentation, tab) = sharedRule(location)
            val properties = hotwireProperties(location)
            // Hotwire ignores case; the shared regexes do not, and the server's routes are lower case.
            if (location != location.lowercase()) continue
            assertEquals(location, presentation, properties["par_presentation"])
            assertEquals(location, tab, properties["par_tab"])
        }
    }

    @Test
    fun hotwirePresentationsFollowTheSharedOnes() {
        val expected = mapOf(
            "replace_root" to Pair("replace_root", "default"),
            "push" to Pair("push", "default"),
            "fullscreen" to Pair("push", "modal"),
            "auth_fallback" to Pair("replace", "default"),
        )
        for (location in samples.filter { it == it.lowercase() }) {
            val properties = hotwireProperties(location)
            val (presentation, context) = expected.getValue(properties.getValue("par_presentation"))
            assertEquals(location, presentation, properties["presentation"])
            assertEquals(location, context, properties["context"])
            assertEquals(location, "hotwire://fragment/web", properties["uri"])
            assertEquals(location, "false", properties["pull_to_refresh_enabled"])
        }
    }

    @Test
    fun everySharedRuleIsTranslated() {
        val translated = hotwire["rules"]!!.jsonArray.mapNotNull { it.jsonObject["properties"]!!.jsonObject.string("par_presentation") }.toSet()
        val sharedPresentations = shared["rules"]!!.jsonArray.map { it.jsonObject.string("presentation")!! }.toSet() +
            shared["default"]!!.jsonObject.string("presentation")!!
        assertEquals(sharedPresentations, translated)
        assertEquals(shared["rules"]!!.jsonArray.size + 1, hotwire["rules"]!!.jsonArray.size)
    }

    private fun JsonObject.string(key: String): String? = (this[key] as? JsonPrimitive)?.takeIf { it.isString }?.content
}
