package com.pickel.pickarecipe.share

import com.pickel.pickarecipe.auth.SessionChangedException
import java.io.IOException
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

    /** No session for the selected server, or the server ended it: the app has to sign in. */
    data object SignedOut : ShareOutcome

    /** No answer, or a busy or failing server: worth another try. */
    data object Unreachable : ShareOutcome

    /** The server answered and will not import this link. Trying again won't help. */
    data object Refused : ShareOutcome
}

/**
 * Starts an import with `POST <server>/api/jobs`. [client] is the app's
 * authorized client: it attaches the bearer for the selected server and
 * refreshes it once on a 401, so a 401 that still comes back means signed out.
 */
class ShareImporter(private val client: OkHttpClient) {
    suspend fun start(server: String, url: String): ShareOutcome = withContext(Dispatchers.IO) {
        val endpoint = "${server.trimEnd('/')}/api/jobs".toHttpUrlOrNull() ?: return@withContext ShareOutcome.Refused
        val body = buildJsonObject { put("url", url) }.toString().toRequestBody(JSON_TYPE)
        val request = Request.Builder().url(endpoint).header("Accept", "application/json").post(body).build()
        try {
            client.newCall(request).execute().use { response ->
                when (val code = response.code) {
                    200, 201 -> jobIdOf(response.body.string())?.let { ShareOutcome.Started(it) } ?: ShareOutcome.Refused
                    401 -> ShareOutcome.SignedOut
                    408, 429 -> ShareOutcome.Unreachable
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

internal fun jobIdOf(body: String): String? = try {
    val id = (json.parseToJsonElement(body) as? JsonObject)?.get("job_id") as? JsonPrimitive
    id?.takeIf { it.isString }?.contentOrNull?.takeIf { it.isNotBlank() }
} catch (e: IllegalArgumentException) {
    null
}
