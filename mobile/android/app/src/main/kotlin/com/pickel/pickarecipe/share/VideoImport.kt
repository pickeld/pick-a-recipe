package com.pickel.pickarecipe.share

import com.pickel.pickarecipe.auth.ME_PATH
import com.pickel.pickarecipe.auth.SessionChangedException
import java.io.IOException
import java.util.concurrent.TimeUnit
import kotlin.coroutines.coroutineContext
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ensureActive
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.withContext
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.contentOrNull
import okhttp3.HttpUrl.Companion.toHttpUrlOrNull
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.MultipartBody
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody
import okio.BufferedSink

/**
 * The server's default cap on an uploaded video (video_upload.MAX_BYTES, 95 MiB, under
 * Cloudflare's 100 MB request limit). A server set higher with UPLOAD_MAX_BYTES still gets at
 * most this from the app; a lower one answers 413 `too_large`.
 */
internal const val MAX_VIDEO_BYTES = 99_614_720L

/** The server's caps on the text fields, in UTF-8 bytes (video_upload.FIELD_MAX). */
internal const val MAX_VIDEO_TITLE_BYTES = 1024
internal const val MAX_VIDEO_TEXT_BYTES = 16 * 1024

private val json = Json { ignoreUnknownKeys = true }

/** The containers video_upload.sniff accepts: an ISO-BMFF `ftyp` box that is not a still image, or an EBML header. */
internal fun isSupportedVideo(head: ByteArray): Boolean {
    if (head.size >= 4 && head[0] == 0x1A.toByte() && head[1] == 0x45.toByte() && head[2] == 0xDF.toByte() && head[3] == 0xA3.toByte()) {
        return true
    }
    if (head.size < 12 || String(head, 4, 4, Charsets.ISO_8859_1) != "ftyp") return false
    return String(head, 8, 4, Charsets.ISO_8859_1) !in IMAGE_BRANDS
}

/** ISO-BMFF major brands that are still images (HEIF, AVIF), as the server lists them. */
private val IMAGE_BRANDS = setOf("avif", "avis", "heic", "heix", "heim", "heis", "hevc", "hevx", "mif1", "msf1", "jpeg", "jpgs", "avci", "crx ")

/** At most [max] UTF-8 bytes of [text], cut at a character boundary; null when nothing is left. */
internal fun utf8Prefix(text: String?, max: Int): String? {
    text ?: return null
    if (text.toByteArray(Charsets.UTF_8).size <= max) return text.ifEmpty { null }
    var bytes = 0
    var end = 0
    while (end < text.length) {
        val next = if (Character.isHighSurrogate(text[end]) && end + 1 < text.length) end + 2 else end + 1
        val size = text.substring(end, next).toByteArray(Charsets.UTF_8).size
        if (bytes + size > max) break
        bytes += size
        end = next
    }
    return text.substring(0, end).ifEmpty { null }
}

/**
 * Uploads one shared video to `POST <server>/api/jobs/upload`, which queues an import job
 * like `POST /api/jobs` and answers its `job_id`. [client] is the app's authorized client.
 *
 * The server needs a Content-Length, so the body has a fixed one: the provider's size, or,
 * when the provider gives none, the size counted by one read of the stream first (a local
 * read, much faster than the upload; refusing would turn away every app that hides the size).
 * The part is streamed in 64 KiB chunks and cut off past the cap or when the file no longer
 * matches that size. No call timeout: a 95 MB upload on a slow link takes long, so only a
 * stalled write or a silent server ends it. [key] is the share's `Idempotency-Key`, so a
 * retry after a lost answer gets the first job back. [progress] is the share of the file
 * written, null before the body starts.
 *
 * The bearer is only refreshed on a 401, and OkHttp would then send the whole body again. So a
 * cheap `GET /api/mobile/me` goes first and refreshes a stale token, and the body is one-shot:
 * a 401 to the upload itself is never replayed. It ends as [ShareOutcome.Unreachable], whose
 * Retry sends it again with the same key, or [ShareOutcome.SignedOut] once the sign-in ended.
 * The preflight refreshes only a token already stale, so one still valid may have anywhere up to
 * its 15 minutes left. A 401 after an upload longer than [TOKEN_OUTLIVED_MILLIS], the token's
 * whole lifetime, while the session lives means even a fresh token expired while a buffering
 * proxy held the body: the same link would fail the same way, so it ends as
 * [FileProblem.VideoUploadOutlivedToken]. A shorter one may have started on an old token, and
 * the 401 has refreshed it, so Retry can work. [clock] is in ms.
 */
