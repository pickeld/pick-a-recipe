package com.pickel.pickarecipe.share

import android.content.ContentResolver
import android.content.Intent
import android.net.Uri
import androidx.core.content.IntentCompat
import androidx.core.net.toUri

/** What `POST /api/kitchen/import/photos` reads at most (import_api.MAX_PHOTOS); it drops the rest. */
internal const val MAX_PHOTOS = 8

/** The server's cap on each photo (images.MAX_IMAGE_BYTES). */
internal const val MAX_PHOTO_BYTES = 15L * 1024 * 1024

/** The server's cap on an uploaded file (importers.MAX_ARCHIVE_BYTES). */
internal const val MAX_PDF_BYTES = 200L * 1024 * 1024

/** What a share brought, as the sheet offers it. URIs are kept as strings so the model stays plain Kotlin. */
sealed interface Shared {
    data class Link(val url: String) : Shared

    /** The first [MAX_PHOTOS] of [count] shared images, in the order they were shared. */
    data class Photos(val uris: List<String>, val count: Int = uris.size) : Shared

    data class Pdf(val uri: String) : Shared

    /** Text without a link the app can import. */
    data object None : Shared

    /**
     * Files the app can't import: another type, a mix of photos and a PDF, more than one PDF,
     * or a URI the app must not read (not `content:`, or one of its own providers).
     */
    data object Unsupported : Shared
}

/**
 * The share in an intent's parts. Streams come from `EXTRA_STREAM` ([extraStreams]), and from
 * the intent's ClipData ([clipUris]) only when it has none: some apps fill one, some the other.
 * Each stream's type is [typeOf] (the provider's `ContentResolver.getType`), else the intent's
 * declared [type]; the upload checks the bytes as well. A `text/` share imports its link as
 * before, whatever streams it carries.
 */
fun parseShare(
    action: String?,
    type: String?,
    text: CharSequence?,
    subject: CharSequence?,
    extraStreams: List<String>,
    clipUris: List<String>,
    ownPackage: String,
    typeOf: (String) -> String?,
): Shared {
    if (action != Intent.ACTION_SEND && action != Intent.ACTION_SEND_MULTIPLE) return Shared.None
    if (type?.startsWith("text/", ignoreCase = true) == true) {
        // A text share's ClipData is often only the sharesheet's preview image: the link is what was sent.
        if (action != Intent.ACTION_SEND) return Shared.None
        return when (val link = parseSharedLink(text, subject)) {
            is SharedLink.Found -> Shared.Link(link.url)
            SharedLink.None -> Shared.None
        }
    }
    val streams = extraStreams.ifEmpty { clipUris }.distinct()
    if (streams.isEmpty() || streams.any { !readable(it, ownPackage) }) return Shared.Unsupported
    val kinds = streams.map { (typeOf(it) ?: type)?.lowercase()?.substringBefore(';')?.trim() }
    return when {
        kinds.all { it?.startsWith("image/") == true } -> Shared.Photos(streams.take(MAX_PHOTOS), streams.size)
        streams.size == 1 && kinds.single() == "application/pdf" -> Shared.Pdf(streams.single())
        else -> Shared.Unsupported
    }
}

/**
 * Only another app's `content:` URI. A `file:` URI, or one of this app's own providers, would
 * let any app have the share upload this app's private files.
 */
private fun readable(uri: String, ownPackage: String): Boolean {
    val rest = uri.takeIf { it.startsWith("content://", ignoreCase = true) }?.substring(10) ?: return false
    val authority = rest.substringBefore('/').substringAfterLast('@').lowercase()
    if (authority.isEmpty()) return false
    return authority.split(';').none { it == ownPackage.lowercase() || it.startsWith("${ownPackage.lowercase()}.") }
}

/** [parseShare] on a real intent; [resolver] tells each stream's type. Cheap: no stream is opened. */
fun sharedContentOf(intent: Intent?, resolver: ContentResolver, ownPackage: String): Shared {
    intent ?: return Shared.None
    val extra = when (intent.action) {
        Intent.ACTION_SEND -> listOfNotNull(IntentCompat.getParcelableExtra(intent, Intent.EXTRA_STREAM, Uri::class.java))
        Intent.ACTION_SEND_MULTIPLE ->
            IntentCompat.getParcelableArrayListExtra(intent, Intent.EXTRA_STREAM, Uri::class.java).orEmpty().filterNotNull()
        else -> emptyList()
    }
    val clip = intent.clipData?.let { data -> (0 until data.itemCount).mapNotNull { data.getItemAt(it).uri } }.orEmpty()
    return parseShare(
        intent.action,
        intent.type,
        intent.getCharSequenceExtra(Intent.EXTRA_TEXT),
        intent.getCharSequenceExtra(Intent.EXTRA_SUBJECT),
        extra.map(Uri::toString),
        clip.map(Uri::toString),
        ownPackage,
    ) { uri ->
        try {
            resolver.getType(uri.toUri())
        } catch (e: SecurityException) {
            null
        }
    }
}
