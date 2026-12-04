package com.pickel.pickarecipe.widget

import com.pickel.pickarecipe.shopping.Remote
import com.pickel.pickarecipe.shopping.ShoppingFile
import com.pickel.pickarecipe.shopping.call
import java.io.IOException
import kotlinx.coroutines.CoroutineDispatcher
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withContext
import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlinx.serialization.SerializationException
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonPrimitive
import okhttp3.HttpUrl.Companion.toHttpUrlOrNull
import okhttp3.OkHttpClient
import okhttp3.Request

private val planJson = Json {
    ignoreUnknownKeys = true
    explicitNulls = false
}

/** One entry of `GET /api/kitchen/plan` (kitchen/mealplan.py `list_entries`): only what the widget shows. */
@Serializable
data class PlanEntry(
    val id: Long,
    val date: String,
    val slot: String = "dinner",
    @SerialName("recipe_id") val recipeIdJson: JsonElement? = null,
    val title: String? = null,
) {
    /** The recipe's id, a string on the wire, or null for a free-text entry. */
    val recipeId: String? get() = (recipeIdJson as? JsonPrimitive)?.takeIf { it.isString || it.content != "null" }?.content

    /** `/library/<id>` for a recipe with a plain id; otherwise the planner. */
    val path: String get() = recipeId?.takeIf { PLAIN_ID.matches(it) }?.let { "/library/$it" } ?: PLANNER_PATH
}

@Serializable
private data class PlanReply(val entries: List<PlanEntry>)

internal const val PLANNER_PATH = "/planner"
private val PLAIN_ID = Regex("[A-Za-z0-9_-]+")
private const val MAX_PLAN_BYTES = 512L * 1024

/** Null for anything that isn't a plan reply. */
fun parsePlan(text: String): List<PlanEntry>? = try {
    planJson.decodeFromString(PlanReply.serializer(), text).entries
} catch (e: SerializationException) {
    null
} catch (e: IllegalArgumentException) {
    null
}

/** [day]'s entries as fetched for [server] and [accountId] (`/api/mobile/me`'s, null from an older server). */
@Serializable
data class CachedPlan(
    val server: String,
    @SerialName("account_id") val accountId: String?,
    val day: String,
    @SerialName("fetched_at") val fetchedAtMillis: Long,
    val entries: List<PlanEntry>,
)

/** `GET /api/kitchen/plan?start=<day>&end=<day>` with AppGraph's authorized client (bearer, refresh on 401). */
class PlanRemote(private val client: () -> OkHttpClient, private val userAgent: String) {
    suspend fun day(server: String, day: String): Remote<List<PlanEntry>> {
        val url = "$server/api/kitchen/plan".toHttpUrlOrNull()?.newBuilder()
            ?.addQueryParameter("start", day)?.addQueryParameter("end", day)?.build() ?: return Remote.Failed
        val request = Request.Builder().url(url).header("User-Agent", userAgent).header("Accept", "application/json").build()
        return call(client(), request) { response ->
            if (response.code != 200) return@call Remote.Rejected(response.code)
            val source = response.body.source()
            if (source.request(MAX_PLAN_BYTES + 1)) return@call Remote.Failed
            parsePlan(source.buffer.readUtf8())?.let { Remote.Ok(it) } ?: Remote.Failed
        }
    }
}

/**
 * The one cached day, in an app-private file outside any backup. [clear] bumps [epoch], so a
 * fetch that started before a session end never saves after it.
 */
class PlanCache(private val file: ShoppingFile, private val io: CoroutineDispatcher = Dispatchers.IO) {
    private val lock = Mutex()

    @Volatile
    var epoch = 0L
        private set

    suspend fun read(): CachedPlan? = lock.withLock {
        withContext(io) {
            val text = runCatching { file.read() }.getOrNull() ?: return@withContext null
            try {
                planJson.decodeFromString(CachedPlan.serializer(), text)
            } catch (e: SerializationException) {
                null
            } catch (e: IllegalArgumentException) {
                null
            }
        }
    }

    /** False when [since] is no longer the epoch. Throws IOException when the write fails. */
    suspend fun save(since: Long, plan: CachedPlan): Boolean = lock.withLock {
        if (since != epoch) return@withLock false
        withContext(io) { file.write(planJson.encodeToString(CachedPlan.serializer(), plan)) }
        true
    }

    suspend fun clear() = lock.withLock {
        epoch++
        withContext(io) {
            try {
                file.delete()
            } catch (e: IOException) {
                // Unreadable to the next session too: read() shows it only for this server and account.
            }
        }
    }
}

/** What the plan widget shows. */
sealed interface PlanWidgetState {
    data object SignedOut : PlanWidgetState

    /** Signed in, but nothing fetched for today and this account yet. */
    data object NotLoaded : PlanWidgetState

    data object Empty : PlanWidgetState

    data class Meals(val rows: List<PlanRow>) : PlanWidgetState
}

/** [title] is empty for an entry without one; the widget names it then. */
data class PlanRow(val id: Long, val slot: String, val title: String, val path: String)

internal const val MAX_PLAN_ROWS = 4

/**
 * The widget's state for the session on [server] as [accountId] (server null: signed out), from
 * [cached], on [today] (yyyy-MM-dd). A copy of another server, account or day shows nothing.
 * Entries keep the server's order: breakfast, lunch, snack, dinner.
 */
fun planWidgetState(server: String?, accountId: String?, cached: CachedPlan?, today: String): PlanWidgetState {
    server ?: return PlanWidgetState.SignedOut
    if (cached == null || cached.server != server || cached.accountId != accountId || cached.day != today) return PlanWidgetState.NotLoaded
    val entries = cached.entries.filter { it.date == today }
    if (entries.isEmpty()) return PlanWidgetState.Empty
    return PlanWidgetState.Meals(entries.take(MAX_PLAN_ROWS).map { PlanRow(it.id, it.slot, it.title.orEmpty().trim(), it.path) })
}
