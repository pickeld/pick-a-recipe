package com.pickel.pickarecipe.shortcuts

import com.pickel.pickarecipe.session.safeNext
import java.security.MessageDigest
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.contentOrNull

/**
 * The paths a launcher shortcut may open. Only these, whatever an intent carries: the static
 * shortcuts' tab and screen routes, and a recipe page, each a route in contracts/parity.yaml and
 * a content path a handoff could also land on ([safeNext]).
 */
object ShortcutPaths {
    /** res/xml/shortcuts.xml. The web library has no search-focus entry, so Search opens /library, whose field is on top. */
    val MANIFEST = setOf("/shopping", "/planner", "/library")

    /** The share target's path: the launcher's Import, a dynamic shortcut ([SHARE_ID]). */
    const val IMPORT = "/import"

    /** Every fixed path a shortcut opens: the manifest ones and [IMPORT]. */
    val STATIC = MANIFEST + IMPORT

    /** A plain recipe id, as the cook route in TimerTap takes it. */
    private val RECIPE_ID = Regex("[A-Za-z0-9_-]{1,64}")
    private val RECIPE = Regex("/library/[A-Za-z0-9_-]{1,64}(?:/cook)?")

    /** [path] when a shortcut may open it; otherwise null. */
    fun allowed(path: String?): String? = path?.takeIf { (it in STATIC || RECIPE.matches(it)) && safeNext(it) == it }

    /** `/library/:recipeId`, or null for an id that is not plain. */
    fun recipe(id: String): String? = id.takeIf(RECIPE_ID::matches)?.let { "/library/$it" }
}

/** One recipe from `GET /api/kitchen/cook-log`, its name already a [shortcutLabel]. */
data class RecentRecipe(val id: String, val name: String)

/** The account a set of recipe shortcuts belongs to; [generation] is the session's. */
data class ShortcutOwner(val server: String, val accountId: String?, val generation: Long)

/** A dynamic recipe shortcut, as the system gets it. */
data class RecipeShortcut(val id: String, val shortLabel: String, val longLabel: String, val path: String, val server: String, val rank: Int)

const val RECIPE_PREFIX = "recipe:"
const val SHORT_LABEL = 20
const val LONG_LABEL = 40

/** How many recent recipes get a shortcut: up to 3, within the launcher's limit next to the manifest and share ones. */
fun recipeSlots(maxPerActivity: Int, static: Int = ShortcutPaths.MANIFEST.size, share: Int = 1): Int =
    minOf(3, maxPerActivity - static - share).coerceAtLeast(0)

private val json = Json { ignoreUnknownKeys = true }
private val TAG = Regex("<[^>]*>")
private val ENTITY = Regex("&(?:([a-zA-Z]+)|#([0-9]+)|#[xX]([0-9a-fA-F]+));")
private val NAMED = mapOf("amp" to "&", "lt" to "<", "gt" to ">", "quot" to "\"", "apos" to "'", "nbsp" to " ")
private val SPACE = Regex("\\s+")
private val HIDDEN = setOf(Character.CONTROL, Character.FORMAT, Character.SURROGATE, Character.PRIVATE_USE, Character.UNASSIGNED)
    .map(Byte::toInt).toSet()

/**
 * A recipe name as plain launcher text: tags dropped, entities decoded (an unknown one becomes a space), control and format characters
 * (bidi overrides too) removed, whitespace collapsed, at most [max] characters with an ellipsis.
 * Null when nothing is left.
 */
fun shortcutLabel(raw: String, max: Int): String? {
    val plain = ENTITY.replace(TAG.replace(raw, " ")) { match -> decodeEntity(match.groupValues) }
    val visible = buildString { plain.codePoints().filter { Character.getType(it) !in HIDDEN }.forEach(::appendCodePoint) }
    val text = SPACE.replace(visible, " ").trim().ifEmpty { return null }
    if (text.codePointCount(0, text.length) <= max) return text
    return text.substring(0, text.offsetByCodePoints(0, max - 1)).trimEnd() + "…"
}

/** The launcher shows plain text, so a decoded `<` is only a character; the filter after drops control ones. */
private fun decodeEntity(groups: List<String>): String {
    val (_, name, decimal, hex) = groups
    if (name.isNotEmpty()) return NAMED[name] ?: " "
    val code = (if (decimal.isNotEmpty()) decimal.toIntOrNull() else hex.toIntOrNull(16)) ?: return " "
    return if (Character.isValidCodePoint(code) && code !in 0xD800..0xDFFF) String(Character.toChars(code)) else " "
}

