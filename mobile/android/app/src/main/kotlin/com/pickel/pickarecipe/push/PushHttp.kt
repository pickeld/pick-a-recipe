package com.pickel.pickarecipe.push

import com.pickel.pickarecipe.shopping.Remote
import com.pickel.pickarecipe.shopping.call
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import kotlinx.serialization.json.putJsonObject
import okhttp3.HttpUrl.Companion.toHttpUrlOrNull
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import okhttp3.Response

private val JSON_TYPE = "application/json; charset=utf-8".toMediaType()
private val json = Json { ignoreUnknownKeys = true }
private const val MAX_BODY = 64L * 1024
private val ERROR_CODE = Regex("[a-z][a-z0-9_]{0,63}")

/**
 * [authorized] is AppGraph's client, which attaches the bearer only for the selected server;
 * [plain] carries no credentials and is the only one that talks to the handshake and the relay.
 * Every failure throws [PushFailure]: [PushFailure.NETWORK] without an answer, the server's own
 * error code for a refusal it explains, and [PushFailure.FAILED] for anything else.
 */
class HttpPushApi(
    private val authorized: () -> OkHttpClient,
    private val plain: OkHttpClient,
    private val userAgent: String,
) : PushServerApi, RelayApi {
    override suspend fun options(server: String): ServerPush = exchange(plain, get("$server/api/app/handshake")) { body ->
        val features = body["features"] as? JsonObject
        val unifiedPush = (features?.get("unifiedpush") as? JsonPrimitive)?.takeUnless { it.isString }?.content == "true"
        val origins = (body["push_relay_origins"] as? JsonArray).orEmpty()
            .mapNotNull { (it as? JsonPrimitive)?.takeIf(JsonPrimitive::isString)?.content }
        ServerPush(unifiedPush, origins)
    }

    override suspend fun vapidKey(server: String): String = exchange(authorized(), get("$server/api/push/vapid-key")) { body ->
        (body["key"] as? JsonPrimitive)?.takeIf(JsonPrimitive::isString)?.content
    }

    override suspend fun subscribe(server: String, endpoint: String, keys: PushKeys, lang: String) {
        val body = buildJsonObject {
            putJsonObject("subscription") {
                put("endpoint", endpoint)
                putJsonObject("keys") {
                    put("p256dh", keys.p256dh)
                    put("auth", keys.authSecret)
                }
            }
            put("lang", lang)
        }
        exchange(authorized(), post("$server/api/push/subscribe", body)) { Unit }
    }

    override suspend fun unsubscribe(server: String, endpoint: String) =
        exchange(authorized(), post("$server/api/push/unsubscribe", buildJsonObject { put("endpoint", endpoint) })) { Unit }

    override suspend fun language(server: String, endpoint: String, lang: String) {
        val body = buildJsonObject {
            put("endpoint", endpoint)
            put("lang", lang)
        }
        exchange(authorized(), post("$server/api/push/language", body)) { Unit }
    }

    override suspend fun challenge(origin: String, token: String, vapidKey: String, appId: String): ChallengeAnswer {
        // The answer's body never carries the nonce, so only its status and Retry-After count.
        val result = call(plain, post("$origin/register/challenge", registration(token, vapidKey, appId, proof = null))) { response ->
            Remote.Ok(ChallengeAnswer.of(response.code, response.header("Retry-After")))
        }
        return (result as? Remote.Ok)?.value ?: throw PushFailure(PushFailure.NETWORK)
    }

    override suspend fun register(origin: String, token: String, vapidKey: String, appId: String, proof: String?): String {
        val body = registration(token, vapidKey, appId, proof)
        return exchange(plain, post("$origin/register", body), ok = 201) { reply ->
            // Only an endpoint on the relay asked: the server would refuse any other anyway.
            (reply["endpoint"] as? JsonPrimitive)?.takeIf(JsonPrimitive::isString)?.content
                ?.takeIf { it.startsWith("$origin/push/") && it.toHttpUrlOrNull() != null }
        }
    }

    /** The same four strings for the challenge and the registration, which must match byte for byte. */
    private fun registration(token: String, vapidKey: String, appId: String, proof: String?) = buildJsonObject {
        put("platform", "fcm")
        put("token", token)
        put("vapid_key", vapidKey)
        put("app_id", appId)
        proof?.let { put("proof", it) }
    }

    private fun get(url: String) = request(url).get().build()

    private fun post(url: String, body: JsonObject) = request(url).post(body.toString().toRequestBody(JSON_TYPE)).build()

    private fun request(url: String) = Request.Builder()
        .url(url.toHttpUrlOrNull() ?: throw PushFailure(PushFailure.FAILED))
        .header("User-Agent", userAgent)
        .header("Accept", "application/json")

    private suspend fun <T : Any> exchange(client: OkHttpClient, request: Request, ok: Int = 200, read: (JsonObject) -> T?): T {
        val result = call<Answer<T>>(client, request) { response ->
            val body = parse(response)
            if (response.code != ok) return@call Remote.Ok(Answer.Refused(errorCode(body)))
            body?.let(read)?.let { Remote.Ok(Answer.Value(it)) } ?: Remote.Rejected(response.code)
        }
        return when (result) {
            is Remote.Ok -> when (val answer = result.value) {
                is Answer.Value -> answer.value
                is Answer.Refused -> throw PushFailure(answer.code)
            }
            is Remote.Rejected -> throw PushFailure(PushFailure.FAILED)
            Remote.Failed -> throw PushFailure(PushFailure.NETWORK)
        }
    }

    private sealed interface Answer<out T> {
        data class Value<T>(val value: T) : Answer<T>

        data class Refused(val code: String) : Answer<Nothing>
    }

    private fun parse(response: Response): JsonObject? {
        val source = response.body.source()
        if (source.request(MAX_BODY + 1)) return null
        return runCatching { json.parseToJsonElement(source.buffer.readUtf8()) as? JsonObject }.getOrNull()
    }

    private fun errorCode(body: JsonObject?): String {
        val code = (body?.get("error") as? JsonPrimitive)?.takeIf(JsonPrimitive::isString)?.content
        return code?.takeIf(ERROR_CODE::matches) ?: PushFailure.FAILED
    }
}
