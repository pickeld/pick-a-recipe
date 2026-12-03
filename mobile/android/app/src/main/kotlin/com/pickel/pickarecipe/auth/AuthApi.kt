package com.pickel.pickarecipe.auth

import java.io.IOException
import java.net.URI
import java.net.URISyntaxException
import java.util.Locale
import java.util.concurrent.TimeUnit
import kotlin.coroutines.resume
import kotlinx.coroutines.suspendCancellableCoroutine
import kotlinx.coroutines.withTimeoutOrNull
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonObjectBuilder
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.booleanOrNull
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import okhttp3.Call
import okhttp3.Callback
import okhttp3.HttpUrl
import okhttp3.HttpUrl.Companion.toHttpUrlOrNull
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody
import okhttp3.Response
import okio.BufferedSink

const val LOGIN_PATH = "/api/mobile/auth/login"
const val LOGIN_URL_PATH = "/api/mobile/auth/login-url"
const val TOKEN_PATH = "/api/mobile/auth/token"
const val REFRESH_PATH = "/api/mobile/auth/refresh"
const val LOGOUT_PATH = "/api/mobile/auth/logout"
const val ME_PATH = "/api/mobile/me"
const val AUTH_STATUS_PATH = "/api/auth/status"

private const val PLATFORM = "android"
private const val MAX_BODY_BYTES = 64L * 1024
private const val MAX_ACCOUNT_ID_LENGTH = 256
private const val DEVICE_LABEL_MAX = 64
private const val SERVER_TEXT_MAX = 200
private const val PROVIDER_NAME_MAX = 64
private const val LOGOUT_DEADLINE_SECONDS = 5L
private val RETRY_AFTER = Regex("^[0-9]{1,6}$")
private val JSON_TYPE = "application/json; charset=utf-8".toMediaType()
private val DROPPED_TYPES = setOf(Character.CONTROL, Character.FORMAT, Character.SURROGATE).map(Byte::toInt)

/**
 * The client for credential calls: no cookies, bearer or authenticator, no
 * redirects, and no automatic retry, so a code or password is sent once.
 */
fun bareAuthClient(): OkHttpClient = OkHttpClient.Builder()
    .connectTimeout(10, TimeUnit.SECONDS)
    .callTimeout(20, TimeUnit.SECONDS)
    .followRedirects(false)
    .followSslRedirects(false)
    .retryOnConnectionFailure(false)
    .build()

/**
 * As the server cleans `device_label`: drop control, format and surrogate
 * characters, trim, keep 64 code points, trim again.
 */
fun deviceLabel(manufacturer: String?, model: String?): String? =
    cleanText(listOfNotNull(manufacturer, model).joinToString(" "), DEVICE_LABEL_MAX)

internal fun cleanText(raw: String, maxCodePoints: Int): String? {
    val kept = buildString { raw.codePoints().forEach { if (Character.getType(it) !in DROPPED_TYPES) appendCodePoint(it) } }
        .trim()
    val end = kept.offsetByCodePoints(0, minOf(maxCodePoints, kept.codePointCount(0, kept.length)))
    return kept.substring(0, end).trim().ifEmpty { null }
}

