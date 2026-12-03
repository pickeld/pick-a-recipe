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

/** True for [path] itself and anything below it, with or without a query. */
internal fun String.isUnder(path: String): Boolean {
    val bare = substringBefore('?')
    return bare == path || bare.startsWith("$path/")
}
