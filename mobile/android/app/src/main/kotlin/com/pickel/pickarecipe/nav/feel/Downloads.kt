package com.pickel.pickarecipe.nav.feel

import android.content.ActivityNotFoundException
import android.content.ContentValues
import android.content.Context
import android.content.Intent
import android.net.Uri
import android.provider.MediaStore
import android.view.View
import android.webkit.CookieManager
import android.webkit.MimeTypeMap
import androidx.core.net.toUri
import androidx.core.view.isVisible
import androidx.fragment.app.FragmentActivity
import androidx.lifecycle.DefaultLifecycleObserver
import androidx.lifecycle.LifecycleOwner
import com.google.android.material.snackbar.Snackbar
import com.pickel.pickarecipe.R
import com.pickel.pickarecipe.appGraph
import com.pickel.pickarecipe.bridge.Envelope
import com.pickel.pickarecipe.bridge.Origins
import com.pickel.pickarecipe.diagnostics.AppLog
import com.pickel.pickarecipe.session.profileCookies
import com.pickel.pickarecipe.web.PageHost
import java.io.IOException
import java.io.OutputStream
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import okhttp3.OkHttpClient
import okhttp3.Request

private val mimeOf: (String) -> String? = { MimeTypeMap.getSingleton().getMimeTypeFromExtension(it) }
private val extOf: (String) -> String? = { MimeTypeMap.getSingleton().getExtensionFromMimeType(it) }

/** How a save ended, for the activity on screen to report. */
sealed interface SaveOutcome {
    class Saved(val uri: Uri, val name: String, val mime: String) : SaveOutcome
    data object Failed : SaveOutcome
}

/**
 * The saving half of downloads, one per process on the app graph. An accepted save runs in this
 * scope, not an activity's, so recreating the activity never cancels it; its outcome goes through
 * [relay] to whichever activity of the same session is started, now or next, and never to
 * another session's. http(s) URLs are fetched by hand, hop by hop, and the WebView's cookies
 * ride only on hops to the server's own origin ([DownloadRules.sendsCookies]). Files go to MediaStore Downloads (API 29+, no permission).
 */