class VideoImporter(
    client: OkHttpClient,
    private val files: SharedFiles,
    private val clock: () -> Long = { System.nanoTime() / 1_000_000 },
) {
    private val client = client.newBuilder()
        .callTimeout(0, TimeUnit.MILLISECONDS)
        .writeTimeout(2, TimeUnit.MINUTES)
        // The server probes the file and queues the job once the body is in.
        .readTimeout(5, TimeUnit.MINUTES)
        .build()

    /** For the check before an upload; derived, so it shares the refresh. */
    private val check = client.newBuilder().callTimeout(30, TimeUnit.SECONDS).build()

    private val written = MutableStateFlow<Float?>(null)

    /** The last counted length, by uri: a retry after busy or rate_limited needn't read the whole file again. */
    private var measured: Pair<String, Long>? = null
    val progress: StateFlow<Float?> = written.asStateFlow()

    suspend fun upload(server: String, video: Shared.Video, key: String): ShareOutcome = withContext(Dispatchers.IO) {
        written.value = null
        val endpoint = "${server.trimEnd('/')}/api/jobs/upload".toHttpUrlOrNull() ?: return@withContext ShareOutcome.Refused
        try {
            val known = files.size(video.uri)?.takeIf { it > 0 }
            if (known != null && known > MAX_VIDEO_BYTES) return@withContext ShareOutcome.Failed(FileProblem.VideoTooLarge)
            if (!isSupportedVideo(headOf(files, video.uri))) return@withContext ShareOutcome.Failed(FileProblem.VideoUnsupported)
            val size = known ?: measuredOf(video.uri) ?: return@withContext ShareOutcome.Failed(FileProblem.VideoTooLarge)
            val part = CappedStreamBody(files, video.uri, MAX_VIDEO_BYTES, VIDEO_TYPE, size, { done ->
                written.value = if (size > 0) done.toFloat() / size else 1f
            }, FileProblem.VideoTooLarge)
            val body = MultipartBody.Builder().setType(MultipartBody.FORM)
            utf8Prefix(video.title, MAX_VIDEO_TITLE_BYTES)?.let { body.addFormDataPart("title", it) }
            utf8Prefix(video.text, MAX_VIDEO_TEXT_BYTES)?.let { body.addFormDataPart("text", it) }
            body.addFormDataPart("video", "video", part)
            preflight(server)?.let { return@withContext it }
            val request = Request.Builder().url(endpoint)
                .header("Accept", "application/json")
                .header("Idempotency-Key", key)
                .post(OneShotBody(body.build()))
                .build()
            val sent = clock()
            val outcome = executeCancellable(client.newCall(request)) { response ->
                videoOutcomeOf(response.code, response.header("Retry-After"), response.body.string())
            }
            val took = clock() - sent
            // The authenticator has refreshed or ended the session by now; only a check tells which.
            if (outcome != ShareOutcome.SignedOut) return@withContext outcome
            preflight(server) ?: if (took > TOKEN_OUTLIVED_MILLIS) {
                ShareOutcome.Failed(FileProblem.VideoUploadOutlivedToken)
            } else {
                ShareOutcome.Unreachable
            }
        } catch (e: FileProblemException) {
            ShareOutcome.Failed(e.problem)
        } catch (e: SessionChangedException) {
            ShareOutcome.SignedOut
        } catch (e: IOException) {
            ShareOutcome.Unreachable
        }
    }

    /**
     * Refreshes a stale bearer on a tiny request before a large one. Null when the upload may go:
     * only a refused sign-in or a failing server stops it here.
     */
    private suspend fun preflight(server: String): ShareOutcome? {
        val url = "${server.trimEnd('/')}$ME_PATH".toHttpUrlOrNull() ?: return ShareOutcome.Refused
        val request = Request.Builder().url(url).header("Accept", "application/json").build()
        return executeCancellable(check.newCall(request)) { response ->
            when {
                response.code == 401 -> ShareOutcome.SignedOut
                response.code >= 500 -> ShareOutcome.Unreachable
                else -> null
            }
        }
    }

    private suspend fun measuredOf(uri: String): Long? {
        measured?.takeIf { it.first == uri }?.let { return it.second }
        return measure(uri)?.also { measured = uri to it }
    }

    /** The stream's length, read once in chunks; null past the cap. Cancelling the upload stops it. */
    private suspend fun measure(uri: String): Long? {
        val buffer = ByteArray(64 * 1024)
        var total = 0L
        openOrProblem(files, uri).use { stream ->
            var read = 0
            while (read >= 0 && total <= MAX_VIDEO_BYTES) {
                coroutineContext.ensureActive()
                read = stream.read(buffer)
                if (read > 0) total += read
            }
        }
        return total.takeIf { it <= MAX_VIDEO_BYTES }
    }

    internal companion object {
        /** Past this, a 401 means the 15-minute access token (ACCESS_TTL_SECONDS) ran out mid-upload. */
        const val TOKEN_OUTLIVED_MILLIS = 15 * 60_000L // ui/mobile_auth.py ACCESS_TTL_SECONDS

        private val VIDEO_TYPE = "application/octet-stream".toMediaType()
    }
}

