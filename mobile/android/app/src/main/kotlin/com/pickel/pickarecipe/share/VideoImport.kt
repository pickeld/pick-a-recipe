package com.pickel.pickarecipe.share

import com.pickel.pickarecipe.auth.ME_PATH
import com.pickel.pickarecipe.auth.SessionChangedException
import com.pickel.pickarecipe.diagnostics.AppLog
import java.io.IOException
import java.util.concurrent.CopyOnWriteArraySet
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
import kotlinx.serialization.json.longOrNull
import okhttp3.HttpUrl.Companion.toHttpUrlOrNull
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.Call
import okhttp3.ConnectionPool
import okhttp3.MultipartBody
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody
import okhttp3.Response
import okio.BufferedSink

/**
 * The server's default cap on an uploaded video (video_upload.MAX_BYTES, 95 MiB, under
 * Cloudflare's 100 MB request limit). Only used for a server too old to report its own
 * with `GET /api/jobs/upload`; each server sets its cap with UPLOAD_MAX_BYTES.
 */
internal const val MAX_VIDEO_BYTES = 99_614_720L

/** The most UPLOAD_MAX_BYTES can be (video_upload clamps it to 1 MiB..2 GiB): a larger answer is not believed. */
internal const val MAX_SERVER_VIDEO_BYTES = 2L * 1024 * 1024 * 1024

/** A server's caps on an uploaded video: [maxSeconds] null when it didn't say. */
internal data class UploadLimits(val maxBytes: Long, val maxSeconds: Long? = null)

/** What a server too old for `GET /api/jobs/upload` is taken to accept. */
internal val FALLBACK_LIMITS = UploadLimits(MAX_VIDEO_BYTES)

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
 * cheap `GET /api/jobs/upload` goes first: it refreshes a stale token and answers this server's
 * caps, and a file past `max_bytes` is refused before any byte of it is sent. A server too old
 * for it (404, or 405 from the POST-only route, which answers before the sign-in check) gets
 * `GET /api/mobile/me` instead and [MAX_VIDEO_BYTES]. The body is one-shot:
 * a 401 to the upload itself is never replayed. It ends as [ShareOutcome.Unreachable], whose
 * Retry sends it again with the same key, or [ShareOutcome.SignedOut] once the sign-in ended.
 * A file of unknown size is counted after the check, and the check runs again after a fresh
 * count, so the token it lets through is checked just before the body goes out.
 * The preflight refreshes only a token already stale, so one still valid may have anywhere up to
 * its 15 minutes left. A 401 after an upload longer than [TOKEN_OUTLIVED_MILLIS], the token's
 * whole lifetime, while the session lives means even a fresh token expired while a buffering
 * proxy held the body: the same link would fail the same way, so it ends as
 * [FileProblem.VideoUploadOutlivedToken]. A shorter one may have started on an old token, and
 * the 401 has refreshed it, so Retry can work. [clock] is in ms.
 *
 * Its own connection pool: the app's shared one may hold an idle connection opened on a network
 * that is no longer the default, or whose path died silently (a carrier NAT forgets idle flows).
 * The preflight GET written into such a socket waited out the 10 s read timeout, and OkHttp
 * never retries a request it has sent, so the share ended as Unreachable with nothing reaching
 * the server. A fresh connection costs one handshake per upload; [networkChanged] drops the idle
 * ones when the default network moves.
 */