class DownloadSaver(private val app: Context) {
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main.immediate)
    private val client by lazy { OkHttpClient.Builder().followRedirects(false).followSslRedirects(false).build() }
    val relay = OutcomeRelay<SaveOutcome>()

    /** Runs [work] on the main thread; a non-null outcome is shown to [session] only. */
    fun run(session: String?, work: suspend () -> SaveOutcome?) {
        scope.launch { work()?.let { relay.offer(session, it) } }
    }

    /**
     * Follows up to [MAX_REDIRECTS] redirects by hand. A download that starts at the server's origin
     * carries its cookies and fails on a redirect to any other origin; one that starts elsewhere
     * never carries cookies, on any hop ([DownloadRules.redirectAllowed]).
     */
    suspend fun fetch(
        start: String,
        userAgent: String,
        disposition: String?,
        hint: String?,
        server: String?,
        jar: CookieManager?,
    ): SaveOutcome =
        withContext(Dispatchers.IO) {
            if (Origins.of(start) == null) return@withContext SaveOutcome.Failed
            val cookies = DownloadRules.sendsCookies(server, start)
            var url = start
            repeat(MAX_REDIRECTS + 1) {
                val request = Request.Builder().url(url).apply {
                    if (userAgent.isNotEmpty()) header("User-Agent", userAgent)
                    if (cookies && DownloadRules.sendsCookies(server, url)) {
                        jar?.getCookie(url)?.let { header("Cookie", it) }
                    }
                }.build()
                try {
                    client.newCall(request).execute().use { response ->
                        if (response.isRedirect) {
                            val next = response.header("Location")?.let { response.request.url.resolve(it)?.toString() }
                            if (next == null || !DownloadRules.redirectAllowed(server, cookies, next)) {
                                AppLog.w(TAG, "refused a download redirect (cookies=$cookies)")
                                return@withContext SaveOutcome.Failed
                            }
                            url = next
                            return@use
                        }
                        if (!response.isSuccessful) return@withContext SaveOutcome.Failed
                        val raw = DownloadRules.contentDispositionName(response.header("Content-Disposition"))
                            ?: DownloadRules.contentDispositionName(disposition)
                            ?: DownloadRules.urlName(response.request.url.toString())
                        val type = response.header("Content-Type") ?: hint
                        val name = DownloadRules.sanitize(raw, type, extOf)
                        return@withContext write(name, DownloadRules.effectiveMime(type, name, mimeOf)) { out ->
                            response.body.byteStream().use { it.copyTo(out) }
                        }
                    }
                } catch (e: IOException) {
                    AppLog.w(TAG, "download failed", e)
                    return@withContext SaveOutcome.Failed
                } catch (e: IllegalArgumentException) {
                    AppLog.w(TAG, "bad download URL", e)
                    return@withContext SaveOutcome.Failed
                }
            }
            SaveOutcome.Failed
        }

    /**
     * Pending until complete, so a half-written file never shows up. Published only when clearing
     * IS_PENDING updates exactly one row; on any failure, the provider's SecurityException
     * included, the pending row is deleted.
     */
    suspend fun write(name: String, mime: String, body: (OutputStream) -> Unit): SaveOutcome = withContext(Dispatchers.IO) {
        val resolver = app.contentResolver
        val values = ContentValues().apply {
            put(MediaStore.Downloads.DISPLAY_NAME, name)
            put(MediaStore.Downloads.MIME_TYPE, mime)
            put(MediaStore.Downloads.IS_PENDING, 1)
        }
        val uri = runCatching { resolver.insert(MediaStore.Downloads.getContentUri(MediaStore.VOLUME_EXTERNAL_PRIMARY), values) }
            .onFailure { AppLog.w(TAG, "insert failed", it) }.getOrNull()
            ?: return@withContext SaveOutcome.Failed
        var done = false
        try {
            (resolver.openOutputStream(uri) ?: throw IOException("no output stream")).use(body)
            val published = resolver.update(uri, ContentValues().apply { put(MediaStore.Downloads.IS_PENDING, 0) }, null, null)
            if (published != 1) {
                AppLog.w(TAG, "clearing IS_PENDING updated $published rows")
                return@withContext SaveOutcome.Failed
            }
            done = true
            SaveOutcome.Saved(uri, name, mime)
        } catch (e: IOException) {
            AppLog.w(TAG, "write failed", e)
            SaveOutcome.Failed
        } catch (e: SecurityException) {
            AppLog.w(TAG, "write refused", e)
            SaveOutcome.Failed
        } catch (e: IllegalStateException) {
            AppLog.w(TAG, "write failed", e)
            SaveOutcome.Failed
        } finally {
            if (!done) runCatching { resolver.delete(uri, null, null) }
        }
    }

    private companion object {
        const val TAG = "Downloads"
        const val MAX_REDIRECTS = 5
    }
}

/**
 * Downloads for one activity's WebViews: the DownloadListener and the `download` bridge component.
 * `data:` URLs are decoded off the main thread; a `blob:` URL lives only inside the page, so the web
 * sends its bytes through `download.save`. Accepted work runs in the app's [DownloadSaver], which
 * holds nothing of this activity; the activity shows outcomes while it is started.
 */
class Downloads(private val activity: FragmentActivity) {
    private val saver by lazy { activity.appGraph.downloads }

    /** The server origin, the only one that gets cookies; null leaves every download cookieless. */
    private val server: String? get() = (activity as? PageHost)?.server?.let { Origins.of(it) }

    /** The cookies of the pages' own profile, read on the main thread; never the default profile's. */
    private val jar: CookieManager? get() = (activity as? PageHost)?.profile?.let { profileCookies(it) }

    /** Whose results these are: an outcome reaches only a started activity of the same session. */
    private val session: String? get() = (activity as? FilesOwner)?.filesSession

    private val presenter: (SaveOutcome) -> Unit = { outcome ->
        when (outcome) {
            is SaveOutcome.Saved -> snackbar(activity.getString(R.string.download_saved, outcome.name), R.string.download_open) { open(outcome) }
            SaveOutcome.Failed -> snackbar(activity.getString(R.string.download_failed), null, null)
        }
    }

