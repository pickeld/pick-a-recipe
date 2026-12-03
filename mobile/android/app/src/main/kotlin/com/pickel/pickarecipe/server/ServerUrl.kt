package com.pickel.pickarecipe.server

import java.net.URI
import java.net.URISyntaxException
import java.util.Locale
import okhttp3.HttpUrl.Companion.toHttpUrlOrNull

private val HOSTNAME = Regex("^[A-Za-z0-9]([A-Za-z0-9.\\-]*[A-Za-z0-9])?$")
private val IPV6 = Regex("^[0-9A-Fa-f:.]+$")
// The former Flutter app's Dart \s and trim() covered Unicode whitespace, U+0085 and U+FEFF.
// Android's ICU regex rejects the (?U) flag at runtime (desktop Java accepts it), so test
// characters directly.
private fun isSpace(c: Char): Boolean = c.isWhitespace() || c == '\u0085' || c == '\uFEFF'
private val DEFAULT_PORTS = mapOf("http" to 80, "https" to 443)
private val DOT_SEGMENTS = setOf(".", "..")

/**
 * Turns what somebody types into a canonical base URL, or null if it cannot be one.
 *
 * Mirrors the former Flutter app's server_store.dart (git ba44f46^); the shared vectors are in
 * docs/plans/p1-1-android-skeleton.md. No scheme means https. Userinfo, query
 * and fragment are dropped, and trailing slashes are stripped from the raw path
 * so an encoded %2F survives.
 */
fun normaliseServerUrl(input: String): String? {
    val text = input.trim(::isSpace)
    if (text.isEmpty() || text.any(::isSpace)) return null
    val withScheme = if ("://" in text) text else "https://$text"

    val scheme = withScheme.substringBefore("://").lowercase(Locale.ROOT)
    val defaultPort = DEFAULT_PORTS[scheme] ?: return null
    val rest = withScheme.substringAfter("://").substringBefore('#').substringBefore('?')
    val authority = rest.substringBefore('/').substringAfterLast('@')
    val rawPath = rest.substring(rest.substringBefore('/').length)

    val bracketed = authority.startsWith("[")
    val host = if (bracketed) authority.substringBefore(']', "").drop(1) else authority.substringBefore(':')
    val afterHost = authority.substring(if (bracketed) host.length + 2 else host.length)
    val hostOk = if (bracketed) host.contains(':') && IPV6.matches(host) else HOSTNAME.matches(host)
    if (!hostOk || (afterHost.isNotEmpty() && !afterHost.startsWith(":"))) return null

    val port = if (afterHost.isEmpty()) {
        null
    } else {
        val digits = afterHost.drop(1)
        if (digits.isEmpty() || !digits.all { it in '0'..'9' }) return null
        digits.toIntOrNull()?.takeIf { it in 1..65535 } ?: return null
    }

    // URI rejects malformed escapes and quotes non-ASCII characters, leaving
    // existing escapes such as %2F as they are.
    val path = try {
        URI(URI("http://h$rawPath").toASCIIString()).rawPath.trimEnd('/')
    } catch (e: URISyntaxException) {
        return null
    }

    // A dot segment would be resolved away by the HTTP client or the server, so the
    // address checked would not be the one saved. Refuse it rather than guess.
    if (path.split('/').any { it.replace("%2e", ".", ignoreCase = true) in DOT_SEGMENTS }) return null

    val canonicalHost = host.lowercase(Locale.ROOT).let { if (bracketed) "[$it]" else it }
    val portPart = if (port == null || port == defaultPort) "" else ":$port"
    val canonical = "$scheme://$canonicalHost$portPart$path"
    // The patterns above are loose (empty labels, bad IPv6 groups); the client that
    // makes the request has the final say.
    return canonical.takeIf { "$it/".toHttpUrlOrNull() != null }
}

/** True for an address whose traffic is readable in transit. Allowed, but the picker says so. */
fun isInsecureServerUrl(baseUrl: String): Boolean = baseUrl.startsWith("http://")

/** True for a canonical address under a sub-path. The web app has no router basename, so these are refused for now. */
fun hasServerSubPath(baseUrl: String): Boolean = '/' in baseUrl.substringAfter("://")
