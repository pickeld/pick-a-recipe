package com.pickel.pickarecipe.bridge.handlers

import android.view.View
import androidx.fragment.app.FragmentActivity
import com.pickel.pickarecipe.bridge.BridgeCodec
import com.pickel.pickarecipe.bridge.BridgeContext
import com.pickel.pickarecipe.bridge.BridgeHandlers
import com.pickel.pickarecipe.locale.AppLanguage
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

class LocaleHandlerTest {
    private fun data(lang: String?, dir: String? = null) = buildJsonObject {
        lang?.let { put("lang", it) }
        dir?.let { put("dir", it) }
    }

    @Test
    fun aMatchingPageNeedsNothing() {
        val check = LocaleCheck()
        val page = Any()
        assertEquals(LocaleCheck.Verdict.Match(true), check.reported(page, data("he", "rtl"), AppLanguage.Hebrew))
        assertEquals(LocaleCheck.Verdict.Match(false), check.reported(page, data("he", "ltr"), AppLanguage.Hebrew))
    }

    @Test
    fun resendsOncePerDisagreement() {
        val check = LocaleCheck()
        val page = Any()
        val other = Any()
        assertEquals(LocaleCheck.Verdict.Resend(AppLanguage.Hebrew, AppLanguage.English), check.reported(page, data("en", "ltr"), AppLanguage.Hebrew))
        assertEquals(LocaleCheck.Verdict.StillDiffers(AppLanguage.Hebrew, AppLanguage.English), check.reported(page, data("en", "ltr"), AppLanguage.Hebrew))
        // Each page has its own.
        assertEquals(LocaleCheck.Verdict.Resend(AppLanguage.Hebrew, AppLanguage.English), check.reported(other, data("en"), AppLanguage.Hebrew))
        // Once it matched, a later disagreement gets its own resend.
        assertEquals(LocaleCheck.Verdict.Match(true), check.reported(page, data("he", "rtl"), AppLanguage.Hebrew))
        assertEquals(LocaleCheck.Verdict.Resend(AppLanguage.Hebrew, AppLanguage.English), check.reported(page, data("en"), AppLanguage.Hebrew))
        // A new app language is a new disagreement.
        assertEquals(LocaleCheck.Verdict.Resend(AppLanguage.English, AppLanguage.Hebrew), check.reported(other, data("he"), AppLanguage.English))
    }

    @Test
    fun ignoresALanguageTheAppDoesNotKnow() {
        val check = LocaleCheck()
        assertEquals(LocaleCheck.Verdict.Invalid, check.reported(Any(), data("fr", "ltr"), AppLanguage.English))
        assertEquals(LocaleCheck.Verdict.Invalid, check.reported(Any(), data(null), AppLanguage.English))
        assertEquals(LocaleCheck.Verdict.Invalid, check.reported(Any(), data("iw"), AppLanguage.Hebrew))
    }

    private class Recorder(override val visible: Boolean = false) : BridgeContext {
        val events = mutableListOf<Pair<String, JsonObject>>()
        val log = mutableListOf<String>()
        override val activity: FragmentActivity get() = error("unused")
        override val view: View get() = error("unused")
        override fun emit(event: String, data: JsonObject) {
            log += "emit"
            events += event to data
        }
    }

    private fun request(lang: String) = BridgeCodec.decode(
        """{"id":"r-1","component":"app","event":"localeChanged","data":{"lang":"$lang","dir":"ltr","metadata":{"url":"","v":2}}}""",
    )!!

    @Test
    fun answersFirstThenSendsLanguageOnce() {
        val context = Recorder()
        val handler = LocaleHandler(LocaleCheck(), appLanguage = { AppLanguage.Hebrew }, pageOf = { it })
        val handlers = BridgeHandlers(mapOf(BridgeHandlers.key("app", "localeChanged") to handler))
        repeat(2) {
            assertTrue(handlers.dispatch(request("en"), context) { context.log += "reply:$it" })
        }
        assertEquals(listOf("reply:{}", "emit", "reply:{}"), context.log)
        assertEquals(listOf("language" to buildJsonObject { put("lang", "he") }), context.events)
    }

    @Test
    fun isRegisteredButNotAdvertisedAsAComponent() {
        assertTrue(BridgeHandlers.key("app", "localeChanged") in ChromeHandlers.ALL)
        assertTrue("app" !in ChromeHandlers.registry().components)
    }
}