/** The mobile auth endpoints, appended to the canonical base so a subpath is kept. */
class AuthApi(
    private val userAgent: String,
    private val deviceLabel: String?,
    private val client: OkHttpClient = bareAuthClient(),
) : AuthTransport {
    override suspend fun login(server: String, username: String, password: String): AuthResult<TokenPair> {
        val body = credentials { put("username", username); put("password", password) }
        return send(client, post(server, LOGIN_PATH, body) ?: return AuthResult.Transport) { response ->
            when (response.code) {
                200 -> tokenPair(response)
                409 -> AuthResult.Rejected(409, setupRequired = response.json()?.get("setup_required") == JsonPrimitive(true))
                429 -> AuthResult.Rejected(
                    429,
                    serverText = response.json()?.string("error")?.let { cleanText(it, SERVER_TEXT_MAX) },
                    retryAfterSeconds = response.header("Retry-After")?.takeIf(RETRY_AFTER::matches)?.toLong(),
                )
                else -> AuthResult.Rejected(response.code)
            }
        }
    }

    override suspend fun loginUrl(server: String, challenge: String): AuthResult<LoginUrl> {
        val url = endpoint(server, LOGIN_URL_PATH)?.newBuilder()
            ?.addQueryParameter("redirect", AUTH_CALLBACK_URI)
            ?.addQueryParameter("code_challenge", challenge)
            ?.addQueryParameter("code_challenge_method", "S256")
            ?.build() ?: return AuthResult.Transport
        return send(client, get(url)) { response ->
            val body = if (response.code == 200) response.json() else return@send AuthResult.Rejected(response.code)
            val authUrl = body?.string("auth_url")?.takeIf(::isBrowserUrl)
            val state = body?.string("state")?.takeIf { it.isNotEmpty() }
            when {
                body == null -> AuthResult.Malformed
                body.string("code_challenge_method") != "S256" -> AuthResult.PkceUnsupported
                authUrl == null || state == null -> AuthResult.Malformed
                else -> AuthResult.Ok(LoginUrl(authUrl, state))
            }
        }
    }

    override suspend fun exchange(server: String, code: String, verifier: String): AuthResult<TokenPair> {
        val body = credentials { put("code", code); put("code_verifier", verifier) }
        return send(client, post(server, TOKEN_PATH, body) ?: return AuthResult.Transport, read = ::tokenReply)
    }

    override fun refresh(server: String, refreshToken: String): AuthResult<TokenPair> {
        val request = post(server, REFRESH_PATH, buildJsonObject { put("refresh_token", refreshToken) })
            ?: return AuthResult.Transport
        return try {
            client.newCall(request).execute().use(::tokenReply)
        } catch (e: IOException) {
            AuthResult.Transport
        }
    }

    override suspend fun logout(server: String, refreshToken: String): AuthResult<Unit> {
        val request = post(server, LOGOUT_PATH, buildJsonObject { put("refresh_token", refreshToken) })
            ?: return AuthResult.Transport
        // The call's own timeout starts only once the dispatcher runs it: this one covers the queue too.
        return withTimeoutOrNull(TimeUnit.SECONDS.toMillis(LOGOUT_DEADLINE_SECONDS)) {
            send(client, request, LOGOUT_DEADLINE_SECONDS) { response ->
                if (response.isSuccessful) AuthResult.Ok(Unit) else AuthResult.Rejected(response.code)
            }
        } ?: AuthResult.Transport
    }

    override suspend fun providerName(server: String): String? {
        val url = endpoint(server, AUTH_STATUS_PATH) ?: return null
        val result = send(client, get(url)) { response ->
            val name = if (response.code == 200) response.json()?.string("sso_provider_name") else null
            name?.let { cleanText(it, PROVIDER_NAME_MAX) }?.let { AuthResult.Ok(it) } ?: AuthResult.Malformed
        }
        return (result as? AuthResult.Ok)?.value
    }

    override suspend fun me(server: String, client: OkHttpClient): AuthResult<MobileIdentity> {
        val url = endpoint(server, ME_PATH) ?: return AuthResult.Transport
        return send(client, get(url)) { response ->
            if (response.code != 200) return@send AuthResult.Rejected(response.code)
            val body = response.json()
            val username = body?.string("username")?.takeIf { it.isNotEmpty() }
            val admin = (body?.get("is_admin") as? JsonPrimitive)?.takeUnless { it.isString }?.booleanOrNull
            if (username == null || admin == null) AuthResult.Malformed else AuthResult.Ok(MobileIdentity(username, admin))
        }
    }

    private fun credentials(fields: JsonObjectBuilder.() -> Unit) = buildJsonObject {
        fields()
        put("platform", PLATFORM)
        deviceLabel?.let { put("device_label", it) }
    }

    private fun get(url: HttpUrl) = Request.Builder().url(url).header("User-Agent", userAgent).build()

    private fun post(server: String, path: String, body: JsonObject): Request? {
        val url = endpoint(server, path) ?: return null
        return Request.Builder().url(url).header("User-Agent", userAgent).post(oneShot(body)).build()
    }
}

