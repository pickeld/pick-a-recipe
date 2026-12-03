package com.pickel.pickarecipe.web

import com.pickel.pickarecipe.bridge.Origins
import java.net.URI
import java.net.URISyntaxException

/**
 * The server's origin and the path it is mounted at: `https://host:8443/recipes`
 * has the prefix `/recipes`. Routes (the path configuration's, `server + route`)
 * are under the mount; bridge paths (`visitProposed`, `navigate`, `visitStarted`)
 * are the document's own, origin-relative. Each crosses to the other here, once.
 *
 * A path is not a security boundary: every document on the origin shares the
 * cookies, the storage and the bridge's origin allow-list. The mount only
 * decides what the shell keeps; anything outside it opens externally.
 */
class ServerMount(server: String) {
    val origin: String = Origins.of(server) ?: error("server has no origin")
    val prefix: String = normalise(pathOf(server))?.substringBefore('?')?.substringBefore('#')?.trimEnd('/').orEmpty()

    /** The route for an origin-relative [path], or null when it is outside the mount or not a plain path. */
    fun route(path: String): String? {
        val clean = normalise(path) ?: return null
        if (!clean.startsWith(prefix)) return null
        val rest = clean.substring(prefix.length)
        return when (rest.firstOrNull()) {
            null -> "/"
            '/' -> rest
            '?', '#' -> "/$rest"
            else -> null
        }
    }

    /** The route of an absolute [url] on the origin, without its fragment; null when it is anywhere else. */
    fun routeOf(url: String): String? =
        if (Origins.same(origin, url)) route(pathOf(url))?.substringBefore('#') else null

    fun bridgePath(route: String): String = prefix + route

    fun url(route: String): String = origin + bridgePath(route)

    companion object {
        /** Everything after the authority: path, query and fragment. */
        private fun pathOf(url: String): String {
            val rest = url.substringAfter("://", "")
            val start = rest.indexOfFirst { it == '/' || it == '?' || it == '#' }
            return if (start < 0) "" else rest.substring(start)
        }

        /**
         * Dot segments resolved, `%2e` included, as a browser resolves them;
         * null for a protocol-relative path or one with a backslash or control character.
         */
        fun normalise(raw: String): String? {
            val path = if (raw.isEmpty() || raw[0] == '?' || raw[0] == '#') "/$raw" else raw
            if (!path.startsWith('/') || path.any { it == '\\' || it <= ' ' || it == '\u007f' }) return null
            val end = path.indexOfFirst { it == '?' || it == '#' }.let { if (it < 0) path.length else it }
            val segments = ArrayList<String>()
            val parts = path.substring(1, end).split('/')
            parts.forEachIndexed { i, part ->
                when (part.replace("%2e", ".", ignoreCase = true)) {
                    "." -> if (i == parts.lastIndex) segments += ""
                    ".." -> {
                        segments.removeLastOrNull()
                        if (i == parts.lastIndex) segments += ""
                    }
                    else -> segments += part
                }
            }
            val resolved = "/" + segments.joinToString("/")
            return if (resolved.startsWith("//")) null else resolved + path.substring(end)
        }

        /** The same visit: equal paths and queries once both are decoded; fragments don't count. */
        fun sameVisit(a: String, b: String): Boolean = decoded(a) == decoded(b)

        private fun decoded(path: String): String {
            val bare = path.substringBefore('#')
            return try {
                URI("http://h$bare").let { it.path + (it.query?.let { q -> "?$q" } ?: "") }
            } catch (e: URISyntaxException) {
                bare
            }
        }
    }
}