class VideoImporter(
    client: OkHttpClient,
    private val files: SharedFiles,
    private val clock: () -> Long = { System.nanoTime() / 1_000_000 },
) {
    private val pool = ConnectionPool()

    private val client = client.newBuilder()
        .connectionPool(pool)
        .callTimeout(0, TimeUnit.MILLISECONDS)
        // One write waits only for the socket to take a 64 KiB chunk, seconds even on a slow
        // link: 45 s with none taken is a dead link, and the sheet offers Retry.
        .writeTimeout(WRITE_TIMEOUT_SECONDS, TimeUnit.SECONDS)
        .readTimeout(READ_TIMEOUT_SECONDS, TimeUnit.SECONDS)
        .build()

    /** For the check before an upload; derived, so it shares the refresh. */
    private val check = client.newBuilder().connectionPool(pool).callTimeout(30, TimeUnit.SECONDS).build()

    private val written = MutableStateFlow<Float?>(null)

    /** The calls in flight, so [dropConnection] can end them; and whether it was called during this upload. */
    private val calls = CopyOnWriteArraySet<Call>()

    @Volatile private var dropped = false

    /** The last counted length, by uri: a retry after busy or rate_limited needn't read the whole file again. */
    private var measured: Pair<String, Long>? = null
    val progress: StateFlow<Float?> = written.asStateFlow()

    /**
     * The network went away ([VideoUploadService] watches it): ends the call in flight, and any
     * this upload would still make, so it ends at once as [ShareOutcome.Unreachable], whose
     * Retry sends it again with the same key. Unlike cancelling the coroutine, the sheet stays.
     * Any thread.
     */
    fun dropConnection() {
        dropped = true
        calls.forEach(Call::cancel)
    }

    /** The default network moved: a connection opened on the old one is not reused. In-flight calls go on. Any thread. */
    fun networkChanged() = pool.evictAll()

    /**
     * The upload ended and [VideoUploadService] drops this importer: closes the idle connection
     * its own pool still holds, which would otherwise stay open until the 5-minute idle timeout.
     */
    fun release() = pool.evictAll()

    private suspend fun <T> execute(call: Call, read: (Response) -> T): T {
        calls += call
        try {
            if (dropped) call.cancel()
            return executeCancellable(call, read)
        } finally {
            calls -= call
        }
    }

    suspend fun upload(server: String, video: Shared.Video, key: String): ShareOutcome = withContext(Dispatchers.IO) {
        written.value = null
        dropped = false
        val endpoint = "${server.trimEnd('/')}/api/jobs/upload".toHttpUrlOrNull() ?: return@withContext ShareOutcome.Refused
        var limits = FALLBACK_LIMITS
        try {
            if (!isSupportedVideo(headOf(files, video.uri))) return@withContext ShareOutcome.Failed(FileProblem.VideoUnsupported)
            limits = when (val checked = preflight(server)) {
                is Checked.Stop -> return@withContext checked.outcome
                is Checked.Go -> checked.limits
            }
            val known = files.size(video.uri)?.takeIf { it > 0 }
            val size = known ?: measured?.takeIf { it.first == video.uri }?.second ?: run {
                val counted = measure(video.uri, limits.maxBytes)
                    ?: return@withContext ShareOutcome.Failed(FileProblem.VideoTooLarge, limits.maxBytes)
                measured = video.uri to counted
                // Counting a cloud-backed file can outlast the token the check let through: check again.
                limits = when (val checked = preflight(server)) {
                    is Checked.Stop -> return@withContext checked.outcome
                    is Checked.Go -> checked.limits
                }
                counted
            }
            if (size > limits.maxBytes) return@withContext ShareOutcome.Failed(FileProblem.VideoTooLarge, limits.maxBytes)
            val part = CappedStreamBody(files, video.uri, limits.maxBytes, VIDEO_TYPE, size, { done ->
                written.value = if (size > 0) done.toFloat() / size else 1f
            }, FileProblem.VideoTooLarge)
            val body = MultipartBody.Builder().setType(MultipartBody.FORM)
            utf8Prefix(video.title, MAX_VIDEO_TITLE_BYTES)?.let { body.addFormDataPart("title", it) }
            utf8Prefix(video.text, MAX_VIDEO_TEXT_BYTES)?.let { body.addFormDataPart("text", it) }
            // An empty name, not a made-up one: the server titles the job by the name, else "Uploaded video".
            body.addFormDataPart("video", uploadFileName(files.name(video.uri)) ?: "", part)
            val request = Request.Builder().url(endpoint)
                .header("Accept", "application/json")
                .header("Idempotency-Key", key)
                .post(OneShotBody(body.build()))
                .build()
            val sent = clock()
            val outcome = execute(client.newCall(request)) { response ->
                withLimits(videoOutcomeOf(response.code, response.header("Retry-After"), response.body.string()), limits)
            }
            val took = clock() - sent
            // The authenticator has refreshed or ended the session by now; only a check tells which.
            if (outcome != ShareOutcome.SignedOut) return@withContext outcome
            (preflight(server) as? Checked.Stop)?.outcome ?: if (took > TOKEN_OUTLIVED_MILLIS) {
                ShareOutcome.Failed(FileProblem.VideoUploadOutlivedToken)
            } else {
                ShareOutcome.Unreachable
            }
        } catch (e: FileProblemException) {
            withLimits(ShareOutcome.Failed(e.problem), limits)
        } catch (e: SessionChangedException) {
            ShareOutcome.SignedOut
        } catch (e: IOException) {
            // Without the message: it names the server.
            AppLog.w(TAG, "video upload unreachable: ${e.javaClass.simpleName}${if (dropped) ", the network was gone" else ""}")
            ShareOutcome.Unreachable
        }
    }

    private sealed interface Checked {
        data class Go(val limits: UploadLimits) : Checked

        data class Stop(val outcome: ShareOutcome) : Checked
    }

    /**
     * Refreshes a stale bearer on a tiny request before a large one, and learns the server's caps.
     * Only a refused sign-in or a failing server stops the upload here.
     */
    private suspend fun preflight(server: String): Checked {
        var limits: UploadLimits? = null
        for (path in listOf(LIMITS_PATH, ME_PATH)) {
            val url = "${server.trimEnd('/')}$path".toHttpUrlOrNull() ?: return Checked.Stop(ShareOutcome.Refused)
            val request = Request.Builder().url(url).header("Accept", "application/json").build()
            val code = execute(check.newCall(request)) { response ->
                if (path == LIMITS_PATH && response.code == 200) limits = uploadLimitsOf(response.body.string())
                response.code
            }
            when {
                code == 401 -> return Checked.Stop(ShareOutcome.SignedOut)
                code >= 500 -> return Checked.Stop(ShareOutcome.Unreachable)
                // An older server: GET /api/mobile/me refreshes the token instead, and its cap is the default.
                path == LIMITS_PATH && (code == 404 || code == 405) -> continue
                else -> return Checked.Go(limits ?: FALLBACK_LIMITS)
            }
        }
        return Checked.Go(FALLBACK_LIMITS)
    }

    /** The stream's length, read once in chunks; null past [cap]. Cancelling the upload stops it. */
    private suspend fun measure(uri: String, cap: Long): Long? {
        val buffer = ByteArray(64 * 1024)
        var total = 0L
        openOrProblem(files, uri).use { stream ->
            var read = 0
            while (read >= 0 && total <= cap) {
                coroutineContext.ensureActive()
                read = stream.read(buffer)
                if (read > 0) total += read
            }
        }
        return total.takeIf { it <= cap }
    }

    internal companion object {
        /** Past this, a 401 means the 15-minute access token (ACCESS_TTL_SECONDS) ran out mid-upload. */
        const val TOKEN_OUTLIVED_MILLIS = 15 * 60_000L // ui/mobile_auth.py ACCESS_TTL_SECONDS

        const val LIMITS_PATH = "/api/jobs/upload"

        const val TAG = "Share"

        const val WRITE_TIMEOUT_SECONDS = 45L

        /**
         * From the last byte to the answer. ui/app.py `upload_video` then runs ffprobe, which
         * video_upload._PROBE_TIMEOUT stops at 30 s, moves the file and queues the job
         * (milliseconds). A buffering proxy (Cloudflare holds up to 100 MB) passes the body on
         * only once it has all of it: about a minute for 95 MiB on a 15 Mbit/s tunnel. So 2
         * minutes, not the 5 that left a lost network showing "uploading" that long.
         */
        const val READ_TIMEOUT_SECONDS = 120L

        private val VIDEO_TYPE = "application/octet-stream".toMediaType()
    }
}