private fun endpoint(server: String, path: String) = "$server$path".toHttpUrlOrNull()

/** A body OkHttp won't send twice, even on a redirect, 401 or 408 follow-up. */
private fun oneShot(json: JsonObject): RequestBody {
    val bytes = json.toString().encodeToByteArray()
    return object : RequestBody() {
        override fun contentType() = JSON_TYPE

        override fun contentLength() = bytes.size.toLong()

        override fun isOneShot() = true

        override fun writeTo(sink: BufferedSink) {
            sink.write(bytes)
        }
    }
}

/** Runs [request] cancellably, closing every response; no answer at all is [AuthResult.Transport]. */
private suspend fun <T> send(
    client: OkHttpClient,
    request: Request,
    timeoutSeconds: Long? = null,
    read: (Response) -> AuthResult<T>,
): AuthResult<T> {
    val call = client.newCall(request)
    timeoutSeconds?.let { call.timeout().timeout(it, TimeUnit.SECONDS) }
    return suspendCancellableCoroutine { continuation ->
        continuation.invokeOnCancellation { call.cancel() }
        call.enqueue(
            object : Callback {
                override fun onFailure(call: Call, e: IOException) {
                    continuation.resume(AuthResult.Transport)
                }

                override fun onResponse(call: Call, response: Response) {
                    val result = try {
                        response.use(read)
                    } catch (e: IOException) {
                        AuthResult.Transport
                    }
                    continuation.resume(result)
                }
            },
        )
    }
}

private fun tokenReply(response: Response): AuthResult<TokenPair> =
    if (response.code == 200) tokenPair(response) else AuthResult.Rejected(response.code)

/**
 * Nonempty tokens, `token_type` "Bearer" and a positive integer `expires_in`;
 * extra fields are fine. `account_id` is optional: anything but a short
 * nonempty string counts as absent.
 */
private fun tokenPair(response: Response): AuthResult<TokenPair> {
    val body = response.json() ?: return AuthResult.Malformed
    val access = body.string("access_token")
    val refresh = body.string("refresh_token")
    val expiresIn = (body["expires_in"] as? JsonPrimitive)?.takeUnless { it.isString }?.content?.toLongOrNull()
    if (access.isNullOrEmpty() || refresh.isNullOrEmpty()) return AuthResult.Malformed
    val valid = body.string("token_type") == "Bearer" && expiresIn != null && expiresIn > 0
    val account = body.string("account_id")?.takeIf { it.isNotEmpty() && it.length <= MAX_ACCOUNT_ID_LENGTH }
    return if (valid) AuthResult.Ok(TokenPair(access, refresh, account)) else AuthResult.Malformed
}

/** The body as a JSON object, or null when it's larger than the limit or isn't one. */
private fun Response.json(): JsonObject? {
    val source = body.source()
    if (source.request(MAX_BODY_BYTES + 1)) return null
    return try {
        Json.parseToJsonElement(source.buffer.readUtf8()) as? JsonObject
    } catch (e: IllegalArgumentException) {
        null
    }
}

private fun JsonObject.string(key: String): String? = (this[key] as? JsonPrimitive)?.takeIf { it.isString }?.content

/** An absolute HTTP(S) URL with a host, and no userinfo or fragment. */
internal fun isBrowserUrl(text: String): Boolean {
    val uri = try {
        URI(text)
    } catch (e: URISyntaxException) {
        return false
    }
    return uri.scheme?.lowercase(Locale.ROOT) in setOf("http", "https") && !uri.host.isNullOrEmpty() &&
        uri.rawUserInfo == null && uri.rawFragment == null
}
