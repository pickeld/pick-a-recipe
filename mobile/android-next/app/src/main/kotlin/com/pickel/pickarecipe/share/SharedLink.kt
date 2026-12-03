package com.pickel.pickarecipe.share

import android.content.Intent
import java.net.Inet4Address
import java.net.InetAddress
import okhttp3.HttpUrl.Companion.toHttpUrlOrNull

/** Past this much of each shared text nothing is scanned: a share is a link and a caption, not a document. */
internal const val MAX_SHARED_CHARS = 8192

/** The server's own URL limit (url_safety._MAX_URL_LEN). */
internal const val MAX_URL_CHARS = 2048

// Follows url_safety.extract_shared_url, so the app and the server pick the same link.
private val URL_IN_TEXT = Regex("https?://[^\\s<>\"']+", RegexOption.IGNORE_CASE)
private const val TRAILING_PUNCTUATION = ".,;:!?…"
private val CLOSERS = mapOf(')' to '(', ']' to '[', '}' to '{')
private val BLOCKED_HOSTS = setOf("localhost", "metadata.google.internal")

/** What a share brought: one link to import, or nothing the app can import. */
sealed interface SharedLink {
    data class Found(val url: String) : SharedLink

    data object None : SharedLink
}

/**
 * The link a share of [text] and [subject] imports: the first acceptable http(s)
 * link in [text], else in [subject]. Apps share "Try this! https://…", or a title
 * as the subject and the link as the text. Only the first [MAX_SHARED_CHARS] of
 * each are scanned. A link the server would refuse without a DNS lookup (other
 * scheme, credentials, local host or non-public IP literal, a port other than
 * 80 or 443, too long) is
 * skipped; the server still runs its full check before anything is fetched.
 */
fun parseSharedLink(text: CharSequence?, subject: CharSequence?): SharedLink {
    for (source in listOf(text, subject)) {
        if (source.isNullOrEmpty()) continue
        val scanned = source.subSequence(0, minOf(source.length, MAX_SHARED_CHARS))
        for (match in URL_IN_TEXT.findAll(scanned)) {
            val candidate = trimCandidate(match.value)
            if (acceptable(candidate)) return SharedLink.Found(candidate)
        }
    }
    return SharedLink.None
}

/** The link in an `ACTION_SEND` of `text/plain`; anything else brings nothing. */
fun sharedLinkOf(intent: Intent?): SharedLink {
    if (intent?.action != Intent.ACTION_SEND) return SharedLink.None
    val type = intent.type ?: return SharedLink.None
    if (!type.startsWith("text/", ignoreCase = true)) return SharedLink.None
    return parseSharedLink(
        intent.getCharSequenceExtra(Intent.EXTRA_TEXT),
        intent.getCharSequenceExtra(Intent.EXTRA_SUBJECT),
    )
}

/** Drops sentence punctuation and closing brackets the link itself did not open. */
private fun trimCandidate(raw: String): String {
    var candidate = raw
    while (candidate.isNotEmpty()) {
        val last = candidate.last()
        val opener = CLOSERS[last]
        candidate = when {
            last in TRAILING_PUNCTUATION -> candidate.dropLast(1)
            opener != null && candidate.count { it == last } > candidate.count { it == opener } -> candidate.dropLast(1)
            else -> return candidate
        }
    }
    return candidate
}

private fun acceptable(candidate: String): Boolean {
    if (candidate.length > MAX_URL_CHARS) return false
    val url = candidate.toHttpUrlOrNull() ?: return false
    if (url.username.isNotEmpty() || url.password.isNotEmpty()) return false
    if (url.port != 80 && url.port != 443) return false
    val host = url.host.lowercase().trimEnd('.')
    if (host in BLOCKED_HOSTS || host.endsWith(".localhost") || host.endsWith(".local")) return false
    return !isNonGlobalIpLiteral(host)
}

private val IPV4_LITERAL = Regex("""(25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)(\.(25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)){3}""")

/** An address range as its leading bytes and prefix length. */
private class Cidr(val prefix: ByteArray, val bits: Int) {
    fun contains(address: ByteArray): Boolean {
        if (address.size != prefix.size) return false
        for (i in 0 until bits) {
            val mask = 0x80 ushr (i % 8)
            if ((address[i / 8].toInt() and mask) != (prefix[i / 8].toInt() and mask)) return false
        }
        return true
    }
}

private fun cidr(address: String, bits: Int) = Cidr(InetAddress.getByName(address).address, bits)

// What Python's ipaddress does not count as global (url_safety checks is_global), plus multicast.
private val NON_GLOBAL_V4 = listOf(
    cidr("0.0.0.0", 8), cidr("10.0.0.0", 8), cidr("100.64.0.0", 10), cidr("127.0.0.0", 8),
    cidr("169.254.0.0", 16), cidr("172.16.0.0", 12), cidr("192.0.0.0", 24), cidr("192.0.2.0", 24),
    cidr("192.168.0.0", 16), cidr("198.18.0.0", 15), cidr("198.51.100.0", 24), cidr("203.0.113.0", 24),
    cidr("224.0.0.0", 4), cidr("240.0.0.0", 4),
)
private val NON_GLOBAL_V6 = listOf(
    cidr("::", 127), cidr("::ffff:0:0", 96), cidr("64:ff9b:1::", 48), cidr("100::", 64), cidr("2001::", 23),
    cidr("2001:db8::", 32), cidr("2002::", 16), cidr("fc00::", 7), cidr("fe80::", 10), cidr("ff00::", 8),
)

/**
 * True for an IP literal host that isn't globally routable: private, loopback,
 * link-local, CGNAT, unique-local, documentation, multicast and the like.
 * Only literals are parsed, so this never looks a name up.
 */
internal fun isNonGlobalIpLiteral(host: String): Boolean {
    val literal = host.removePrefix("[").removeSuffix("]")
    if (':' !in literal && !IPV4_LITERAL.matches(literal)) return false
    val address = try {
        InetAddress.getByName(literal)
    } catch (e: IllegalArgumentException) {
        return false
    } catch (e: java.net.UnknownHostException) {
        return false
    }
    // An IPv4-mapped IPv6 literal comes back as its IPv4 address.
    val ranges = if (address is Inet4Address) NON_GLOBAL_V4 else NON_GLOBAL_V6
    return ranges.any { it.contains(address.address) }
}
