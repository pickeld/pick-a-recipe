package com.pickel.pickarecipe.nav.feel

import android.content.Intent

/** Where an `<input type="file">` goes. */
sealed interface ChooserRoute {
    data class Photos(val multiple: Boolean) : ChooserRoute
    data object Camera : ChooserRoute
    data class Documents(val mimeTypes: List<String>, val multiple: Boolean) : ChooserRoute
}

/** One URI from a picker's result Intent, split by `android.net.Uri`. */
data class PickedUri(val uri: String, val scheme: String?, val authority: String?)

object FileRules {
    /** Extensions the web's inputs use; MimeTypeMap covers the rest on a device. */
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

    private const val ANY = "*/*"

    fun mimeForExtension(ext: String, platform: (String) -> String? = { null }): String? =
        ext.lowercase().removePrefix(".").let { KNOWN[it] ?: platform(it) }

    /**
     * Image-only accept lists go to the Photo Picker, or the camera when the input asks for capture
     * of a single image. Everything else opens the document picker; one accept entry it cannot map
     * to a MIME type (`.paprikarecipes`) widens it to any file, or that file could not be picked.
     */
    fun chooserRoute(
        acceptTypes: Array<String>?,
        multiple: Boolean,
        capture: Boolean,
        mimeOf: (String) -> String? = { null },
    ): ChooserRoute {
        val entries = acceptTypes.orEmpty().flatMap { it.split(',') }.map { it.trim().lowercase() }.filter { it.isNotEmpty() }
        val mimes = entries.map { entry -> if (entry.startsWith(".")) mimeForExtension(entry, mimeOf) else entry.takeIf { '/' in it } }
        val imageOnly = mimes.isNotEmpty() && mimes.all { it != null && it.startsWith("image/") }
        return when {
            imageOnly && capture && !multiple -> ChooserRoute.Camera
            imageOnly -> ChooserRoute.Photos(multiple)
            mimes.isEmpty() || mimes.any { it == null || it == ANY } -> ChooserRoute.Documents(listOf(ANY), multiple)
            else -> ChooserRoute.Documents(mimes.filterNotNull().distinct(), multiple)
        }
    }

    /**
     * The URIs a picker's result may hand the page: only from a successful result, only
     * [pickedUriAllowed] ones, and each only if [readable] says Android lets this process read it
     * now (`checkUriPermission` with the read flag). The result Intent's
     * [Intent.FLAG_GRANT_READ_URI_PERMISSION] proves nothing: whoever answers sets it, granted or
     * not. `checkUriPermission` also passes a provider that needs no grant, so which app may
     * answer at all is settled by pinning the picker to a system app ([FileChooser]).
     */
    fun acceptedPicks(ok: Boolean, picked: List<PickedUri>, packageName: String, readable: (PickedUri) -> Boolean): List<String> {
        if (!ok) return emptyList()
        return picked.filter { pickedUriAllowed(it.scheme, it.authority, packageName) && readable(it) }.map { it.uri }.distinct()
    }

    /**
     * A `content:` URI whose authority is not this app's ([packageName] or any `packageName.`
     * provider, the FileProvider included; a `user@` prefix is ignored). `file:` and every other
     * scheme are refused. This app can always read its own providers, so a picker could hand back
     * another document's capture: the only own FileProvider URI that reaches a page is the camera
     * URI its own request minted, accepted apart from this.
     */
    fun pickedUriAllowed(scheme: String?, authority: String?, packageName: String): Boolean {
        if (!scheme.equals("content", ignoreCase = true)) return false
        val host = authority?.substringAfterLast('@')?.lowercase()?.takeIf { it.isNotEmpty() } ?: return false
        val own = packageName.lowercase()
        return host != own && !host.startsWith("$own.")
    }
}

/**
 * One file picker open at a time, each request completed exactly once. A request while one is open
 * completes with null at once. A result counts only for the open request and the launch [K] it made
 * last, so a result of an earlier launch is dropped; and it reaches the page only while the
 * document that asked is still current, else the request completes with null.
 */
class PickerSlot<K : Any, V> {
    private class Request<K, V>(val sink: (List<V>?) -> Unit, val isCurrent: () -> Boolean) {
        var key: K? = null
    }

    private var open: Request<K, V>? = null

    val isOpen: Boolean get() = open != null

    /** False after completing [sink] with null, because another request is open. */
    fun begin(isCurrent: () -> Boolean = { true }, sink: (List<V>?) -> Unit): Boolean {
        if (open != null) {
            sink(null)
            return false
        }
        open = Request(sink, isCurrent)
        return true
    }

    /** The open request is about to launch [key]. */
    fun launching(key: K) {
        open?.key = key
    }

    /**
     * Completes the open request if it launched [key]: with [values] (null when empty) while its
     * document is current, else with null. True only when values reached the page.
     */
    fun finish(key: K, values: List<V>?): Boolean {
        val request = open?.takeIf { it.key == key } ?: return false
        open = null
        val given = values?.takeIf { it.isNotEmpty() && request.isCurrent() }
        request.sink(given)
        return given != null
    }

    /** Completes the open request with null: launch failure or owner teardown. */
    fun cancel() {
        val request = open ?: return
        open = null
        request.sink(null)
    }
}

/**
 * Camera captures a page received. The WebView reads a capture when the form uploads it, so each
 * is kept while the document it went to is current, and at most [maxAgeMs].
 */
class KeptCaptures<F>(private val now: () -> Long, private val maxAgeMs: Long = 60 * 60_000L) {
    private class Kept<F>(val file: F, val isCurrent: () -> Boolean, val at: Long)

    private val kept = mutableListOf<Kept<F>>()

    fun keep(file: F, isCurrent: () -> Boolean) {
        kept += Kept(file, isCurrent, now())
    }

    /** Forgets and returns the captures no document can read any more. */
    fun expired(): List<F> {
        val time = now()
        val (gone, live) = kept.partition { !it.isCurrent() || time - it.at >= maxAgeMs }
        kept.retainAll(live.toSet())
        return gone.map { it.file }
    }

    /** The owner is gone, and its documents with it. */
    fun clear(): List<F> = kept.map { it.file }.also { kept.clear() }
}