/**
 * The shared file's name as the server may show it, or null when it says nothing: the last path
 * segment, without control or format characters (bidi overrides, zero-width), whitespace runs as
 * one space, at most [MAX_FILE_NAME_CHARS] code points, as video_upload.display_file_name counts
 * them, so a character outside the BMP is never cut in half. A stem that is only "video" or digits (a provider's row id) names nothing.
 */
internal fun uploadFileName(raw: String?): String? {
    val segment = raw?.substringAfterLast('/')?.substringAfterLast('\\') ?: return null
    val clean = segment.filterNot {
        val type = Character.getType(it)
        type == Character.CONTROL.toInt() || type == Character.FORMAT.toInt()
    }.split(Regex("\\s+")).filter(String::isNotEmpty).joinToString(" ")
    val stem = clean.substringBeforeLast('.').trim()
    if (stem.isEmpty() || stem.equals("video", ignoreCase = true) || stem.all(Char::isDigit)) return null
    if (clean.codePointCount(0, clean.length) <= MAX_FILE_NAME_CHARS) return clean
    return clean.substring(0, clean.offsetByCodePoints(0, MAX_FILE_NAME_CHARS))
}

internal const val MAX_FILE_NAME_CHARS = 200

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
        // The video cap names `max_bytes`. Without it, a text or form field was too large: the video
        // already passed the local size check, so "must be under N MB" would be wrong.
        "too_large" -> positiveLong(body, "max_bytes")?.let { ShareOutcome.Failed(FileProblem.VideoTooLarge, it) }
            ?: ShareOutcome.Failed(FileProblem.Refused)
        "unsupported_type" -> ShareOutcome.Failed(FileProblem.VideoUnsupported)
        "unreadable" -> ShareOutcome.Failed(FileProblem.VideoUnreadable)
        "too_long" -> ShareOutcome.Failed(FileProblem.VideoTooLong)
        "too_many_uploads" -> ShareOutcome.Failed(FileProblem.TooManyUploads)
        "storage_full" -> ShareOutcome.Failed(FileProblem.ServerFull)
        "busy" -> ShareOutcome.Busy(wait ?: DEFAULT_BUSY_MILLIS, earlierTry = code == 409)
        "rate_limited" -> wait?.let { ShareOutcome.Busy(it) } ?: ShareOutcome.Unreachable
        // No bytes reached the server for 25 s: it freed the key, so Retry with the same key goes through.
        "stalled" -> ShareOutcome.Unreachable
        // The server's 30-minute receive deadline: retrying on the same link would only time out again.
        "timeout" -> ShareOutcome.Failed(FileProblem.VideoUploadTooSlow)
        "bad_request", "forbidden" -> ShareOutcome.Failed(FileProblem.Refused)
        else -> when (code) {
            // Not the server's own cap: a proxy in front of it (Cloudflare stops at 100 MB) refused the size.
            413 -> ShareOutcome.Failed(FileProblem.ProxyTooLarge)
            415 -> ShareOutcome.Failed(FileProblem.VideoUnsupported)
            422 -> ShareOutcome.Failed(FileProblem.VideoUnreadable)
            409 -> ShareOutcome.Busy(wait ?: DEFAULT_BUSY_MILLIS, earlierTry = true)
            429, 503 -> wait?.let { ShareOutcome.Busy(it) } ?: ShareOutcome.Unreachable
            408 -> ShareOutcome.Failed(FileProblem.VideoUploadTooSlow)
            else -> if (code >= 500) ShareOutcome.Unreachable else ShareOutcome.Failed(FileProblem.Refused)
        }
    }
}

