package com.pickel.pickarecipe.share

import android.content.ContentResolver
import android.provider.OpenableColumns
import androidx.core.net.toUri
import com.pickel.pickarecipe.auth.SessionChangedException
import java.io.FileNotFoundException
import java.io.IOException
import java.io.InputStream
import java.net.ProtocolException
import java.util.concurrent.TimeUnit
import kotlinx.coroutines.CoroutineStart
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.awaitCancellation
import kotlinx.coroutines.coroutineScope
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.contentOrNull
import okhttp3.Call
import okhttp3.HttpUrl.Companion.toHttpUrlOrNull
import okhttp3.MediaType
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.MultipartBody
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody
import okhttp3.Response
import okio.BufferedSink
import okio.source

private val json = Json { ignoreUnknownKeys = true }

/** Why a shared file was not imported, for the sheet to say in the user's language. */
enum class FileProblem {
    /** Past the server's cap: 15 MB a photo, 200 MB a PDF. */
    TooLarge,

    /** 422: the server read it but found no recipe (a scanned PDF, say). */
    NothingFound,

    /** Not a photo or PDF the server reads, by type or by its first bytes. */
    Unsupported,

    /** The sharing app's file can no longer be read: its grant ended or the file went away. */
    Unreadable,

    /** The server answered and will not import it. */
    Refused,

    /** A video past the server's default cap (95 MiB). */
    VideoTooLarge,

    /** A video longer than the server's 20 minutes. */
    VideoTooLong,

    /** Not an MP4, MOV, 3GP, WebM or MKV video, by type or by its first bytes. */
    VideoUnsupported,

    /** 422 unreadable: the server found no video stream or no duration in it. */
    VideoUnreadable,

    /** 429 too_many_uploads: three uploaded videos of this user are still queued or running. */
    TooManyUploads,

    /** 503 storage_full: the server has no room for another full-size upload. */
    ServerFull,

    /** 408 timeout: the body took longer than the server's 30 minutes to arrive; the same link would time out again. */
    VideoUploadTooSlow,

    /** A 401 after an upload that outlived the access token (a proxy held the body): a faster link is needed. */
    VideoUploadOutlivedToken,

    /** Android stopped the upload's foreground service: Android 15's daily dataSync time ran out, or it refused the start. */
    VideoUploadStopped,

    /** 413 without the server's code: a proxy in front of it refused a body this large. */
    ProxyTooLarge,
}

/** The shared files, as the share grant lets this activity read them. */
interface SharedFiles {
    /** The provider's size, or null when it doesn't say. Only a hint: the upload counts the bytes. */
    fun size(uri: String): Long?

    /** Throws [FileNotFoundException] or [SecurityException] when [uri] can't be read. */
    fun open(uri: String): InputStream

    /** The provider's display name, or null when it doesn't say. */
    fun name(uri: String): String? = null
}

class ResolverFiles(private val resolver: ContentResolver) : SharedFiles {
    override fun size(uri: String): Long? = try {
        resolver.query(uri.toUri(), arrayOf(OpenableColumns.SIZE), null, null, null)?.use { c ->
            // Some providers say 0 when they don't know: unknown, so the stream gets counted.
            if (c.moveToFirst() && !c.isNull(0)) c.getLong(0).takeIf { it > 0 } else null
        }
    } catch (e: RuntimeException) {
        null
    }

    override fun open(uri: String): InputStream =
        resolver.openInputStream(uri.toUri()) ?: throw FileNotFoundException("no stream")

    override fun name(uri: String): String? = try {
        resolver.query(uri.toUri(), arrayOf(OpenableColumns.DISPLAY_NAME), null, null, null)?.use { c ->
            if (c.moveToFirst() && !c.isNull(0)) c.getString(0) else null
        }
    } catch (e: RuntimeException) {
        null
    }
}

/** Thrown while a part is written. A [ProtocolException], so OkHttp never retries the upload on another route. */
internal class FileProblemException(val problem: FileProblem) : ProtocolException(problem.name)

