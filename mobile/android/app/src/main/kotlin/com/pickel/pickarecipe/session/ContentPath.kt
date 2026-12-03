package com.pickel.pickarecipe.session

import java.net.URLDecoder
import okhttp3.HttpUrl.Companion.toHttpUrlOrNull

// Mirrors _HANDOFF_BLOCKED_ROOTS and _safe_next in ui/app.py.
private val BLOCKED_ROOTS = setOf("auth", "api", "socket.io", "logout")
private val ENCODED_SLASH = Regex("%(2f|5c)", RegexOption.IGNORE_CASE)
private val OTHER_TYPES = setOf(
    Character.CONTROL, Character.FORMAT, Character.SURROGATE, Character.PRIVATE_USE, Character.UNASSIGNED,
).map(Byte::toInt).toSet()

// By code point, so a character outside the BMP is not read as two surrogates.
private fun hasUnsafe(text: String) = text.codePoints().anyMatch {
    Character.isWhitespace(it) || Character.isSpaceChar(it) || it == '\\'.code || Character.getType(it) in OTHER_TYPES
}

/** [raw] when the server would land a handoff on it: a same-origin content path. Anything else is "/". */
fun safeNext(raw: String): String {
    if (!raw.startsWith("/") || raw.startsWith("//") || hasUnsafe(raw)) return "/"
    val path = raw.substringBefore('#').substringBefore('?')
    if (ENCODED_SLASH.containsMatchIn(path)) return "/"
    val decoded = try {
        URLDecoder.decode(path.replace("+", "%2B"), "UTF-8")
    } catch (e: IllegalArgumentException) {
        return "/"
    }
    if (hasUnsafe(decoded)) return "/"
    val segments = decoded.split('/').drop(1)
    if (segments.any { it == "." || it == ".." }) return "/"
    if (segments.firstOrNull()?.lowercase() in BLOCKED_ROOTS) return "/"
    return raw
}

/**
 * The path and query of [url] relative to [server]'s base path, or null when
 * [url] is on another origin (scheme, host and port) or outside that path.
 */
fun contentPathOf(server: String, url: String): String? {
    val base = server.toHttpUrlOrNull() ?: return null
    val target = url.toHttpUrlOrNull() ?: return null
    if (target.scheme != base.scheme || target.host != base.host || target.port != base.port) return null
    val prefix = base.encodedPath.trimEnd('/')
    val path = target.encodedPath
    if (path != prefix && !path.startsWith("$prefix/")) return null
    return path.removePrefix(prefix).ifEmpty { "/" } + (target.encodedQuery?.let { "?$it" } ?: "")
}

/** Where the server routes a URL, relative to its base path. */
internal sealed interface Route {
    /** Another origin, or outside the base path. */
    data object Elsewhere : Route

    /** An encoded slash or backslash, or an escape that does not decode; [path] is the most a server could read into it. */
    data class Unsafe(val path: String) : Route

    data class Path(val path: String) : Route
}

private val ESCAPE = Regex("%([0-9a-f]{2})", RegexOption.IGNORE_CASE)
private val SLASHES = Regex("/{2,}")

// Flask matches the path after one percent-decode, and Werkzeug merges repeated slashes.
private fun routedPath(encodedPath: String): String? {
    if (ENCODED_SLASH.containsMatchIn(encodedPath)) return null
    val decoded = try {
        URLDecoder.decode(encodedPath.replace("+", "%2B"), "UTF-8")
    } catch (e: IllegalArgumentException) {
        return null
    }
    return SLASHES.replace(decoded, "/")
}

// Every well-formed escape decoded, backslashes read as slashes and dot segments resolved.
private fun lenientPath(encodedPath: String): String {
    val segments = ArrayDeque<String>()
    ESCAPE.replace(encodedPath) { it.groupValues[1].toInt(16).toChar().toString() }.replace('\\', '/').split('/')
        .filter { it.isNotEmpty() && it != "." }
        .forEach { if (it == "..") segments.removeLastOrNull() else segments.addLast(it) }
    return segments.joinToString("/", prefix = "/")
}

private fun relative(prefix: String, path: String): String? {
    val base = prefix.trimEnd('/')
    if (path != base && !path.startsWith("$base/")) return null
    return path.removePrefix(base).ifEmpty { "/" }
}

/** [url]'s route on [server], compared after decoding so `/%61uth` and `//auth` both count as `/auth`. */
internal fun routeOf(server: String, url: String): Route {
    val base = server.toHttpUrlOrNull() ?: return Route.Elsewhere
    val target = url.toHttpUrlOrNull() ?: return Route.Elsewhere
    if (target.scheme != base.scheme || target.host != base.host || target.port != base.port) return Route.Elsewhere
    val prefix = routedPath(base.encodedPath) ?: return Route.Elsewhere
    val routed = routedPath(target.encodedPath)
        ?: return relative(lenientPath(base.encodedPath), lenientPath(target.encodedPath))?.let(Route::Unsafe) ?: Route.Elsewhere
    return relative(prefix, routed)?.let(Route::Path) ?: Route.Elsewhere
}

/** True for [path] itself and anything below it, with or without a query. */
internal fun String.isUnder(path: String): Boolean {
    val bare = substringBefore('?')
    return bare == path || bare.startsWith("$path/")
}
