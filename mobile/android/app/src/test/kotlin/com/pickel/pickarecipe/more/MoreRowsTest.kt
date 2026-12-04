package com.pickel.pickarecipe.more

import android.app.UiModeManager
import androidx.appcompat.app.AppCompatDelegate
import java.io.File
import org.junit.Assert.assertEquals
import org.junit.Test

class MoreRowsTest {
    private val rows = moreRows("https://recipes.example/home", 34)

    @Test
    fun listsTheRowsInOrder() {
        assertEquals(
            listOf(
                MoreAction.OpenPath("/tasks"),
                MoreAction.OpenPath("/import"),
                MoreAction.OpenPath("/cook-log"),
                MoreAction.OpenPath("/settings"),
                MoreAction.ChangeServer,
                MoreAction.ChooseAppearance,
                MoreAction.DynamicColour,
                MoreAction.ChooseLanguage(perApp = true),
                MoreAction.OpenPrivacy("https://recipes.example/privacy?lang=en"),
                MoreAction.ShareDiagnostics,
                MoreAction.SignOut,
            ),
            rows.map { it.action },
        )
        assertEquals(listOf("https://recipes.example/home"), rows.mapNotNull { it.server })
    }

    @Test
    fun opensEveryMoreTabRouteInParity() {
        // Gradle runs unit tests from the module directory.
        val parity = File("../../../contracts/parity.yaml").readText()
        val moreRoutes = Regex("""pattern: "([^"]+)", presentation: push, tab: more""").findAll(parity)
            .map { it.groupValues[1] }.toSet()
        assertEquals(moreRoutes, rows.mapNotNull { (it.action as? MoreAction.OpenPath)?.path }.toSet())
    }

    @Test
    fun opensThePrivacyPolicyOfTheServerOriginInTheAppLanguage() {
        assertEquals("https://r.example:8443/privacy?lang=he", privacyUrl("https://r.example:8443", "he"))
        assertEquals("http://10.0.2.2:5000/privacy?lang=en", privacyUrl("http://10.0.2.2:5000/", "en"))
        assertEquals(null, privacyUrl("", "en"))
        assertEquals(null, privacyUrl("not a url", "en"))
        val hebrew = moreRows("https://r.example", 34, "he").firstNotNullOf { it.action as? MoreAction.OpenPrivacy }
        assertEquals(MoreAction.OpenPrivacy("https://r.example/privacy?lang=he"), hebrew)
        assertEquals(null, moreRows("", 34).firstNotNullOfOrNull { it.action as? MoreAction.OpenPrivacy })
    }

    @Test
    fun usesThePerAppLanguagePageFromApi33() {
        fun language(sdk: Int) = moreRows("https://r.example", sdk).firstNotNullOf { it.action as? MoreAction.ChooseLanguage }
        assertEquals(MoreAction.ChooseLanguage(perApp = true), language(33))
        assertEquals(MoreAction.ChooseLanguage(perApp = false), language(32))
    }

    @Test
    fun offersDynamicColourOnlyFromApi31() {
        fun offered(sdk: Int) = MoreAction.DynamicColour in moreRows("https://r.example", sdk).map { it.action }
        assertEquals(listOf(false, false, true, true), listOf(29, 30, 31, 36).map(::offered))
    }

    @Test
    fun hidesDynamicColourWhereMaterialCannotApplyIt() {
        val actions = moreRows("https://r.example", 31, dynamicColourAvailable = false).map { it.action }
        assertEquals(false, MoreAction.DynamicColour in actions)
    }

    @Test
    fun mapsAppearanceToEachNightModeApi() {
        assertEquals(
            listOf(AppCompatDelegate.MODE_NIGHT_FOLLOW_SYSTEM, AppCompatDelegate.MODE_NIGHT_NO, AppCompatDelegate.MODE_NIGHT_YES),
            Appearance.entries.map { it.nightMode },
        )
        assertEquals(
            listOf(UiModeManager.MODE_NIGHT_AUTO, UiModeManager.MODE_NIGHT_NO, UiModeManager.MODE_NIGHT_YES),
            Appearance.entries.map { it.uiMode },
        )
    }

    @Test
    fun appliesThroughAppCompatBelowApi31() {
        assertEquals(listOf(false, false, true, true), listOf(29, 30, 31, 36).map(::appliesThroughUiModeManager))
    }

    @Test
    fun resolvesAppearance() {
        assertEquals(listOf(true, false), listOf(true, false).map(Appearance.System::isDark))
        assertEquals(listOf(false, false), listOf(true, false).map(Appearance.Light::isDark))
        assertEquals(listOf(true, true), listOf(true, false).map(Appearance.Dark::isDark))
    }

    @Test
    fun offersTheLockScreenRowOnlyFromApi34WithoutTheGrant() {
        assertEquals(true, lockScreenTimersBlocked(34, canUseFullScreenIntent = false))
        assertEquals(false, lockScreenTimersBlocked(34, canUseFullScreenIntent = true))
        assertEquals(false, lockScreenTimersBlocked(33, canUseFullScreenIntent = false))
        val actions = moreRows("https://r.example", 34, fullScreenBlocked = true).map { it.action }
        assertEquals(MoreAction.LockScreenTimers, actions[actions.indexOf(MoreAction.ChooseLanguage(perApp = true)) + 1])
        assertEquals(false, MoreAction.LockScreenTimers in rows.map { it.action })
    }

    @Test
    fun offersTheLiveUpdatesRowOnlyWhereSupportedAndTurnedOff() {
        assertEquals(true, liveTimersBlocked(liveUpdateSupported = true, canPostPromoted = false))
        assertEquals(false, liveTimersBlocked(liveUpdateSupported = true, canPostPromoted = true))
        assertEquals(false, liveTimersBlocked(liveUpdateSupported = false, canPostPromoted = false))
        assertEquals(true, MoreAction.LiveTimers in moreRows("https://r.example", 36, liveBlocked = true).map { it.action })
        assertEquals(false, MoreAction.LiveTimers in rows.map { it.action })
    }
}