    init {
        activity.lifecycle.addObserver(object : DefaultLifecycleObserver {
            override fun onStart(owner: LifecycleOwner) = saver.relay.attach(session, presenter)
            override fun onStop(owner: LifecycleOwner) = saver.relay.detach(presenter)
        })
    }

    /** The WebView's DownloadListener. A URL of another origin is fetched without cookies. */
    fun start(url: String, userAgent: String, contentDisposition: String?, mimeType: String?) {
        val saver = saver
        when (url.toUri().scheme?.lowercase()) {
            "http", "https" -> {
                val origin = server
                val jar = jar
                saver.run(session) { saver.fetch(url, userAgent, contentDisposition, mimeType, origin, jar) }
            }
            "data" -> saver.run(session) {
                val decoded = withContext(Dispatchers.Default) { DownloadRules.decodeDataUrl(url) } ?: return@run SaveOutcome.Failed
                val (mime, bytes) = decoded
                saver.write(DownloadRules.sanitize(DownloadRules.contentDispositionName(contentDisposition), mime, extOf), mime) { it.write(bytes) }
            }
            else -> presenter(SaveOutcome.Failed)
        }
    }

    /**
     * `download.save`: `{url}` (same origin) or `{base64, filename, mimeType}`. [reply] answers in
     * the frame that asked, once and well within the bridge's 5 s: `ok: true` means accepted, and
     * the Snackbar then reports whether the file was saved.
     */
    fun save(origin: String, envelope: Envelope, reply: (JsonObject) -> Unit) {
        val saver = saver
        val url = envelope.string("url")
        val base64 = envelope.string("base64")
        val answer = { error: String? ->
            reply(
                buildJsonObject {
                    put("ok", error == null)
                    error?.let { put("error", it) }
                },
            )
        }
        when {
            url != null && base64 == null -> {
                if (!Origins.same(origin, url)) return answer("invalidUrl")
                answer(null)
                val userAgent = (activity as? PageHost)?.userAgent.orEmpty()
                val jar = jar
                saver.run(session) { saver.fetch(url, userAgent, null, null, origin, jar) }
            }
            base64 != null && url == null -> {
                val name = DownloadRules.sanitize(envelope.string("filename"), envelope.string("mimeType"), extOf)
                val mime = DownloadRules.effectiveMime(envelope.string("mimeType"), name, mimeOf)
                saver.run(session) {
                    val bytes = withContext(Dispatchers.Default) { DownloadRules.decodeInline(base64, MAX_INLINE_BYTES) }
                    answer(if (bytes == null) "invalidPayload" else null)
                    bytes?.let { saver.write(name, mime) { out -> out.write(it) } }
                }
            }
            else -> answer("invalidPayload")
        }
    }

    private fun open(saved: SaveOutcome.Saved) {
        val view = Intent(Intent.ACTION_VIEW).setDataAndType(saved.uri, saved.mime).addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
        try {
            activity.startActivity(view)
        } catch (e: ActivityNotFoundException) {
            // Nothing opens this type (a .paprikarecipes file): hand it to whatever accepts it.
            val send = Intent(Intent.ACTION_SEND).setType(saved.mime).putExtra(Intent.EXTRA_STREAM, saved.uri)
                .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
            runCatching { activity.startActivity(Intent.createChooser(send, saved.name)) }
        }
    }

    private fun snackbar(message: String, action: Int?, onAction: (() -> Unit)?) {
        val host = activity.findViewById<View>(R.id.tab_host) ?: return
        val bar = Snackbar.make(host, message, Snackbar.LENGTH_LONG).wrapLongText()
        activity.findViewById<View>(R.id.tab_bar)?.takeIf { it.isVisible }?.let { bar.anchorView = it }
        if (action != null && onAction != null) bar.setAction(action) { onAction() }
        bar.show()
    }

    private companion object {
        /** Inline payloads are exports of a few KB; this only stops a runaway page. */
        const val MAX_INLINE_BYTES = 20 * 1024 * 1024
    }
}