/**
 * A shared file as a request part: opened anew for every write (the 401 refresh resends it),
 * streamed in small chunks, and cut off past [cap] bytes whatever the provider said its size was,
 * with [tooLarge] as the reason. A file longer than its declared [length] is [FileProblem.Unreadable] first.
 */
internal class CappedStreamBody(
    private val files: SharedFiles,
    private val uri: String,
    private val cap: Long,
    private val type: MediaType,
    private val length: Long?,
    private val onWritten: ((Long) -> Unit)? = null,
    private val tooLarge: FileProblem = FileProblem.TooLarge,
) : RequestBody() {
    override fun contentType() = type

    override fun contentLength() = length ?: -1L

    override fun writeTo(sink: BufferedSink) {
        val stream = openOrProblem(files, uri)
        stream.source().use { source ->
            var total = 0L
            onWritten?.invoke(0)
            while (true) {
                val read = source.read(sink.buffer, CHUNK)
                if (read == -1L) break
                total += read
                // Longer than the provider said: the file changed under the share.
                if (length != null && total > length) throw FileProblemException(FileProblem.Unreadable)
                if (total > cap) throw FileProblemException(tooLarge)
                sink.emitCompleteSegments()
                onWritten?.invoke(total)
            }
            // Shorter than the provider said: the declared Content-Length would never be met.
            if (length != null && total < length) throw FileProblemException(FileProblem.Unreadable)
        }
    }

    private companion object {
        const val CHUNK = 64L * 1024
    }
}

internal fun openOrProblem(files: SharedFiles, uri: String): InputStream = try {
    files.open(uri)
} catch (e: FileNotFoundException) {
    throw FileProblemException(FileProblem.Unreadable)
} catch (e: SecurityException) {
    throw FileProblemException(FileProblem.Unreadable)
} catch (e: IllegalArgumentException) {
    throw FileProblemException(FileProblem.Unreadable)
}

/** The image kinds images.sniff accepts, by their first bytes. */
internal fun isSupportedImage(head: ByteArray): Boolean {
    fun starts(vararg magic: Int) = head.size >= magic.size && magic.indices.all { head[it] == magic[it].toByte() }
    return starts(0xFF, 0xD8, 0xFF) || starts(0x89, 0x50, 0x4E, 0x47, 0x0D, 0x0A, 0x1A, 0x0A) ||
        starts(0x47, 0x49, 0x46, 0x38) ||
        starts(0x52, 0x49, 0x46, 0x46) && head.size >= 12 && String(head, 8, 4, Charsets.US_ASCII) == "WEBP"
}

internal fun isPdf(head: ByteArray): Boolean = head.size >= 4 && String(head, 0, 4, Charsets.US_ASCII) == "%PDF"

/** Up to [count] first bytes of [uri]. */
internal fun headOf(files: SharedFiles, uri: String, count: Int = 12): ByteArray = openOrProblem(files, uri).use { stream ->
    val out = ByteArray(count)
    var filled = 0
    while (filled < count) {
        val read = stream.read(out, filled, count - filled)
        if (read < 0) break
        filled += read
    }
    out.copyOf(filled)
}

/**
 * Uploads shared photos to `POST <server>/api/kitchen/import/photos` or one PDF to
 * `POST <server>/api/kitchen/import/file`. Both answer a staged batch whose `token`
 * `/import/<token>/options` reviews. [client] is the app's authorized client; the server
 * reads the recipe before it answers, so this one waits longer.
 *
 * Before anything is sent, each file's provider size and first bytes are checked against
 * what the server takes. The endpoints have no `Idempotency-Key`: a retry stages the batch
 * again, which commits nothing.
 */
class FileImporter(client: OkHttpClient, private val files: SharedFiles) {
    private val client = client.newBuilder()
        .readTimeout(3, TimeUnit.MINUTES)
        .callTimeout(10, TimeUnit.MINUTES)
        .build()

