package com.pickel.pickarecipe.share

import android.content.Intent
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
 * scheme, credentials, local host, a port other than 80 or 443, too long) is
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
    return host !in BLOCKED_HOSTS && !host.endsWith(".localhost") && !host.endsWith(".local")
}
