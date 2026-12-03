package com.pickel.pickarecipe.nav.feel

import com.pickel.pickarecipe.bridge.Origins
import java.io.ByteArrayOutputStream
import java.net.URLDecoder
import java.util.Base64

object DownloadRules {
    /** Extensions the web's downloads use; MimeTypeMap covers the rest on a device. */
    private val KNOWN = mapOf(
        "json" to "application/json",
        "pdf" to "application/pdf",
        "txt" to "text/plain",
        "ics" to "text/calendar",
        "csv" to "text/csv",
        "zip" to "application/zip",
        "jpg" to "image/jpeg",
        "jpeg" to "image/jpeg",
        "png" to "image/png",
        "webp" to "image/webp",
        "gif" to "image/gif",
        "heic" to "image/heic",
    )

    private const val MAX_NAME = 120

    /** A `data:` URL decodes to at most this many bytes. */
    const val MAX_DATA_BYTES = 25 * 1024 * 1024

    /** What forgiving-base64 drops: ASCII whitespace, and nothing else. */
    private const val BASE64_WHITESPACE = " \t\n\r\u000C"

    fun mimeForExtension(ext: String, platform: (String) -> String? = { null }): String? =
        ext.lowercase().removePrefix(".").let { KNOWN[it] ?: platform(it) }

    fun extensionForMime(mime: String?, platform: (String) -> String? = { null }): String? {
        val bare = mime?.substringBefore(';')?.trim()?.lowercase()?.takeIf { it.isNotEmpty() } ?: return null
        return KNOWN.entries.firstOrNull { it.value == bare }?.key ?: platform(bare)
    }

    /** RFC 6266 `filename*` (UTF-8) first, then `filename`. */
    fun contentDispositionName(header: String?): String? {
        if (header.isNullOrBlank()) return null
        Regex("""filename\*\s*=\s*(?:UTF-8|utf-8)'[^']*'([^;]+)""").find(header)?.let { match ->
            runCatching { URLDecoder.decode(match.groupValues[1].trim().replace("+", "%2B"), "UTF-8") }.getOrNull()
                ?.takeIf { it.isNotBlank() }?.let { return it }
        }
        val plain = Regex("""(?:^|;)\s*filename\s*=\s*(?:"((?:\\.|[^"\\])*)"|([^;]+))""").find(header) ?: return null
        val quoted = plain.groupValues[1].takeIf { plain.groups[1] != null }?.replace(Regex("""\\(.)"""), "$1")
        return (quoted ?: plain.groupValues[2].trim()).takeIf { it.isNotBlank() }
    }

    /** The last path segment of [url], decoded, or null. */
    fun urlName(url: String): String? {
        val path = url.substringBefore('#').substringBefore('?').substringAfter("://", "").substringAfter('/', "")
        val last = path.substringAfterLast('/').takeIf { it.isNotBlank() } ?: return null
        return runCatching { URLDecoder.decode(last.replace("+", "%2B"), "UTF-8") }.getOrDefault(last)
    }

    /**
     * A display name safe for MediaStore: no directories, control or bidi characters (a right-to-left
     * override could disguise `cod.exe` as `exe.doc`), nothing a file system reserves, at most
     * [MAX_NAME] characters with the extension kept, and an extension from [mimeType] when it has none.
     */
    fun sanitize(raw: String?, mimeType: String?, extOf: (String) -> String? = { null }): String {
        val base = raw.orEmpty().substringAfterLast('/').substringAfterLast('\\')
        var name = base.filter { c ->
            !c.isISOControl() && c !in "<>:\"|?*" && Character.getType(c) != Character.FORMAT.toInt()
        }.trim().trimStart('.').trimEnd('.', ' ')
        if (name.isEmpty()) name = "download"
        val dot = name.lastIndexOf('.')
        val hasExt = dot > 0 && name.length - dot - 1 in 1..10
        val ext = if (hasExt) name.substring(dot + 1) else extensionForMime(mimeType, extOf).orEmpty()
        val suffix = if (ext.isEmpty()) "" else ".$ext"
        val stem = (if (hasExt) name.substring(0, dot) else name)
            .take(MAX_NAME - suffix.length).trimEnd('.', ' ').ifEmpty { "download" }
        return stem + suffix
    }

