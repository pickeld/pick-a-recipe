package com.pickel.pickarecipe.share

import android.content.Context
import android.content.Intent
import android.net.Uri
import android.os.Process
import androidx.core.content.IntentCompat
import androidx.core.net.toUri
import java.io.ByteArrayOutputStream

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

    /**
     * One shared video. [text] is the caption shared with it (`EXTRA_TEXT`), which the server reads
     * like a video description; [title] is `EXTRA_SUBJECT`. [size] is the provider's, when it says.
     */
    data class Video(val uri: String, val text: String? = null, val title: String? = null, val size: Long? = null) : Shared

    /** Text without a link the app can import. */
    data object None : Shared

    /**
     * Files the app can't import: another type, a mix of photos and a PDF, more than one PDF or
     * video (only a single video is uploaded, so several are refused rather than half-imported), or a URI the app must not read (not `content:`, or one of its own providers).
     */
    data object Unsupported : Shared
}

/**
 * The share in an intent's parts. Streams come from `EXTRA_STREAM` ([extraStreams]), and from
 * the intent's ClipData ([clipUris]) only when it has none: some apps fill one, some the other.
 * Each stream's type is [typeOf] (the provider's `ContentResolver.getType`), else the intent's
 * declared [type]; the upload checks the bytes as well. A video keeps the share's [text] as its
 * caption and [subject] as its title. A `text/` share imports its link as
 * before, whatever streams it carries. [ownProvider] says whether a URI that passes the name
 * check still belongs to this app (the real resolver's view of it).
 *
 * Only the streams that would be imported are typed and resolved, and typing stops at the first
 * one that is not an image: each is a binder call to the sender, made before the sheet shows.
 */
fun parseShare(
    action: String?,
    type: String?,
    text: CharSequence?,
    subject: CharSequence?,
    extraStreams: List<String>,
    clipUris: List<String>,
    ownPackage: String,
    ownProvider: (String) -> Boolean = { false },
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
    val kept = streams.take(MAX_PHOTOS)
    if (kept.any(ownProvider)) return Shared.Unsupported
    fun kind(uri: String) = (typeOf(uri) ?: type)?.lowercase()?.substringBefore(';')?.trim()
    val first = kind(kept.first())
    return when {
        first == "application/pdf" -> if (streams.size == 1) Shared.Pdf(streams.single()) else Shared.Unsupported
        first?.startsWith("video/") == true ->
            if (action == Intent.ACTION_SEND && streams.size == 1) {
                Shared.Video(streams.single(), text?.toString()?.trim()?.ifEmpty { null }, subject?.toString()?.trim()?.ifEmpty { null })
            } else {
                Shared.Unsupported
            }
        first?.startsWith("image/") == true && kept.drop(1).all { kind(it)?.startsWith("image/") == true } ->
            Shared.Photos(kept, streams.size)
        else -> Shared.Unsupported
    }
}

/**
 * Only another app's `content:` URI. A `file:` URI, or one of this app's own providers, would
 * let any app have the share upload this app's private files.
 */
private fun readable(uri: String, ownPackage: String): Boolean {
    val authority = shareAuthority(uri) ?: return false
    val own = ownPackage.lowercase()
    return authority.split(';').none { it == own || it.startsWith("$own.") }
}

/**
 * The provider authority a `content:` [uri] reaches, as the resolver finds it: the authority
 * ends at `/`, `\`, `?` or `#` (android.net.Uri), is percent-decoded (`Uri.getAuthority`), and
 * loses a `userId@` prefix. Checking the raw text instead would let `com%2Epickel…` through.
 */
internal fun shareAuthority(uri: String): String? {
    if (!uri.startsWith("content://", ignoreCase = true)) return null
    val raw = uri.substring(10).takeWhile { it !in "/\\?#" }
    return percentDecoded(raw).substringAfterLast('@').lowercase().ifEmpty { null }
}

/** `%XX` escapes as UTF-8 bytes, as `Uri.decode` reads them; everything else as it is. */
private fun percentDecoded(text: String): String {
    val out = StringBuilder()
    val bytes = ByteArrayOutputStream()
    var i = 0
    while (i < text.length) {
        val high = text.getOrNull(i + 1)?.digitToIntOrNull(16)
        val low = text.getOrNull(i + 2)?.digitToIntOrNull(16)
        val byte = if (text[i] == '%' && high != null && low != null) high * 16 + low else null
        if (byte != null) {
            bytes.write(byte)
            i += 3
            continue
        }
        if (bytes.size() > 0) out.append(bytes.toString(Charsets.UTF_8.name())).also { bytes.reset() }
        out.append(text[i++])
    }
    if (bytes.size() > 0) out.append(bytes.toString(Charsets.UTF_8.name()))
    return out.toString()
}

/**
 * Whether [uri]'s provider, as Android parses and resolves it, is this app's. One that doesn't
 * resolve (another app's, hidden by package visibility) is left to the name check.
 */
private fun ownedByThisApp(context: Context, uri: String, cache: MutableMap<String, Boolean>): Boolean {
    val authority = uri.toUri().authority?.substringAfterLast('@') ?: return true
    return cache.getOrPut(authority) {
        try {
            val info = context.packageManager.resolveContentProvider(authority, 0)
            info != null && (info.packageName == context.packageName || info.applicationInfo?.uid == Process.myUid())
        } catch (e: RuntimeException) {
            true
        }
    }
}

/**
 * [parseShare] on a real intent; [context]'s resolver tells each stream's type, and a video's
 * size (one query, so the sheet can show it and refuse one past the cap). No stream is opened.
 */
fun sharedContentOf(intent: Intent?, context: Context): Shared {
    intent ?: return Shared.None
    val owners = mutableMapOf<String, Boolean>()
    val extra = when (intent.action) {
        Intent.ACTION_SEND -> listOfNotNull(IntentCompat.getParcelableExtra(intent, Intent.EXTRA_STREAM, Uri::class.java))
        Intent.ACTION_SEND_MULTIPLE ->
            IntentCompat.getParcelableArrayListExtra(intent, Intent.EXTRA_STREAM, Uri::class.java).orEmpty().filterNotNull()
        else -> emptyList()
    }
    val clip = intent.clipData?.let { data -> (0 until data.itemCount).mapNotNull { data.getItemAt(it).uri } }.orEmpty()
    val shared = parseShare(
        intent.action,
        intent.type,
        intent.getCharSequenceExtra(Intent.EXTRA_TEXT),
        intent.getCharSequenceExtra(Intent.EXTRA_SUBJECT),
        extra.map(Uri::toString),
        clip.map(Uri::toString),
        context.packageName,
        ownProvider = { ownedByThisApp(context, it, owners) },
    ) { uri ->
        try {
            context.contentResolver.getType(uri.toUri())
        } catch (e: SecurityException) {
            null
        }
    }
    return if (shared is Shared.Video) shared.copy(size = ResolverFiles(context.contentResolver).size(shared.uri)) else shared
}
