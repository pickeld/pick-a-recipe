package com.pickel.pickarecipe.shortcuts

import android.content.Context
import android.content.Intent
import androidx.core.content.pm.ShortcutInfoCompat
import androidx.core.content.pm.ShortcutManagerCompat
import androidx.core.graphics.drawable.IconCompat
import com.pickel.pickarecipe.R
import com.pickel.pickarecipe.diagnostics.AppLog
import com.pickel.pickarecipe.shopping.Remote
import com.pickel.pickarecipe.shopping.call
import okhttp3.HttpUrl.Companion.toHttpUrlOrNull
import okhttp3.OkHttpClient
import okhttp3.Request

/** The `<share-target>` category in res/xml/shortcuts.xml. */
const val SHARE_CATEGORY = "com.pickel.pickarecipe.category.SHARE_IMPORT"
private const val COOK_LOG_PATH = "/api/kitchen/cook-log"
private const val MAX_COOK_LOG_BYTES = 256L * 1024

/** [client] is AppGraph's authorized client: it attaches the bearer only for the selected server. */
class HttpCookLog(private val client: () -> OkHttpClient, private val userAgent: String) : CookLog {
    override suspend fun recent(server: String, max: Int): List<RecentRecipe>? {
        // Entries repeat a recipe cooked twice; 20 newest is enough to find a few distinct ones.
        val url = "$server$COOK_LOG_PATH?limit=20".toHttpUrlOrNull() ?: return null
        val request = Request.Builder().url(url).header("User-Agent", userAgent).header("Accept", "application/json").build()
        val result = call(client(), request) { response ->
            if (response.code != 200) return@call Remote.Rejected(response.code)
            val source = response.body.source()
            if (source.request(MAX_COOK_LOG_BYTES + 1)) return@call Remote.Failed
            recentRecipes(source.buffer.readUtf8(), max)?.let { Remote.Ok(it) } ?: Remote.Failed
        }
        return (result as? Remote.Ok)?.value
    }
}

/** The system's shortcuts through ShortcutManagerCompat; each change is logged and dropped if the system refuses it. */
class AndroidShortcutSink(context: Context) : ShortcutSink {
    private val app = context.applicationContext

    override fun maxPerActivity(): Int = ShortcutManagerCompat.getMaxShortcutCountPerActivity(app)

    override fun publish(shortcuts: List<RecipeShortcut>, owner: ShortcutOwner) = guarded("publish") {
        val dynamic = ShortcutManagerCompat.getShortcuts(app, ShortcutManagerCompat.FLAG_MATCH_DYNAMIC).map { it.id }
        val plan = dynamicPlan(dynamic, shortcuts, maxPerActivity())
        if (plan.remove.isNotEmpty()) ShortcutManagerCompat.removeDynamicShortcuts(app, plan.remove)
        // The same account back: all its pinned shortcuts, disabled at the sign-out, work again.
        val pinned = ShortcutManagerCompat.getShortcuts(app, ShortcutManagerCompat.FLAG_MATCH_PINNED).map { PinnedShortcut(it.id, it.isEnabled) }
        val disabled = toReenable(pinned, owner)
        if (disabled.isNotEmpty()) ShortcutManagerCompat.enableShortcuts(app, disabled.map(::recipeInfo))
        val recipes = shortcuts.associateBy { it.id }
        plan.push.forEach { id -> ShortcutManagerCompat.pushDynamicShortcut(app, recipes[id]?.let(::info) ?: shareInfo()) }
    }

    override fun clear() = guarded("clear") {
        val dynamic = recipeIds(ShortcutManagerCompat.FLAG_MATCH_DYNAMIC) { true }
        if (dynamic.isNotEmpty()) ShortcutManagerCompat.removeDynamicShortcuts(app, dynamic)
        val pinned = recipeIds(ShortcutManagerCompat.FLAG_MATCH_PINNED) { it.isEnabled }
        if (pinned.isNotEmpty()) ShortcutManagerCompat.disableShortcuts(app, pinned, app.getString(R.string.shortcut_recipe_disabled))
    }

    /**
     * Sharing Shortcuts: one long-lived "Import" target in the Direct Share row, and the launcher's
     * Import. A share through it goes to ShareActivity, as the `<share-target>` says; a tap on it
     * anywhere else opens /import.
     * Every [publish] pushes it again, so a signed-in account always has it.
     */
    fun publishShare() = guarded("share") { ShortcutManagerCompat.pushDynamicShortcut(app, shareInfo()) }

    // Never setExcludedFromSurfaces(SURFACE_LAUNCHER): from API 33 the system drops such a pushed
    // shortcut without storing it (ShortcutPackage.pushDynamicShortcut), and below it the compat
    // library skips it, so Direct Share would never see it. So it is also the launcher's Import
    // (res/xml/shortcuts.xml has none), first among the dynamic shortcuts by [SHARE_RANK].
    private fun shareInfo() = ShortcutInfoCompat.Builder(app, SHARE_ID)
        .setShortLabel(app.getString(R.string.shortcut_share_short))
        .setLongLabel(app.getString(R.string.shortcut_share_long))
        .setIcon(IconCompat.createWithResource(app, R.drawable.ic_shortcut_import))
        .setIntent(ShortcutActivity.intent(app, ShortcutPaths.IMPORT, server = null))
        .setCategories(setOf(SHARE_CATEGORY))
        .setLongLived(true)
        .setRank(SHARE_RANK)
        .build()

    private fun info(shortcut: RecipeShortcut) = ShortcutInfoCompat.Builder(app, shortcut.id)
        .setShortLabel(shortcut.shortLabel)
        .setLongLabel(shortcut.longLabel)
        .setIcon(IconCompat.createWithResource(app, R.drawable.ic_shortcut_recipe))
        .setIntent(ShortcutActivity.intent(app, shortcut.path, shortcut.server))
        .setRank(shortcut.rank)
        .build()

    // enableShortcuts takes infos but reads only their ids.
    private fun recipeInfo(id: String) = ShortcutInfoCompat.Builder(app, id)
        .setShortLabel(id)
        .setIntent(Intent(Intent.ACTION_VIEW))
        .build()

    private fun recipeIds(flags: Int, keep: (ShortcutInfoCompat) -> Boolean): List<String> =
        ShortcutManagerCompat.getShortcuts(app, flags).filter { it.id.startsWith(RECIPE_PREFIX) && keep(it) }.map { it.id }

    private fun guarded(what: String, block: () -> Unit) {
        try {
            block()
        } catch (e: RuntimeException) { // IllegalArgumentException, IllegalStateException: a rate limit or a locked user
            AppLog.w("Shortcuts", "could not $what shortcuts", e)
        }
    }
}