    /**
     * A `data:` URL's MIME type and bytes, or null when it is malformed or would decode to more than
     * [maxBytes]. The bound is checked on the URL's length, before anything is allocated.
     */
    fun decodeDataUrl(url: String, maxBytes: Int = MAX_DATA_BYTES): Pair<String, ByteArray>? {
        if (!url.regionMatches(0, "data:", 0, 5, ignoreCase = true)) return null
        val comma = url.indexOf(',').takeIf { it > 0 } ?: return null
        val meta = url.substring(5, comma).split(';').map { it.trim() }
        val base64 = meta.drop(1).any { it.equals("base64", ignoreCase = true) }
        // Base64 is 4 characters per 3 bytes; anything else at least 1 character per byte.
        val payload = (url.length - comma - 1).toLong()
        if ((if (base64) payload / 4 * 3 + 2 else payload) > maxBytes) return null
        val mime = meta.first().ifEmpty { "text/plain" }.lowercase()
        val raw = percentDecode(url.substring(comma + 1)) ?: return null
        val bytes = if (base64) decodeBase64(raw) ?: return null else raw
        return mime to bytes
    }

    /**
     * Percent-decodes [s] straight to bytes: `%XX` is that byte and any other character its UTF-8
     * bytes, so a binary `%FF` survives (a String round trip turns it into U+FFFD). `+` stays `+`.
     * Null on a truncated or non-hex escape.
     */
    fun percentDecode(s: String): ByteArray? {
        val out = ByteArrayOutputStream(s.length)
        var i = 0
        while (i < s.length) {
            if (s[i] == '%') {
                if (i + 2 >= s.length) return null
                val hi = Character.digit(s[i + 1], 16)
                val lo = Character.digit(s[i + 2], 16)
                if (hi < 0 || lo < 0) return null
                out.write(hi * 16 + lo)
                i += 3
            } else {
                val end = s.indexOf('%', i).let { if (it < 0) s.length else it }
                out.write(s.substring(i, end).toByteArray(Charsets.UTF_8))
                i = end
            }
        }
        return out.toByteArray()
    }

    /** `download.save`'s base64 payload, or null when it is not base64 or decodes to more than [maxBytes]. */
    fun decodeInline(base64: String, maxBytes: Int): ByteArray? {
        // Checked before decoding: 4 characters per 3 bytes, plus room for line breaks.
        if (base64.length.toLong() > maxBytes.toLong() / 3 * 4 * 105 / 100 + 8) return null
        // Latin-1 turns anything outside it into '?', which the strict decoder refuses.
        return decodeBase64(base64.toByteArray(Charsets.ISO_8859_1))?.takeIf { it.size <= maxBytes }
    }

    /** Forgiving-base64: ASCII whitespace dropped, then the strict decoder, so any other junk fails. */
    fun decodeBase64(encoded: ByteArray): ByteArray? {
        val kept = ByteArray(encoded.size)
        var n = 0
        for (b in encoded) if (b.toInt().toChar() !in BASE64_WHITESPACE) kept[n++] = b
        return try {
            Base64.getDecoder().decode(kept.copyOf(n))
        } catch (e: IllegalArgumentException) {
            null
        }
    }

    /** WebView cookies go only to the server's own origin: scheme, host and port exactly. */
    fun sendsCookies(server: String?, url: String): Boolean = server != null && Origins.same(server, url)

    /**
     * Whether a download may follow a redirect to [next]: http(s) only, and a download that carries
     * cookies never leaves the server's origin. Such a redirect fails the download rather than
     * continuing without cookies: the session never reaches another host, and an unauthenticated
     * fetch never saves an error page as the file.
     */
    fun redirectAllowed(server: String?, carriesCookies: Boolean, next: String): Boolean =
        Origins.of(next) != null && (!carriesCookies || sendsCookies(server, next))

    /** The MIME type without parameters; `application/octet-stream` and blanks give way to the extension's. */
    fun effectiveMime(header: String?, filename: String, mimeOf: (String) -> String? = { null }): String {
        val bare = header?.substringBefore(';')?.trim()?.lowercase()?.takeIf { it.isNotEmpty() && '/' in it }
        if (bare != null && bare != "application/octet-stream") return bare
        val ext = filename.substringAfterLast('.', "")
        return ext.takeIf { it.isNotEmpty() }?.let { mimeForExtension(it, mimeOf) } ?: bare ?: "application/octet-stream"
    }
}

/**
 * Hands each outcome to the attached presenter, or holds the last few until one attaches. A
 * presenter detaching only detaches itself: the next activity may start before the last one stops.
 */
class OutcomeRelay<T>(private val keep: Int = 3) {
    private val held = ArrayDeque<T>()
    private var presenter: ((T) -> Unit)? = null

    fun offer(outcome: T) {
        presenter?.let { return it(outcome) }
        held.addLast(outcome)
        if (held.size > keep) held.removeFirst()
    }

    fun attach(show: (T) -> Unit) {
        presenter = show
        while (held.isNotEmpty()) show(held.removeFirst())
    }

    fun detach(show: (T) -> Unit) {
        if (presenter === show) presenter = null
    }
}
