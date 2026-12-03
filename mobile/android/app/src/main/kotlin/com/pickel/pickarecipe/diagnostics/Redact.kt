package com.pickel.pickarecipe.diagnostics

import java.net.URI
import java.net.URISyntaxException

/**
 * P3-3: strips secrets from text that goes into a shared diagnostics report. Applied to every
 * log line when it is recorded, so nothing secret reaches the ring buffer or its cache file.
 * Errs on the side of removing too much: a report missing a detail is better than a leaked token.
 */
object Redact {
    const val MARK = "[redacted]"

    private val rules: List<Pair<Regex, String>> = listOf(
        // Cookie and Authorization headers keep nothing after the name, whatever the scheme.
        Regex("""(?i)\b((?:set-)?cookie|authorization)\s*[:=]\s*[^\r\n]*""") to "$1: $MARK",
        Regex("""(?i)\b(bearer|basic)\s+[A-Za-z0-9._~+/=-]+""") to "$1 $MARK",
        // user:password@ in a URL.
        Regex("""(?i)([a-z][a-z0-9+.-]*://)[^/\s@?#]+@""") to "$1$MARK@",
        // Every query string and fragment, the handoff's ?code= included.
        Regex("""\?[^\s"'<>]+""") to "?$MARK",
        Regex("""(?i)(\b[a-z][a-z0-9+.-]*://[^\s"'<>#]*)#[^\s"'<>]*""") to "$1#$MARK",
        // name=value and "name": "value" for names that hold secrets.
        Regex(
            """(?i)\b((?:access|refresh|id|auth|session|csrf)?_?token|code(?:_verifier)?|password|passwd|secret|api_?key|session(?:id)?)(["']?\s*[:=]\s*["']?)[^\s"'&,;}]+""",
        ) to "$1$2$MARK",
        Regex("""[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}""") to "[email]",
        // JWTs, then any other long opaque run (token_urlsafe(32) is 43 characters).
        Regex("""\beyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]*""") to MARK,
        Regex("""(?<![A-Za-z0-9_-])(?=[A-Za-z0-9_-]*[0-9])(?=[A-Za-z0-9_-]*[A-Za-z])[A-Za-z0-9_-]{32,}""") to MARK,
    )

    fun text(input: String): String = rules.fold(input) { text, (regex, replacement) -> regex.replace(text, replacement) }

    /**
     * `scheme://host:port` of [url], the default port filled in, or null for anything that isn't
     * an absolute http(s) URL. Never a path, query, fragment or user info.
     */
    fun origin(url: String): String? {
        val uri = try {
            URI(url.trim())
        } catch (e: URISyntaxException) {
            return null
        }
        val scheme = uri.scheme?.lowercase() ?: return null
        val host = uri.host?.lowercase()?.takeIf { it.isNotEmpty() } ?: return null
        val port = when {
            uri.port != -1 -> uri.port
            scheme == "https" -> 443
            scheme == "http" -> 80
            else -> return null
        }
        return "$scheme://$host:$port"
    }
}