/** [outcome] with the server's cap filled in where its text names one and the answer didn't say. */
internal fun withLimits(outcome: ShareOutcome, limits: UploadLimits): ShareOutcome = when {
    outcome !is ShareOutcome.Failed || outcome.limit != null -> outcome
    outcome.problem == FileProblem.VideoTooLarge -> outcome.copy(limit = limits.maxBytes)
    outcome.problem == FileProblem.VideoTooLong -> outcome.copy(limit = limits.maxSeconds)
    else -> outcome
}

/** `GET /api/jobs/upload`'s `{max_bytes, max_seconds}`; null without a believable `max_bytes`. */
internal fun uploadLimitsOf(body: String): UploadLimits? {
    val bytes = positiveLong(body, "max_bytes")?.takeIf { it <= MAX_SERVER_VIDEO_BYTES } ?: return null
    return UploadLimits(bytes, positiveLong(body, "max_seconds"))
}

/** The whole positive number at [key] of a JSON object body, or null. */
internal fun positiveLong(body: String, key: String): Long? = try {
    val value = (json.parseToJsonElement(body) as? JsonObject)?.get(key) as? JsonPrimitive
    value?.takeIf { !it.isString }?.longOrNull?.takeIf { it > 0 }
} catch (e: IllegalArgumentException) {
    null
}

/** The `code` of an `{error, code}` body, or null. */
internal fun errorCodeOf(body: String): String? = try {
    val code = (json.parseToJsonElement(body) as? JsonObject)?.get("code") as? JsonPrimitive
    code?.takeIf { it.isString }?.contentOrNull
} catch (e: IllegalArgumentException) {
    null
}
