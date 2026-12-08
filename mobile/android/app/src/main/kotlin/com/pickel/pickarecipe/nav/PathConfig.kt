package com.pickel.pickarecipe.nav

import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.booleanOrNull
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.doubleOrNull
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive

/** `par_presentation` in the served path configuration (contracts/parity.yaml). */
enum class Presentation(val wire: String) {
    PUSH("push"),
    REPLACE_ROOT("replace_root"),
    MODAL("modal"),
    FULLSCREEN("fullscreen"),
    EXTERNAL("external"),
    NATIVE_AUTH("native_auth"),
    NONE("none"),
    ;

    companion object {
        fun of(wire: String?): Presentation? = entries.firstOrNull { it.wire == wire }
    }
}

data class Route(
    val presentation: Presentation,
    val tab: String?,
    val titleKey: String?,
    val pullToRefresh: Boolean,
    val readOnly: Boolean,
)

/** A tab with a web root path, or a native root (`root` null). */
data class TabSpec(val id: String, val root: String?)

/**
 * The Hotwire-compatible path configuration from `GET /api/app/path-config`.
 * Every rule whose pattern matches the path and query contributes its
 * properties, later rules overriding earlier ones.
 */
class PathConfig private constructor(
    private val rules: List<Pair<List<Regex>, JsonObject>>,
    val tabs: List<TabSpec>,
    val version: String?,
    /** `settings.bridge`, the level it was compiled for; a JSON number, so compared numerically. */
    val bridge: Double?,
) {
    fun properties(location: String): Map<String, JsonPrimitive> {
        val target = location.substringBefore('#')
        val merged = LinkedHashMap<String, JsonPrimitive>()
        for ((patterns, properties) in rules) {
            if (patterns.none { it.containsMatchIn(target) }) continue
            for ((key, value) in properties) if (value is JsonPrimitive) merged[key] = value
        }
        return merged
    }

    fun route(location: String): Route {
        val p = properties(location)
        val presentation = Presentation.of(p["par_presentation"]?.contentOrNull)
            ?: when (p["presentation"]?.contentOrNull) {
                "replace_root" -> Presentation.REPLACE_ROOT
                "none" -> Presentation.NONE
                else -> if (p["context"]?.contentOrNull == "modal") Presentation.MODAL else Presentation.PUSH
            }
        return Route(
            presentation = presentation,
            tab = p["tab"]?.contentOrNull,
            titleKey = p["title_key"]?.contentOrNull,
            pullToRefresh = p["pull_to_refresh_enabled"]?.booleanOrNull == true,
            readOnly = p["read_only"]?.booleanOrNull == true,
        )
    }

    fun root(tab: String): String? = tabs.firstOrNull { it.id == tab }?.root

    companion object {
        private val json = Json { ignoreUnknownKeys = true }

        /** The tabs this build can show; the bar shows only these. */
        val KNOWN_TABS = setOf("extract", "library", "planner", "shopping", "more")

        /** Throws on anything that is not a path configuration with rules and at least one tab in [KNOWN_TABS]. */
        fun parse(text: String): PathConfig {
            val root = json.parseToJsonElement(text).jsonObject
            val rules = root.getValue("rules").jsonArray.map { element ->
                val rule = element.jsonObject
                val patterns = rule.getValue("patterns").jsonArray.map { Regex(it.jsonPrimitive.content) }
                patterns to rule.getValue("properties").jsonObject
            }
            val settings = root.getValue("settings").jsonObject
            val tabs = (settings["tabs"] as? JsonArray).orEmpty().map { element ->
                val tab = element.jsonObject
                val native = tab["native_root"]?.jsonPrimitive?.booleanOrNull == true
                TabSpec(tab.getValue("id").jsonPrimitive.content, if (native) null else tab.getValue("root").jsonPrimitive.content)
            }
            require(tabs.any { it.id in KNOWN_TABS }) { "path configuration has no tab this build knows" }
            return PathConfig(
                rules,
                tabs,
                settings["version"]?.jsonPrimitive?.contentOrNull,
                settings["bridge"]?.jsonPrimitive?.doubleOrNull,
            )
        }

        /** No rules, so every route is a push; the tabs this build knows. The first tab is the one the app opens on. */
        val DEFAULT = PathConfig(
            rules = emptyList(),
            tabs = listOf(
                TabSpec("library", "/library"),
                TabSpec("extract", "/"),
                TabSpec("planner", "/planner"),
                TabSpec("shopping", "/shopping"),
                TabSpec("more", null),
            ),
            version = null,
            bridge = null,
        )
    }
}