/** [body], sent at most once: OkHttp never replays a one-shot body after a 401 or on a retry. */
internal class OneShotBody(private val body: RequestBody) : RequestBody() {
    override fun contentType() = body.contentType()

    override fun contentLength() = body.contentLength()

    override fun isOneShot() = true

    override fun writeTo(sink: BufferedSink) = body.writeTo(sink)
}

/**
 * What `POST /api/jobs/upload` answered, read by its stable `code` first and its status when
 * the body has none (a proxy's page, an older server). The server's message is English, so
 * it is never shown.
 */
internal fun videoOutcomeOf(code: Int, retryAfter: String?, body: String): ShareOutcome {
    val wait = retryAfterMillis(retryAfter)
    if (code == 200 || code == 201) return jobIdOf(body)?.let { ShareOutcome.Started(it) } ?: ShareOutcome.Failed(FileProblem.Refused)
    if (code == 401) return ShareOutcome.SignedOut
    return when (errorCodeOf(body)) {
        "too_large" -> ShareOutcome.Failed(FileProblem.VideoTooLarge)
        "unsupported_type" -> ShareOutcome.Failed(FileProblem.VideoUnsupported)
        "unreadable" -> ShareOutcome.Failed(FileProblem.VideoUnreadable)
        "too_long" -> ShareOutcome.Failed(FileProblem.VideoTooLong)
        "too_many_uploads" -> ShareOutcome.Failed(FileProblem.TooManyUploads)
        "storage_full" -> ShareOutcome.Failed(FileProblem.ServerFull)
        "busy" -> ShareOutcome.Busy(wait ?: DEFAULT_BUSY_MILLIS)
        "rate_limited" -> wait?.let { ShareOutcome.Busy(it) } ?: ShareOutcome.Unreachable
        // The server's 30-minute receive deadline: retrying on the same link would only time out again.
        "timeout" -> ShareOutcome.Failed(FileProblem.VideoUploadTooSlow)
        "bad_request", "forbidden" -> ShareOutcome.Failed(FileProblem.Refused)
        else -> when (code) {
            // Not the server's own cap: a proxy in front of it (Cloudflare stops at 100 MB) refused the size.
            413 -> ShareOutcome.Failed(FileProblem.ProxyTooLarge)
            415 -> ShareOutcome.Failed(FileProblem.VideoUnsupported)
            422 -> ShareOutcome.Failed(FileProblem.VideoUnreadable)
            409 -> ShareOutcome.Busy(wait ?: DEFAULT_BUSY_MILLIS)
            429, 503 -> wait?.let { ShareOutcome.Busy(it) } ?: ShareOutcome.Unreachable
            408 -> ShareOutcome.Failed(FileProblem.VideoUploadTooSlow)
            else -> if (code >= 500) ShareOutcome.Unreachable else ShareOutcome.Failed(FileProblem.Refused)
        }
    }
}

/** The `code` of an `{error, code}` body, or null. */
internal fun errorCodeOf(body: String): String? = try {
    val code = (json.parseToJsonElement(body) as? JsonObject)?.get("code") as? JsonPrimitive
    code?.takeIf { it.isString }?.contentOrNull
} catch (e: IllegalArgumentException) {
    null
}