/**
 * The newest distinct recipes in a cook-log body, at most [max]; null when the body is not the
 * contract's, so the shortcuts already up stay.
 */
fun recentRecipes(body: String, max: Int): List<RecentRecipe>? {
    val entries = runCatching { (json.parseToJsonElement(body) as? JsonObject)?.get("entries") as? JsonArray }.getOrNull() ?: return null
    val recipes = LinkedHashMap<String, RecentRecipe>()
    for (entry in entries) {
        if (recipes.size >= max) break
        val fields = entry as? JsonObject ?: continue
        val id = (fields["recipe_id"] as? JsonPrimitive)?.contentOrNull?.takeIf { ShortcutPaths.recipe(it) != null } ?: continue
        if (id in recipes) continue
        val name = (fields["name"] as? JsonPrimitive)?.takeIf { it.isString }?.content?.let { shortcutLabel(it, LONG_LABEL) } ?: continue
        recipes[id] = RecentRecipe(id, name)
    }
    return recipes.values.toList()
}

/** A short, stable tag for [owner]'s account, so one account's shortcut ids never name another's. */
fun ownerTag(owner: ShortcutOwner): String = MessageDigest.getInstance("SHA-256")
    .digest("${owner.server}\n${owner.accountId.orEmpty()}".toByteArray())
    .take(6).joinToString("") { "%02x".format(it) }

/**
 * The share shortcut's rank: the first of this app's dynamic shortcuts, recipes after it.
 * It cannot be hidden from the launcher (setExcludedFromSurfaces drops it, see AndroidShortcutSink),
 * so it is the launcher's Import and res/xml/shortcuts.xml has none. Launcher3 lists manifest
 * shortcuts first, then dynamic ones by rank, keeps 4 and gives up to 2 of them to dynamic ones
 * by dropping the last manifest ones: rank 0 keeps Import in the popup whatever the recipes.
 */
const val SHARE_RANK = 0

/** The Direct Share "Import" target, a dynamic shortcut next to the recipe ones. */
const val SHARE_ID = "share:import"

/** A publish, in order: [remove] these dynamic shortcuts, then push [push], the share target first. */
data class DynamicPlan(val remove: List<String>, val push: List<String>)

/**
 * The full dynamic set a publish leaves: the share target and up to [recipeSlots] of [recipes].
 * Every other dynamic shortcut in [dynamic] goes, the share target never; it is pushed again each
 * time, so a set that lost it gets it back. With the static ones the set stays within
 * [maxPerActivity]: a push into a full activity evicts its highest rank number, the oldest recipe.
 */
fun dynamicPlan(dynamic: List<String>, recipes: List<RecipeShortcut>, maxPerActivity: Int): DynamicPlan {
    val push = listOf(SHARE_ID) + recipes.take(recipeSlots(maxPerActivity)).map { it.id }
    return DynamicPlan(remove = dynamic.filter { it !in push }, push = push)
}

/** A pinned shortcut as the system reports it. */
data class PinnedShortcut(val id: String, val enabled: Boolean)

/** The disabled pinned recipe shortcuts of [owner]'s account: all of them work again once it is back. */
fun toReenable(pinned: List<PinnedShortcut>, owner: ShortcutOwner): List<String> {
    val prefix = "$RECIPE_PREFIX${ownerTag(owner)}:"
    return pinned.filter { !it.enabled && it.id.startsWith(prefix) }.map { it.id }
}

/** The shortcuts for [recipes], newest first: id `recipe:<owner>:<recipe>`, opening the recipe page on [owner]'s server. */
fun recipeShortcuts(recipes: List<RecentRecipe>, owner: ShortcutOwner): List<RecipeShortcut> {
    val tag = ownerTag(owner)
    return recipes.mapIndexedNotNull { index, recipe ->
        val path = ShortcutPaths.recipe(recipe.id) ?: return@mapIndexedNotNull null
        RecipeShortcut(
            id = "$RECIPE_PREFIX$tag:${recipe.id}",
            shortLabel = shortcutLabel(recipe.name, SHORT_LABEL) ?: return@mapIndexedNotNull null,
            longLabel = recipe.name,
            path = path,
            server = owner.server,
            rank = SHARE_RANK + 1 + index, // after the share target, which keeps Launcher3's first dynamic slot
        )
    }
}
