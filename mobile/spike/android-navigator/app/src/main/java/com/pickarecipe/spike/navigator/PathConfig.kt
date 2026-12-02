// P1-0 navigator spike only; never merged. Contract: mobile/spike/README.md.
package com.pickarecipe.spike.navigator

import org.json.JSONObject

enum class Presentation(val wire: String) {
    REPLACE_ROOT("replace_root"),
    PUSH("push"),
    FULLSCREEN("fullscreen"),
    AUTH_FALLBACK("auth_fallback");

    companion object {
        fun of(value: String?): Presentation = entries.firstOrNull { it.wire == value } ?: PUSH
    }
}

data class TabRoot(val id: String, val root: String)

data class Match(val presentation: Presentation, val tab: String?)

/** mobile/spike/shared/path-config.json: first matching rule wins, anything unlisted is the default. */
class PathConfig(
    val origin: String,
    val tabs: List<TabRoot>,
    val initialTab: String,
    private val rules: List<Pair<Regex, Match>>,
    private val fallback: Match,
    private val neverPrefixes: List<String>,
) {
    fun match(path: String): Match {
        val bare = Urls.pathOf(path)
        return rules.firstOrNull { it.first.containsMatchIn(bare) }?.second ?: fallback
    }

    fun neverInWebView(path: String): Boolean {
        val bare = Urls.pathOf(path)
        return neverPrefixes.any { bare == it || bare.startsWith("$it/") }
    }

    fun root(tab: String): String = tabs.first { it.id == tab }.root

    companion object {
        fun parse(json: String): PathConfig {
            val root = JSONObject(json)
            val tabs = root.getJSONArray("tabs").let { list ->
                (0 until list.length()).map { list.getJSONObject(it).let { tab -> TabRoot(tab.getString("id"), tab.getString("root")) } }
            }
            val rules = root.getJSONArray("rules").let { list ->
                (0 until list.length()).map { index ->
                    val rule = list.getJSONObject(index)
                    Regex(rule.getString("regex")) to Match(Presentation.of(rule.getString("presentation")), rule.optStringOrNull("tab"))
                }
            }
            val default = root.getJSONObject("default")
            val prefixes = root.getJSONObject("never_in_webview").getJSONArray("prefixes").let { list ->
                (0 until list.length()).map { list.getString(it) }
            }
            return PathConfig(
                origin = root.getJSONObject("origin").getString("android"),
                tabs = tabs,
                initialTab = root.getString("initial_tab"),
                rules = rules,
                fallback = Match(Presentation.of(default.getString("presentation")), default.optStringOrNull("tab")),
                neverPrefixes = prefixes,
            )
        }

        private fun JSONObject.optStringOrNull(key: String): String? = if (isNull(key)) null else optString(key)
    }
}

object Urls {
    const val LOCALE_PARAM = "par_locale"

    /** The path without query or fragment. */
    fun pathOf(location: String): String = location.substringBefore('#').substringBefore('?')

    /** Adds par_locale before any fragment, keeping an existing query. */
    fun withLocale(url: String, locale: String?): String {
        if (locale == null) return url
        val hash = url.indexOf('#').let { if (it == -1) "" else url.substring(it) }
        val base = url.removeSuffix(hash)
        val separator = if (base.contains('?')) "&" else "?"
        return "$base$separator$LOCALE_PARAM=$locale$hash"
    }

    /** Removes par_locale, as the web does on its first load. */
    fun withoutLocale(url: String): String {
        val hash = url.indexOf('#').let { if (it == -1) "" else url.substring(it) }
        val base = url.removeSuffix(hash)
        val query = base.substringAfter('?', "")
        if (query.isEmpty()) return url
        val kept = query.split('&').filterNot { it == LOCALE_PARAM || it.startsWith("$LOCALE_PARAM=") }
        val path = base.substringBefore('?')
        return (if (kept.isEmpty()) path else path + "?" + kept.joinToString("&")) + hash
    }
}
