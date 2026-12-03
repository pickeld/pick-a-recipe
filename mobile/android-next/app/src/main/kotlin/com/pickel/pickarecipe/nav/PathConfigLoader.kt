package com.pickel.pickarecipe.nav

import com.pickel.pickarecipe.server.APP_BRIDGE_LEVEL
import java.io.File
import java.io.IOException
import java.util.concurrent.TimeUnit
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.Json
import okhttp3.HttpUrl.Companion.toHttpUrlOrNull
import okhttp3.OkHttpClient
import okhttp3.Request

/**
 * The server's path configuration, cached with its ETag in [dir]. Until a
 * fetch succeeds, the last cached copy for the same server is used, else the
 * one bundled with the app. A copy compiled for a bridge level above
 * [bridgeLevel] is never used: its rules may need handlers this build lacks.
 * Without any usable copy every route is a push ([PathConfig.DEFAULT]).
 */
class PathConfigLoader(
    private val dir: File,
    private val userAgent: String,
    private val bundled: () -> String,
    private val client: OkHttpClient = OkHttpClient.Builder()
        .connectTimeout(5, TimeUnit.SECONDS)
        .callTimeout(10, TimeUnit.SECONDS)
        .followRedirects(false)
        .followSslRedirects(false)
        .build(),
    private val bridgeLevel: Int = APP_BRIDGE_LEVEL,
) {
    @Serializable
    private data class Cached(val server: String, val etag: String?, val body: String)

    private val file get() = File(dir, CACHE_FILE)

    /** Throws when the bundled copy is not a path configuration at all: a build error. */
    fun current(server: String): PathConfig =
        readCache(server)?.let { runCatching { PathConfig.parse(it.body) }.getOrNull()?.takeIf(::speaks) }
            ?: PathConfig.parse(bundled()).takeIf(::speaks)
            ?: PathConfig.DEFAULT

    private fun speaks(config: PathConfig) = (config.bridge ?: 0.0) <= bridgeLevel

    /** A newer configuration from [server], or null when it is unchanged or could not be fetched. */
    suspend fun refresh(server: String): PathConfig? = withContext(Dispatchers.IO) {
        val url = "$server/api/app/path-config?bridge=$bridgeLevel".toHttpUrlOrNull() ?: return@withContext null
        val cached = readCache(server)
        val request = Request.Builder().url(url).header("User-Agent", userAgent)
            .apply { cached?.etag?.let { header("If-None-Match", it) } }
            .build()
        try {
            client.newCall(request).execute().use { response ->
                if (response.code != 200) return@withContext null
                val body = response.body.string()
                val config = runCatching { PathConfig.parse(body) }.getOrNull()?.takeIf(::speaks) ?: return@withContext null
                writeCache(Cached(server, response.header("ETag"), body))
                config
            }
        } catch (e: IOException) {
            null
        }
    }

    private fun readCache(server: String): Cached? = try {
        json.decodeFromString<Cached>(file.readText()).takeIf { it.server == server }
    } catch (e: IOException) {
        null
    } catch (e: IllegalArgumentException) {
        null
    }

    private fun writeCache(entry: Cached) {
        try {
            dir.mkdirs()
            val tmp = File(dir, "$CACHE_FILE.tmp")
            tmp.writeText(json.encodeToString(Cached.serializer(), entry))
            if (!tmp.renameTo(file)) tmp.delete()
        } catch (e: IOException) {
            // The bundled or older copy keeps working; the next launch retries.
        }
    }

    private companion object {
        const val CACHE_FILE = "path-config.json"
        val json = Json { ignoreUnknownKeys = true }
    }
}
