package com.pickel.pickarecipe.share

import com.pickel.pickarecipe.auth.SessionChangedException
import java.io.IOException
import java.util.UUID
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.put
import okhttp3.HttpUrl.Companion.toHttpUrlOrNull
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody

private val JSON_TYPE = "application/json; charset=utf-8".toMediaType()
private val json = Json { ignoreUnknownKeys = true }

/** How a shared link's import went. */
sealed interface ShareOutcome {
    /** The server queued job [jobId]. */
    data class Started(val jobId: String) : ShareOutcome

    /** Shared files were read into staged batch [token], which `/import/<token>/options` reviews. */
    data class Staged(val token: String) : ShareOutcome

    /**
     * A shared file the server, or the check before sending it, won't import. Trying again won't
     * help. [limit] is the server's cap the text names: bytes for [FileProblem.VideoTooLarge],
     * seconds for [FileProblem.VideoTooLong]; null when unknown.
     */
    data class Failed(val problem: FileProblem, val limit: Long? = null) : ShareOutcome

    /** No session for the selected server, or the server ended it: the app has to sign in. */
    data object SignedOut : ShareOutcome

    /** No answer, or a failing server: worth another try. */
    data object Unreachable : ShareOutcome

    /**
     * PAR-068: the server asked to wait [retryAfterMillis] before trying again: 409 while the
     * first request with this key still runs, 429 past the per-user rate, 503 when it is full.
     * [earlierTry]: a video's 409, so this share's own earlier upload (one a lost network cut
     * off) still holds the key. The server already waited 30 s for it before answering.
     */
    data class Busy(val retryAfterMillis: Long, val earlierTry: Boolean = false) : ShareOutcome

    /** The server answered and will not import this link. Trying again won't help. */
    data object Refused : ShareOutcome
}

/**
 * Starts an import with `POST <server>/api/jobs`. [client] is the app's
 * authorized client: it attaches the bearer for the selected server and
 * refreshes it once on a 401, so a 401 that still comes back means signed out.
 *
 * [key] is the share's `Idempotency-Key`: the same on every try of one share, so a
 * retry after a lost answer gets the first job back instead of queueing a second.
 */
class ShareImporter(private val client: OkHttpClient) {
    suspend fun start(server: String, url: String, key: String): ShareOutcome = withContext(Dispatchers.IO) {
        val endpoint = "${server.trimEnd('/')}/api/jobs".toHttpUrlOrNull() ?: return@withContext ShareOutcome.Refused
        val body = buildJsonObject { put("url", url) }.toString().toRequestBody(JSON_TYPE)
        val request = Request.Builder().url(endpoint)
            .header("Accept", "application/json")
            .header("Idempotency-Key", key)
            .post(body)
            .build()
        try {
            client.newCall(request).execute().use { response ->
                val wait = retryAfterMillis(response.header("Retry-After"))
                when (val code = response.code) {
                    200, 201 -> jobIdOf(response.body.string())?.let { ShareOutcome.Started(it) } ?: ShareOutcome.Refused
                    401 -> ShareOutcome.SignedOut
                    // Only a duplicate key still running answers 409 here: wait for it, then get its answer.
                    409 -> ShareOutcome.Busy(wait ?: DEFAULT_BUSY_MILLIS)
                    429, 503 -> wait?.let { ShareOutcome.Busy(it) } ?: ShareOutcome.Unreachable
                    408 -> ShareOutcome.Unreachable
                    else -> if (code >= 500) ShareOutcome.Unreachable else ShareOutcome.Refused
                }
            }
        } catch (e: SessionChangedException) {
            // Signed out or switched servers while the request was out.
            ShareOutcome.SignedOut
        } catch (e: IOException) {
            ShareOutcome.Unreachable
        }
    }
}

/** What the server's 409 sends: the first request usually finishes within it. */
internal const val DEFAULT_BUSY_MILLIS = 5_000L

/** A longer wait than this is read as this: the user can still close the sheet. */
internal const val MAX_RETRY_AFTER_MILLIS = 10 * 60_000L

/** `Retry-After` in delay-seconds, the only form `POST /api/jobs` sends; null when absent or unreadable. */
internal fun retryAfterMillis(header: String?): Long? =
    header?.trim()?.toLongOrNull()?.takeIf { it >= 0 }?.let { minOf(it, MAX_RETRY_AFTER_MILLIS / 1000) * 1000 }

/** A fresh `Idempotency-Key`: 36 characters of `[0-9a-f-]`, inside the server's 8–128 of `[A-Za-z0-9_-]`. */
fun newIdempotencyKey(): String = UUID.randomUUID().toString()

internal fun jobIdOf(body: String): String? = try {
    val id = (json.parseToJsonElement(body) as? JsonObject)?.get("job_id") as? JsonPrimitive
    id?.takeIf { it.isString }?.contentOrNull?.takeIf { it.isNotBlank() }
} catch (e: IllegalArgumentException) {
    null
}
