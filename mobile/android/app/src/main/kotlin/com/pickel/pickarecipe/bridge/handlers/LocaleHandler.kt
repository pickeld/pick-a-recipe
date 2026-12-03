package com.pickel.pickarecipe.bridge.handlers

import android.util.Log
import com.pickel.pickarecipe.bridge.BridgeContext
import com.pickel.pickarecipe.bridge.BridgeHandler
import com.pickel.pickarecipe.bridge.BridgeReply
import com.pickel.pickarecipe.bridge.Envelope
import com.pickel.pickarecipe.locale.AppLanguage
import com.pickel.pickarecipe.locale.AppLocales
import java.util.WeakHashMap
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put

/** The `language` app event's payload. */
fun languageEvent(lang: AppLanguage): JsonObject = buildJsonObject { put("lang", lang.code) }

/**
 * Compares what a page reports in `localeChanged` with the app's language. Pages are keyed weakly,
 * so a page that is gone takes its state with it. Each page gets `language` once per disagreement:
 * a page that still disagrees after that is only logged, so a web app that can't switch never loops.
 */
class LocaleCheck {
    sealed interface Verdict {
        /** The page shows the app's language. [dirMatches] is false when its `dir` says otherwise. */
        data class Match(val dirMatches: Boolean) : Verdict

        /** Send `language` with [lang] to the page. */
        data class Resend(val lang: AppLanguage, val shown: AppLanguage) : Verdict

        /** Still [shown] after the one resend. */
        data class StillDiffers(val lang: AppLanguage, val shown: AppLanguage) : Verdict

        /** No `lang` the app knows. */
        data object Invalid : Verdict
    }

    private val resent = WeakHashMap<Any, AppLanguage>()

    fun reported(page: Any, data: JsonObject, app: AppLanguage): Verdict {
        val shown = AppLanguage.ofCode(data.text("lang")) ?: return Verdict.Invalid
        synchronized(resent) {
            if (shown == app) {
                resent.remove(page)
                return Verdict.Match(data.text("dir") == shown.dir)
            }
            if (resent[page] == app) return Verdict.StillDiffers(app, shown)
            resent[page] = app
            return Verdict.Resend(app, shown)
        }
    }
}

/**
 * P1-9 `app.localeChanged` (bridge 2, web to native): the page reports `{lang, dir}` once after its first
 * render and after every change. Only a check: the app's language stays the one the system (API 33+) or
 * More > Language set, and nothing native follows the page. A page that shows another language is logged
 * and gets `language` once, through its document gate (`emitWhenReady`), so never before it has loaded.
 *
 * A language change recreates the activities, so every WebView reloads and reports again; this check is
 * what corrects a page that still came up in the old language.
 */
class LocaleHandler(
    private val check: LocaleCheck = LocaleCheck(),
    private val appLanguage: (BridgeContext) -> AppLanguage = { AppLocales.current(it.activity) },
    /** Which page asked: its view, the same across the documents the page loads. */
    private val pageOf: (BridgeContext) -> Any = { it.view },
) : BridgeHandler {
    override fun handle(request: Envelope, context: BridgeContext, reply: BridgeReply) {
        // As every root event: answered first, before anything it sets off.
        reply.send(JsonObject(emptyMap()))
        when (val verdict = check.reported(pageOf(context), request.data, appLanguage(context))) {
            is LocaleCheck.Verdict.Match -> if (!verdict.dirMatches) Log.w(TAG, "page reports a dir that does not match its lang")
            is LocaleCheck.Verdict.Resend -> {
                Log.w(TAG, "page shows ${verdict.shown.code}, app is ${verdict.lang.code}: sending language")
                context.emit(LANGUAGE, languageEvent(verdict.lang))
            }
            is LocaleCheck.Verdict.StillDiffers ->
                Log.w(TAG, "page still shows ${verdict.shown.code} after language ${verdict.lang.code}; not sent again")
            LocaleCheck.Verdict.Invalid -> Log.w(TAG, "localeChanged without a known lang")
        }
    }

    private companion object {
        const val TAG = "LocaleHandler"
        const val LANGUAGE = "language"
    }
}
