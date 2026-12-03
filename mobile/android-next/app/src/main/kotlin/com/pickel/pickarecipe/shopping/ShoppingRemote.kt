package com.pickel.pickarecipe.shopping

import java.io.IOException
import kotlin.coroutines.resume
import kotlinx.coroutines.suspendCancellableCoroutine
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import okhttp3.Call
import okhttp3.Callback
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import okhttp3.HttpUrl.Companion.toHttpUrlOrNull
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import okhttp3.Response

const val SHOPPING_PATH = "/api/kitchen/shopping"
private const val ME_PATH = "/api/mobile/me"
private const val MAX_LIST_BYTES = 2L * 1024 * 1024
private val JSON_TYPE = "application/json; charset=utf-8".toMediaType()

sealed interface Remote<out T> {
    data class Ok<T>(val value: T) : Remote<T>

    /** The server answered [status] other than 200. */
    data class Rejected(val status: Int) : Remote<Nothing>

    /** No usable answer: offline, timeout, a changed session, or a body that isn't the contract's. */
    data object Failed : Remote<Nothing>
}

/** What the offline copy needs from the server, under the app's Bearer session. */
interface ShoppingRemote {
    /** `/api/mobile/me`'s `account_id`, Ok(null) from a server that doesn't send one. */
    suspend fun account(server: String): Remote<String?>

    /** `GET /api/kitchen/shopping`: the default list, as the web opens it first. */
    suspend fun list(server: String): Remote<ShoppingList>

    /** `PATCH /api/kitchen/shopping/items/<id>`, as the web's check-off; the server keeps the newer edit. */
    suspend fun setChecked(server: String, toggle: QueuedToggle): Remote<Unit>
}

/** [client] is AppGraph's authorized client: it attaches the bearer only for the selected server. */
class HttpShoppingRemote(private val client: () -> OkHttpClient, private val userAgent: String) : ShoppingRemote {
    override suspend fun account(server: String): Remote<String?> = get(server, ME_PATH, 64L * 1024) { text ->
        val body = runCatching { shoppingJson.parseToJsonElement(text) as? JsonObject }.getOrNull() ?: return@get null
        when (val id = body["account_id"]) {
            null, JsonNull -> Remote.Ok(null)
            is JsonPrimitive -> id.takeIf { it.isString && it.content.isNotEmpty() }?.let { Remote.Ok(it.content) }
            else -> null
        }
    }

    override suspend fun list(server: String): Remote<ShoppingList> =
        get(server, SHOPPING_PATH, MAX_LIST_BYTES) { text -> parseShoppingList(text)?.let { Remote.Ok(it) } }

    override suspend fun setChecked(server: String, toggle: QueuedToggle): Remote<Unit> {
        val url = "$server$SHOPPING_PATH/items/${toggle.id}".toHttpUrlOrNull() ?: return Remote.Failed
        val body = buildJsonObject {
            put("checked", toggle.checked)
            put("client_ts", toggle.clientTs)
        }.toString().toRequestBody(JSON_TYPE)
        val request = Request.Builder().url(url).header("User-Agent", userAgent).patch(body).build()
        return call(client(), request) { response -> if (response.code == 200) Remote.Ok(Unit) else Remote.Rejected(response.code) }
    }

    private suspend fun <T> get(server: String, path: String, limit: Long, parse: (String) -> Remote<T>?): Remote<T> {
        val url = "$server$path".toHttpUrlOrNull() ?: return Remote.Failed
        val request = Request.Builder().url(url).header("User-Agent", userAgent).header("Accept", "application/json").build()
        return call(client(), request) { response ->
            if (response.code != 200) return@call Remote.Rejected(response.code)
            val source = response.body.source()
            if (source.request(limit + 1)) return@call Remote.Failed
            parse(source.buffer.readUtf8()) ?: Remote.Failed
        }
    }
}

/** Runs [request] cancellably and closes the response; no answer at all is [Remote.Failed]. */
internal suspend fun <T> call(client: OkHttpClient, request: Request, read: (Response) -> Remote<T>): Remote<T> {
    val call = client.newCall(request)
    return suspendCancellableCoroutine { continuation ->
        continuation.invokeOnCancellation { call.cancel() }
        call.enqueue(
            object : Callback {
                override fun onFailure(call: Call, e: IOException) = continuation.resume(Remote.Failed)

                override fun onResponse(call: Call, response: Response) {
                    val result = try {
                        response.use(read)
                    } catch (e: IOException) {
                        Remote.Failed
                    }
                    continuation.resume(result)
                }
            },
        )
    }
}