    suspend fun upload(server: String, shared: Shared): ShareOutcome = withContext(Dispatchers.IO) {
        val (field, cap, parts) = when (shared) {
            is Shared.Photos -> Upload("photos", MAX_PHOTO_BYTES, shared.uris)
            is Shared.Pdf -> Upload("file", MAX_PDF_BYTES, listOf(shared.uri))
            else -> return@withContext ShareOutcome.Failed(FileProblem.Unsupported)
        }
        val endpoint = "${server.trimEnd('/')}/api/kitchen/import/$field".toHttpUrlOrNull()
            ?: return@withContext ShareOutcome.Refused
        try {
            val body = MultipartBody.Builder().setType(MultipartBody.FORM)
            parts.forEachIndexed { i, uri ->
                val size = files.size(uri)
                if (size != null && size > cap) return@withContext ShareOutcome.Failed(FileProblem.TooLarge)
                val head = headOf(files, uri)
                val ok = if (shared is Shared.Pdf) isPdf(head) else isSupportedImage(head)
                if (!ok) return@withContext ShareOutcome.Failed(FileProblem.Unsupported)
                val type = if (shared is Shared.Pdf) "application/pdf" else "application/octet-stream"
                val name = if (shared is Shared.Pdf) "shared.pdf" else "photo${i + 1}"
                body.addFormDataPart(field, name, CappedStreamBody(files, uri, cap, type.toMediaType(), size))
            }
            val request = Request.Builder().url(endpoint).header("Accept", "application/json").post(body.build()).build()
            executeCancellable(client.newCall(request)) { response ->
                fileOutcomeOf(response.code, response.header("Retry-After"), response.body.string())
            }
        } catch (e: FileProblemException) {
            ShareOutcome.Failed(e.problem)
        } catch (e: SessionChangedException) {
            ShareOutcome.SignedOut
        } catch (e: IOException) {
            ShareOutcome.Unreachable
        }
    }

    private data class Upload(val field: String, val cap: Long, val uris: List<String>)
}

/**
 * Runs [call] on this thread and reads its answer with [read]. Closing the sheet cancels the call
 * at once: a watcher on another IO thread, since execute() blocks this one until the server
 * answers and never sees the cancel.
 */
internal suspend fun <T> executeCancellable(call: Call, read: (Response) -> T): T = coroutineScope {
    val watcher = launch(start = CoroutineStart.UNDISPATCHED) {
        try {
            awaitCancellation()
        } finally {
            call.cancel()
        }
    }
    try {
        call.execute().use(read)
    } finally {
        watcher.cancel()
    }
}

/** What a file import's answer means. The server's error text is English, so only its status is used. */
internal fun fileOutcomeOf(code: Int, retryAfter: String?, body: String): ShareOutcome = when (code) {
    200, 201 -> stagedTokenOf(body)?.let { ShareOutcome.Staged(it) } ?: ShareOutcome.Failed(FileProblem.Refused)
    401 -> ShareOutcome.SignedOut
    413 -> ShareOutcome.Failed(FileProblem.TooLarge)
    422 -> ShareOutcome.Failed(FileProblem.NothingFound)
    400, 415 -> ShareOutcome.Failed(FileProblem.Unsupported)
    429, 503 -> retryAfterMillis(retryAfter)?.let { ShareOutcome.Busy(it) } ?: ShareOutcome.Unreachable
    408 -> ShareOutcome.Unreachable
    else -> if (code >= 500) ShareOutcome.Unreachable else ShareOutcome.Failed(FileProblem.Refused)
}

/** The staged batch's token: what `/import/<token>/options` loads. Only `[A-Za-z0-9_-]`, as token_urlsafe makes it. */
internal fun stagedTokenOf(body: String): String? = try {
    val token = (json.parseToJsonElement(body) as? JsonObject)?.get("token") as? JsonPrimitive
    token?.takeIf { it.isString }?.contentOrNull?.takeIf { TOKEN.matches(it) }
} catch (e: IllegalArgumentException) {
    null
}

private val TOKEN = Regex("[A-Za-z0-9_-]{1,128}")
