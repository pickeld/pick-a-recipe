package com.pickel.pickarecipe.bridge.handlers

import android.content.ActivityNotFoundException
import android.content.Intent
import androidx.browser.customtabs.CustomTabsIntent
import androidx.core.net.toUri
import com.pickel.pickarecipe.bridge.BridgeHandler
import java.net.URI
import java.net.URISyntaxException

/** How `browser.open` hands a link to the system. */
enum class BrowserTarget {
    /** A plain `ACTION_VIEW`, so an installed app (YouTube) can take the link and honour `t=`. */
    APP,

    /** A Custom Tab, falling back to `ACTION_VIEW` when no browser supports one. */
    TAB,
}

/** `browser.open`: `{url}`, an absolute http(s) link outside the WebView. */
object BrowserLinks {
    private val APP_HOSTS = setOf("youtube.com", "youtu.be")

    /** Null for anything but an absolute http(s) URL with a host. */
    fun target(raw: String): BrowserTarget? {
        val uri = try {
            URI(raw)
        } catch (e: URISyntaxException) {
            return null
        }
        if (uri.scheme?.lowercase() !in setOf("http", "https")) return null
        val host = uri.host?.lowercase()?.trimEnd('.')?.takeIf { it.isNotEmpty() } ?: return null
        return if (APP_HOSTS.any { host == it || host.endsWith(".$it") }) BrowserTarget.APP else BrowserTarget.TAB
    }
}

/**
 * Replies `{ok: true}` once the link is queued, or `{ok: false, error}` with `invalidUrl`,
 * `notVisible` or `noBrowser`; the page then copies the link instead.
 */
val BrowserHandler = BridgeHandler { request, context, reply ->
    val url = request.data.text("url")
    val target = url?.let(BrowserLinks::target) ?: return@BridgeHandler reply.send(outcome("invalidUrl"))
    if (!context.visible) return@BridgeHandler reply.send(outcome("notVisible"))
    val activity = context.activity
    val view = { activity.startActivity(Intent(Intent.ACTION_VIEW, url.toUri()).addCategory(Intent.CATEGORY_BROWSABLE)) }
    val opened = try {
        when (target) {
            BrowserTarget.APP -> view()
            BrowserTarget.TAB -> try {
                CustomTabsIntent.Builder().build().launchUrl(activity, url.toUri())
            } catch (e: ActivityNotFoundException) {
                view()
            }
        }
        true
    } catch (e: ActivityNotFoundException) {
        false
    }
    reply.send(if (opened) outcome() else outcome("noBrowser"))
}
